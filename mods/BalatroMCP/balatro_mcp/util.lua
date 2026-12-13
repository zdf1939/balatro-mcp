local Util = {}

function Util.time()
    return love and love.timer and love.timer.getTime() or os.clock()
end

function Util.screen()
    -- Native cold boot keeps STATE=SPLASH while the real main-menu buttons
    -- are already visible. Treat that rendered MAIN_MENU stage as MENU,
    -- without changing the native state or pretending loading is complete.
    if G and G.STAGES and G.STAGES.MAIN_MENU and G.STAGE==G.STAGES.MAIN_MENU and G.MAIN_MENU_UI then return "MENU" end
    for name, value in pairs(G and G.STATES or {}) do
        if value == G.STATE then return name end
    end
    return "UNKNOWN"
end

function Util.copy(value, depth, seen)
    depth, seen = depth or 0, seen or {}
    if type(value) ~= "table" then
        if type(value) == "number" or type(value) == "boolean" or type(value) == "string" then return value end
        return nil
    end
    if depth > 7 or seen[value] then return nil end
    seen[value] = true
    local result, count = {}, 0
    for key, item in pairs(value) do
        if type(key) == "string" or type(key) == "number" then
            count = count + 1
            if count > 256 then break end
            result[key] = Util.copy(item, depth + 1, seen)
        end
    end
    seen[value] = nil
    return result
end

