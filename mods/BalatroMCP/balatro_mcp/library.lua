-- Native collection pages and platform-visible achievements. Never unlock,
-- discover, score, switch profiles, or read another account's files here.
local Library = {}
Library.categories = {overview="your_collection",jokers="your_collection_jokers",
    tarots="your_collection_tarots",planets="your_collection_planets",spectrals="your_collection_spectrals",
    vouchers="your_collection_vouchers",boosters="your_collection_boosters",enhancements="your_collection_enhancements",
    editions="your_collection_editions",seals="your_collection_seals",decks="your_collection_decks",
    tags="your_collection_tags",blinds="your_collection_blinds"}
local cycle_callbacks = {SMODS_card_collection_page=true,your_collection_joker_page=true,
    your_collection_tarot_page=true,your_collection_spectral_page=true,your_collection_voucher_page=true,
    your_collection_booster_page=true,your_collection_blinds_page=true,your_collection_tags_page=true,
    change_viewed_back=true,change_challenge_list_page=true}
Library.usage_categories={jokers={"joker_usage"},consumables={"consumeable_usage"},tarots={"consumeable_usage","Tarot"},
    planets={"consumeable_usage","Planet"},spectrals={"consumeable_usage","Spectral"},vouchers={"voucher_usage","Voucher"}}

local function walk(root, callback)
    local seen={}
    local function visit(node, depth)
        if type(node)~="table" or seen[node] or depth>24 then return end
        seen[node]=true; callback(node)
        visit(node.UIRoot,depth+1)
        visit(node.config and node.config.object,depth+1)
        for _,child in ipairs(node.children or {}) do visit(child,depth+1) end
        for _,child in ipairs(node.nodes or {}) do visit(child,depth+1) end
    end
    visit(root,0)
end

function Library.cycle(direction)
    local found,button
    walk(G and G.OVERLAY_MENU,function(node)
        local config=node.config or {}
        local cycle=config.ref_table
        if not found and type(cycle)=="table" and cycle_callbacks[cycle.opt_callback] and type(cycle.options)=="table" then
            found,button=cycle,node
        end
        if cycle==found and config.button=="option_cycle" and (not direction or config.ref_value==direction) then button=node end
    end)
    return found,button
end

