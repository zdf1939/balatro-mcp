-- Read-only observations of native UI information. No scoring simulation,
-- copy-target recommendation, random outcome prediction or hidden position IDs.
local Observations = {}

function Observations.targets(card)
    local ability = card.ability or {}
    local config = type(ability.consumeable) == "table" and ability.consumeable or {}
    local maximum = config.mod_num or config.max_highlighted
    local minimum = maximum and (config.min_highlighted or 1) or nil
    if card.config and card.config.center and card.config.center.key == "c_aura" then minimum,maximum=1,1 end
    if not maximum then return {source="native_description",status="unspecified"} end
    local result = {required=true,area="hand",min=minimum,max=maximum,source="native_card_configuration"}
    if card.config and card.config.center and card.config.center.key == "c_death" then
        result.direction="rightmost_selected_card_is_copied_to_the_other_selected_card"
        result.order_basis="hand_position_not_card_indices_argument_order"
    end
    return result
end

local function counts(mcp, cards, cache)
    local result = mcp.util.card_counts(cards, cache)
    for _,key in ipairs({"ranks","suits","effective_ranks","effective_suits"}) do
        if result[key] then result[key]=mcp.JSON.object(result[key]) end
    end
    return result
end

function Observations.tag(mcp,tag)
    if tag.hide_ability then return {hidden=true} end
    local details
    if type(tag.get_uibox_table)=="function" then
        local ok,sprite=pcall(tag.get_uibox_table,tag,{})
        if ok and sprite then details=mcp.util.ui_details(sprite.ability_UIBox_table) end
    end
    if details and details.identity_hidden then
        return {hidden=true,name=details.name,description=details.description,tooltip_info=details.info}
    end
    return {key=tag.key,name=details and details.name or tag.name,
        description=details and details.description or nil,tooltip_info=details and details.info or nil}
end

function Observations.skip_rewards(mcp)
    local rewards,seen,visited={},{},0
    local function visit(node,slot,depth)
        if type(node)~="table" or seen[node] or depth>16 or visited>=4096 then return end
        if node.states and node.states.visible==false then return end
        seen[node]=true;visited=visited+1
        local config=node.config or {}
        if config.id=="tag_container" then
            local tag=config.ref_table
            local choice=slot or (type(tag)=="table" and tag.ability and tag.ability.blind_type)
            if type(tag)=="table" and (choice=="Small" or choice=="Big") then
                local reward=Observations.tag(mcp,tag)
                reward.localized_name=reward.name
                reward.description_status=reward.description and "native_resolved" or "native_tooltip_unavailable"
                reward.source="native_skip_tag_tooltip"
                rewards[choice]=reward
            end
            return
        end
        visit(node.UIRoot,slot,depth+1)
        visit(config.object and config.object.UIRoot,slot,depth+1)
        for _,child in pairs(node.children or {}) do visit(child,slot,depth+1) end
        for _,child in ipairs(node.nodes or {}) do visit(child,slot,depth+1) end
    end
    -- Read only rendered tag references. Constructing Tag(key) would increment
    -- game counters and can roll an Orbital target; observation must do neither.
    if G.OVERLAY_MENU then
        visit(G.OVERLAY_MENU,nil,0)
    elseif mcp.util.screen()=="BLIND_SELECT" and G.blind_select then
        for _,slot in ipairs({"Small","Big"}) do
            visit(G.blind_select_opts and G.blind_select_opts[string.lower(slot)],slot,0)
        end
    end
    return rewards
end