-- Independent of Lua hash iteration order. Used for state and request identity.
function Util.canonical(value)
    if type(value) ~= "table" then
        if type(value) == "string" then return string.format("%q", value) end
        return tostring(value)
    end
    local keys, parts = {}, {}
    for key in pairs(value) do keys[#keys + 1] = key end
    table.sort(keys, function(a, b) return type(a) .. tostring(a) < type(b) .. tostring(b) end)
    for _, key in ipairs(keys) do
        parts[#parts + 1] = Util.canonical(key) .. ":" .. Util.canonical(value[key])
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

function Util.find_button(root, callback, gate)
    local seen, visited = {}, 0
    local function visit(node)
        if type(node) ~= "table" or seen[node] then return nil end
        seen[node], visited = true, visited + 1
        if visited > 4096 then return nil end
        if node.config and (node.config.button == callback or (gate and node.config.func==gate)) then return node end
        if node.UIRoot then
            local found = visit(node.UIRoot)
            if found then return found end
        end
        if node.config and node.config.object and node.config.object.UIRoot then
            local found=visit(node.config.object.UIRoot)
            if found then return found end
        end
        for _, child in pairs(node.children or {}) do
            local found = visit(child)
            if found then return found end
        end
    end
    return visit(root)
end

-- Read the same already-localized text fragments used by the native tooltip.
-- Follow UI nodes only, never arbitrary referenced game objects.
function Util.ui_details(ui)
    if type(ui)~="table" then return nil end
    local function text(node, parts, depth)
        if type(node) ~= "table" or depth > 12 then return end
        local config = node.config or {}
        if config.text ~= nil then parts[#parts+1] = tostring(config.text)
        elseif config.ref_table and config.ref_value and config.ref_table[config.ref_value] ~= nil then
            parts[#parts+1] = tostring(config.ref_table[config.ref_value])
        elseif config.object and config.object.config and type(config.object.config.string) == "table" then
            for _, value in ipairs(config.object.config.string) do
                if type(value) == "string" then parts[#parts+1] = value
                elseif type(value) == "table" and value.ref_table and value.ref_value then
                    parts[#parts+1] = tostring(value.ref_table[value.ref_value] or "")
                end
            end
        end
        for _, child in ipairs(node.nodes or node) do text(child, parts, depth+1) end
    end
    local function rows(nodes)
        if type(nodes)~="table" then return nil end
        local lines = {}
        for _, row in ipairs(nodes or {}) do
            local parts = {}; text(row, parts, 0)
            if #parts > 0 then lines[#lines+1] = table.concat(parts) end
        end
        return #lines > 0 and table.concat(lines, "\n") or nil
    end
    local info = {}
    for _, item in ipairs(ui.info or {}) do
        local name = type(item.name) == "string" and item.name or rows(item.name)
        local description = rows(item)
        if name or description then info[#info+1]={name=name,description=description} end
    end
    local badges={}
    for _,badge in ipairs(ui.badges or {}) do if type(badge)=="string" then badges[#badges+1]=badge end end
    return {name=type(ui.name)=="string" and ui.name or rows(ui.name),description=rows(ui.main),info=info,badges=badges,
        identity_hidden=ui.card_type=="Locked" or ui.card_type=="Undiscovered"}
end

function Util.identity_hidden(card,details)
    if details and details.identity_hidden then return true end
    local center=card.config and card.config.center or {}
    local owned=card.area and (card.area==G.jokers or card.area==G.consumeables)
    -- Fail closed when native tooltip generation failed for an unknown item.
    return not details and not card.bypass_lock and (center.unlocked==false or (center.discovered==false and not owned)) or false
end

function Util.tooltip_details(card)
    if type(card.generate_UIBox_ability_table)~="function" then return nil end
    local ok,ui=pcall(card.generate_UIBox_ability_table,card)
    return ok and Util.ui_details(ui) or nil
end

function Util.tooltip_text(card)
    local result = Util.tooltip_details(card)
    return result and result.description
end

function Util.card_counts(cards, cache)
    local result = {count=0,ranks={},suits={}}
    local effective_suits,effective_ranks={},{}
    local check_effective=false
    for _, card in ipairs(cards or {}) do
        result.count = result.count + 1
        local values=cache and cache[card]
        if not values then
            local base=card.base or {}
            local no_rank,no_suit=Util.rankless(card),Util.suitless(card)
            values={rank=not no_rank and base.value or nil,suit=not no_suit and base.suit or nil,
                no_rank=no_rank,no_suit=no_suit,effective_rank=not no_rank and not card.debuff and base.value or nil}
            if not no_suit and type(card.is_suit)=="function" then
                values.effective_suits={}
                for _,suit in ipairs(SMODS and SMODS.Suit and SMODS.Suit.obj_buffer or {"Spades","Hearts","Clubs","Diamonds"}) do
                    local ok,value=pcall(card.is_suit,card,suit)
                    if ok and value then values.effective_suits[#values.effective_suits+1]=suit end
                end
            end
            if cache then cache[card]=values end
        end
        if values.rank then result.ranks[values.rank]=(result.ranks[values.rank] or 0)+1 end
        if values.suit then result.suits[values.suit]=(result.suits[values.suit] or 0)+1 end
        if values.no_rank then result.rankless=(result.rankless or 0)+1 end
        if values.no_suit then result.suitless=(result.suitless or 0)+1 end
        if values.effective_rank then effective_ranks[values.effective_rank]=(effective_ranks[values.effective_rank] or 0)+1 end
        if values.effective_suits then
            check_effective=true
            for _,suit in ipairs(values.effective_suits) do effective_suits[suit]=(effective_suits[suit] or 0)+1 end
        end
    end
    if check_effective and Util.canonical(effective_suits)~=Util.canonical(result.suits) then result.effective_suits=effective_suits end
    if Util.canonical(effective_ranks)~=Util.canonical(result.ranks) then result.effective_ranks=effective_ranks end
    return result
end

local function native_trait(card,trait)
    local ability,center=card.ability or {},card.config and card.config.center or {}
    if ability.effect=="Stone Card" or center.key=="m_stone" then return true end
    local fn=SMODS and SMODS["has_no_"..trait]
    if type(fn)=="function" then
        local ok,value=pcall(fn,card)
        if ok then return not not value end
    end
    return center["no_"..trait]==true
end

function Util.rankless(card) return native_trait(card,"rank") end
function Util.suitless(card) return native_trait(card,"suit") end

-- Only numeric effects printed by vanilla edition tooltips, never an engine
-- table dump (which may acquire private fields in other Mods).
function Util.edition_effects(card)
    if not card.edition then return nil end
    local result={}
    for _,key in ipairs({"chips","mult","x_mult","card_limit"}) do
        if type(card.edition[key])=="number" then result[key]=card.edition[key] end
    end
    return next(result) and result or nil
end

function Util.ui_text(root)
    local parts, seen = {}, {}
    local function visit(node, depth)
        if type(node) ~= "table" or depth > 16 or seen[node] then return end
        seen[node] = true
        local config = node.config or {}
        if config.text ~= nil then parts[#parts+1]=tostring(config.text) end
        if config.ref_table and config.ref_value then
            local value=config.ref_table[config.ref_value]
            if type(value)=="string" or type(value)=="number" then parts[#parts+1]=tostring(value) end
        end
        if config.object and config.object.config then
            for _, value in ipairs(config.object.config.string or {}) do
                if type(value) == "string" then parts[#parts+1]=value end
                if type(value)=="table" and value.ref_table and value.ref_value then
                    local text=value.ref_table[value.ref_value]
                    if type(text)=="string" or type(text)=="number" then parts[#parts+1]=tostring(text) end
                end
            end
        end
        visit(node.UIRoot, depth+1)
        visit(config.object and config.object.UIRoot,depth+1)
        for _, child in pairs(node.children or {}) do visit(child, depth+1) end
        for _, child in ipairs(node.nodes or {}) do visit(child, depth+1) end
    end
    visit(root, 0)
    return #parts > 0 and table.concat(parts, " ") or nil
end

function Util.array_indices(values, count, allow_empty)
    if type(values) ~= "table" then return nil, "card_indices must be an array" end
    local result, seen, entries = {}, {}, 0
    for key in pairs(values) do
        entries = entries + 1
        if type(key) ~= "number" or key % 1 ~= 0 or key < 1 or key > #values then
            return nil, "card_indices must be a dense array"
        end
    end
    if entries ~= #values or (#values == 0 and not allow_empty) or #values > 5 then
        return nil, "Select between one and five unique cards"
    end
    for _, index in ipairs(values) do
        if type(index) ~= "number" or index % 1 ~= 0 or index < 1 or index > count or seen[index] then
            return nil, "Card indices must be unique integers from the current area"
        end
        seen[index], result[#result + 1] = true, index
    end
    return result
end

return Util