local function localized(key,set)
    if type(localize)~="function" then return nil end
    local ok,value=pcall(localize,key,set)
    if not ok or value=="ERROR" then return nil end
    if type(value)=="table" then
        local lines={}; for _,line in ipairs(value) do if type(line)=="string" then lines[#lines+1]=line end end
        return #lines>0 and table.concat(lines,"\n") or nil
    end
    return type(value)=="string" and value or nil
end

function Library.usage_tab(category)
    local wanted=Library.usage_categories[category or "jokers"]
    if not wanted then return nil end
    local found
    walk(G.OVERLAY_MENU,function(node)
        local config=node.config or {}
        local tab=config.ref_table
        local args=type(tab)=="table" and tab.tab_definition_function_args
        if config.button=="change_tab" and type(args)=="table" and args[1]==wanted[1] and args[2]==wanted[2] then found=node end
    end)
    return found
end

function Library.progress(mcp)
    local kind=mcp.overlay_kind
    if not G.OVERLAY_MENU or mcp.overlay_ref~=G.OVERLAY_MENU or
        not ({open_statistics=true,open_usage=true,open_challenge_progress=true})[kind] then return nil end
    local profile=G.PROFILES and G.SETTINGS and G.PROFILES[G.SETTINGS.profile] or {}
    local cycle=Library.cycle()
    local result={page=kind:gsub("open_",""),source="native_progress_page",text=mcp.util.ui_text(G.OVERLAY_MENU),
        page_number=cycle and cycle.current_option or 1,pages=cycle and #cycle.options or 1}
    if kind=="open_statistics" then
        result.completion={};result.high_scores={}
        for _,key in ipairs({"discovered","deck_stakes","joker_stickers","challenges"}) do
            local value=profile.progress and profile.progress[key]
            if value then result.completion[key]={tally=value.tally,of=value.of} end
        end
        for _,key in ipairs({"hand","furthest_round","furthest_ante","most_money","win_streak","current_streak"}) do
            local value=profile.high_scores and profile.high_scores[key]
            if value then result.high_scores[key]={label=value.label,value=mcp.telemetry.scalar(value.amt)} end
        end
    elseif kind=="open_usage" then
        result.category=mcp.usage_category or "jokers";result.cards={}
        local args=Library.usage_categories[result.category]
        walk(G.OVERLAY_MENU,function(node)
            if node.cards then for _,card in ipairs(node.cards) do
                local center=card.config and card.config.center
                local details=mcp.util.tooltip_details(card)
                if center and center.discovered and not mcp.util.identity_hidden(card,details) then
                    local usage=profile[args[1]] and profile[args[1]][center.key]
                    result.cards[#result.cards+1]={index=#result.cards+1,key=center.key,name=details and details.name,
                        description=details and details.description,count=usage and usage.count}
                end
            end end
        end)
    else
        result.challenges={}
        walk(G.OVERLAY_MENU,function(node)
            local config=node.config or {}
            if config.button=="change_challenge_description" then
                local challenge=G.CHALLENGES and G.CHALLENGES[tonumber(config.id)]
                if challenge then result.challenges[#result.challenges+1]={index=tonumber(config.id),id=challenge.id,
                    name=localized(challenge.id,"challenge_names"),completed=not not (profile.challenge_progress and profile.challenge_progress.completed[challenge.id])} end
            end
        end)
    end
    return result
end

function Library.collection(mcp)
    if not G.OVERLAY_MENU or mcp.overlay_ref~=G.OVERLAY_MENU or mcp.overlay_kind~="open_collection" then return nil end
    local category=mcp.collection_category or "overview"
    local cycle=Library.cycle()
    local result={category=category,page=cycle and cycle.current_option or 1,pages=cycle and #cycle.options or 1,
        source="native_collection_page",entries={}}
    if category=="overview" then
        result.categories={}
        for name,callback in pairs(Library.categories) do
            if name~="overview" and mcp.util.find_button(G.OVERLAY_MENU,callback) then result.categories[#result.categories+1]=name end
        end
        table.sort(result.categories)
        result.text=mcp.util.ui_text(G.OVERLAY_MENU)
        return result
    end
    if category=="decks" then
        -- The native deck selector includes locked text and win stickers.
        -- Do not expose the 52 decorative preview cards or its random bases.
        result.text=mcp.util.ui_text(G.OVERLAY_MENU)
        local sticker=G.sticker_card and G.sticker_card.sticker
        if type(sticker)=="string" or type(sticker)=="number" then result.win_sticker=sticker end
        return result
    end
    local items,seen={},{}
    walk(G.OVERLAY_MENU,function(node)
        if node.cards and node.config and node.config.collection then
            for _,card in ipairs(node.cards) do if not seen[card] then seen[card]=true; items[#items+1]=card end end
        elseif category=="tags" and node.config and node.config.tag and not seen[node.config.tag] then
            seen[node.config.tag]=true; items[#items+1]={collection_tag=node.config.tag}
        end
    end)
    for index,card in ipairs(items) do
        local item={index=index}
        local blind=card.config and card.config.blind
        if card.collection_tag then
            local tag=mcp.observations.tag(mcp,card.collection_tag)
            for key,value in pairs(tag) do item[key]=value end
            if tag.hidden then item.name=localized("k_undiscovered") end
        elseif blind then
            item.discovered=not not blind.discovered
            if blind.discovered then
                item.key=blind.key
                local ok,ui=pcall(create_UIBox_blind_popup,blind,true)
                if ok then item.description=mcp.util.ui_text(ui) end
            else item.name=localized("k_undiscovered") end
        else
            local center=card.config and card.config.center or {}
            -- Native tooltip generation is responsible for Locked and
            -- Undiscovered content. Never fall back to the center's name/text.
            local details=mcp.util.tooltip_details(card)
            item.discovered=center.discovered==true
            item.unlocked=center.unlocked~=false
            if item.discovered and item.unlocked and not mcp.util.identity_hidden(card,details) then item.key=center.key end
            if details then
                item.name,item.description,item.tooltip_info,item.badges=details.name,details.description,details.info,details.badges
            else item.description_status="native_tooltip_unavailable" end
            if type(card.sticker)=="string" or type(card.sticker)=="number" then item.win_sticker=card.sticker end
        end
        result.entries[#result.entries+1]=item
    end
    return result
end

function Library.observe_notification(mcp)
    local box=G and G.achievement_notification
    if not box or box==mcp.last_notification_box then return end
    local text=mcp.util.ui_text(box)
    if not text or text=="" then return end
    mcp.last_notification_box=box
    mcp.notification_sequence=(mcp.notification_sequence or 0)+1
    mcp.notifications=mcp.notifications or {}
    mcp.notifications[#mcp.notifications+1]={sequence=mcp.notification_sequence,text=text,source="native_notification"}
    if #mcp.notifications>20 then table.remove(mcp.notifications,1) end
end

function Library.achievements(mcp)
    -- The native Statistics page performs this same lazy cache initialization.
    -- It reads the platform; it does not award achievements or save progress.
    if not G.ACHIEVEMENTS and type(fetch_achievements)=="function" then pcall(fetch_achievements) end
    local result={source="current_game_platform_and_cache",status=G.ACHIEVEMENTS and "available" or "not_initialized",
        native_achievements_disabled=not not G.F_NO_ACHIEVEMENTS,
        entries={},notifications=mcp.util.copy(mcp.notifications or {})}
    local ordered={}
    for key,value in pairs(G.ACHIEVEMENTS or {}) do ordered[#ordered+1]={key=key,value=value} end
    table.sort(ordered,function(a,b) return (a.value.order or 0)==(b.value.order or 0) and a.key<b.key or (a.value.order or 0)<(b.value.order or 0) end)
    for index,entry in ipairs(ordered) do
        local key,value=entry.key,entry.value
        local earned
        if type(value.earned)=="boolean" then earned=value.earned end
        local source="game_cache"
        local steam=G.STEAM and G.STEAM.userStats
        local platform_hidden=false
        local function attribute(name)
            if steam and type(steam.getAchievementDisplayAttribute)=="function" and value.steamid and not value.mod then
                local ok,text=pcall(steam.getAchievementDisplayAttribute,value.steamid,name)
                if ok and type(text)=="string" and text~="" then return text end
            end
        end
        if steam and value.steamid and not value.mod then
            earned=nil; source="platform_unavailable"
            if type(steam.getAchievement)=="function" then
                local ok,success,achieved=pcall(steam.getAchievement,value.steamid)
                if ok and success and type(achieved)=="boolean" then earned,source=achieved,"steam_confirmed" end
            end
            platform_hidden=attribute("hidden")=="1" and earned~=true
        end
        local hide_name=earned~=true and (value.hidden_name or platform_hidden)
        local hide_text=earned~=true and (value.hidden_text or platform_hidden)
        local item={index=index,earned=earned,source=source,status=earned==nil and "unknown" or earned and "earned" or "unearned"}
        if source=="platform_unavailable" and type(value.earned)=="boolean" then item.cached_earned=value.earned end
        if not hide_name then item.key=key end
        if hide_name then item.name=localized(key.."_hidden","achievement_names") or localized("hidden_achievement","achievement_names")
        else item.name=attribute("name") or localized(key,"achievement_names") end
        if hide_text then item.description=localized(key.."_hidden","achievement_descriptions") or localized("hidden_achievement","achievement_descriptions")
        else item.description=attribute("desc") or localized(key,"achievement_descriptions") end
        if hide_name or hide_text then item.hidden=true end
        result.entries[#result.entries+1]=item
    end
    return result
end

return Library