function Observations.deck(mcp, hidden_hand)
    local all, unplayed, catalog, grouped, keys = G.playing_cards or {}, {}, {}, {}, {}
    local unknown_outside_deck = 0
    local in_deck,hidden_in_hand = {},{}
    for _,card in ipairs(G.deck and G.deck.cards or {}) do in_deck[card]=true end
    for _,card in ipairs(G.hand and G.hand.cards or {}) do if card.facing=="back" then hidden_in_hand[card]=true end end
    for _,card in ipairs(all) do
        -- Same membership as native View Deck / Steamodded's deck preview.
        -- Unknown cards in hand are pooled with the deck, never mapped to a slot.
        local unseen = in_deck[card] or hidden_in_hand[card] or (card.ability and card.ability.wheel_flipped) or false
        if unseen then
            unplayed[#unplayed+1]=card
            if not in_deck[card] then unknown_outside_deck=unknown_outside_deck+1 end
        end
        local base,ability=card.base or {},card.ability or {}
        local item={rank=not mcp.util.rankless(card) and base.value or nil,suit=not mcp.util.suitless(card) and base.suit or nil,
            enhancement=card.config and card.config.center and card.config.center.key,
            edition=mcp.util.edition_effects(card),edition_name=card.edition and card.edition.type,seal=card.seal,
            unplayed=not not unseen}
        local signature=mcp.util.canonical(item)
        if not grouped[signature] then grouped[signature]=item; item.count=0; keys[#keys+1]=signature end
        grouped[signature].count=grouped[signature].count+1
    end
    -- Sort the already computed keys, rather than recursively serializing both
    -- card groups at every comparator invocation.
    table.sort(keys)
    for _,key in ipairs(keys) do catalog[#catalog+1]=grouped[key] end
    local remaining = G.deck and G.deck.cards or {}
    local discard = G.discard and G.discard.cards or {}
    -- These native pools overlap. Resolve rank/suit traits once per card in
    -- this snapshot, never cache them across game frames or native mutations.
    local cache={}
    return {remaining_count=#remaining,discard_count=#discard,total_count=#all,
        remaining=(hidden_hand or unknown_outside_deck>0) and {count=#remaining,hidden=true,reason="use_combined_unplayed_pool"} or counts(mcp,remaining,cache),
        discard={count=#discard},
        total=counts(mcp,all,cache),unplayed=counts(mcp,unplayed,cache),catalog=catalog,
        unknown_outside_deck=unknown_outside_deck,
        distribution="native_view_deck_pools_no_draw_order_no_hidden_slot_mapping"}
end

function Observations.economy(mcp)
    local game,round=G.GAME or {},(G.GAME or {}).current_round or {}
    local mods=game.modifiers or {}
    local payout_ready=mcp.util.screen()=="ROUND_EVAL" and mcp.policy.cash_out_button(mcp)~=nil
    local cap,rate=game.interest_cap,game.interest_amount
    return {interest={enabled=not mods.no_interest,amount_per_five_dollars=rate,balance_cap=cap,
                source="native_rules_no_forecast"},
        money_per_unused_hand=mods.no_extra_hand_money and 0 or (mods.money_per_hand or 1),
        money_per_unused_discard=mods.money_per_discard or 0,
        rental_rate=game.rental_rate,
        payout={ready=payout_ready,total=payout_ready and round.dollars or nil,
            rows=payout_ready and mcp.util.copy(mcp.payout_rows or {}) or {},
            breakdown_available=payout_ready and mcp.payout_rows~=nil or false,
            source="native_round_evaluation"}}
end

function Observations.setup(mcp, detailed)
    if detailed==nil then detailed=true end
    if mcp.util.screen()~="MENU" then return nil end
    local decks, challenges,stake_descriptions={},{},{}
    for index,stake in ipairs(G.P_CENTER_POOLS and G.P_CENTER_POOLS.Stake or {}) do
        stake_descriptions[#stake_descriptions+1]={index=index,key=stake.key,name=stake.name,
            description_template=detailed and mcp.util.copy(G.localization and G.localization.descriptions and G.localization.descriptions.Stake and G.localization.descriptions.Stake[stake.key]) or nil}
    end
    for _,center in ipairs(G.P_CENTER_POOLS and G.P_CENTER_POOLS.Back or {}) do
        if not center.omit then
            local stakes={}
            for index,stake in ipairs(G.P_CENTER_POOLS.Stake or {}) do
                stakes[#stakes+1]={index=index,key=stake.key,unlocked=mcp.policy.stake_unlocked(center.key,index)}
            end
            local description
            if detailed and Back then
                local ok,text=pcall(function() return mcp.util.ui_text(Back(center):generate_UI()) end)
                if ok then description=text end
            end
            decks[#decks+1]={key=center.key,name=center.name,unlocked=center.unlocked==true,stakes=stakes,
                description=description,description_status=description and "native_resolved" or "template_only",
                description_template=detailed and mcp.util.copy(G.localization and G.localization.descriptions and G.localization.descriptions.Back and G.localization.descriptions.Back[center.key]) or nil}
        end
    end
    for _,challenge in ipairs(G.CHALLENGES or {}) do
        local unlocked=mcp.policy.challenge_unlocked(challenge)
        challenges[#challenges+1]={id=challenge.id,name=challenge.name,unlocked=unlocked,
            rules=unlocked and mcp.util.copy(challenge.rules) or nil,restrictions=unlocked and mcp.util.copy(challenge.restrictions) or nil}
    end
    return {decks=decks,stakes=stake_descriptions,challenges=challenges}
end

return Observations
