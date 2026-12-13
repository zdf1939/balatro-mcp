local State = {}
local tooltip_cache = setmetatable({}, {__mode="k"})

local PACK_STATES = {}

local function safe_call(fn, fallback)
    local ok, result = pcall(fn)
    if ok then
        return result
    end
    return fallback
end

local function reverse_lookup(table_value, needle)
    if type(table_value) ~= "table" then
        return "UNKNOWN"
    end
    for key, value in pairs(table_value) do
        if value == needle then
            return key
        end
    end
    return "UNKNOWN"
end

local function state_name()
    return BalatroMCP.util.screen()
end

local function stage_name()
    return reverse_lookup(G and G.STAGES, G and G.STAGE)
end

local function is_pack_state(name)
    PACK_STATES = {
        TAROT_PACK = true,
        PLANET_PACK = true,
        SPECTRAL_PACK = true,
        STANDARD_PACK = true,
        BUFFOON_PACK = true,
    }
    return PACK_STATES[name] == true
end

local function current_time()
    if love and love.timer and love.timer.getTime then
        return love.timer.getTime()
    end
    return os.clock()
end


local function primitive_table(value)
    return BalatroMCP.util.copy(value)
end

local function edition_name(card)
    if not card or type(card.edition) ~= "table" then
        return nil
    end
    if card.edition.type then return card.edition.type end
    for _,key in ipairs({"foil","holo","polychrome","negative"}) do
        if card.edition[key] then return key end
    end
    return card.edition.type
end

local function center_key(card)
    if not card or not card.config then
        return nil
    end
    if card.config.center and card.config.center.key then
        return card.config.center.key
    end
    return card.config.card_key
end

local function center_name(card)
    if not card or not card.config or not card.config.center then
        return nil
    end
    return card.config.center.name or card.config.center.key
end

local function card_payload(card, index, area_name)
    if not card then
        return nil
    end
    if card.facing == "back" then
        local result={index=index,facing="back",hidden=true,highlighted=card.highlighted and true or false}
        if card.ability and card.ability.forced_selection then
            result.selection_locked=true
            result.blocked_operations={{operation="unselect",reason="forced_selection"}}
        end
        return result
    end

    local ability = card.ability or {}
    local base = card.base or {}
    local config = card.config or {}
    local context = BalatroMCP.tooltip_context or ""
    local signature = context .. BalatroMCP.util.canonical({ability=primitive_table(ability),base=primitive_table(base),
        edition=primitive_table(card.edition),seal=card.seal,debuff=card.debuff,pinned=card.pinned,
        discovered=config.center and config.center.discovered,unlocked=config.center and config.center.unlocked,
        bypass_lock=card.bypass_lock,bypass_discovery_ui=card.bypass_discovery_ui,area=area_name})
    local cached = tooltip_cache[card]
    if not cached or cached.signature ~= signature then
        cached = {signature=signature,details=BalatroMCP.util.tooltip_details(card)}
        tooltip_cache[card] = cached
    end

    local details=cached.details or {}
    local identity_hidden=BalatroMCP.util.identity_hidden(card,cached.details)
    local blocked={}
    if ability.eternal then blocked[#blocked+1]={operation="sell",reason="eternal"} end
    if card.pinned and not card.ignore_pinned then blocked[#blocked+1]={operation="reorder",reason="pinned"} end
    if ability.forced_selection then blocked[#blocked+1]={operation="unselect",reason="forced_selection"} end
    local rankless,suitless=BalatroMCP.util.rankless(card),BalatroMCP.util.suitless(card)
    local owned=area_name=="jokers" or area_name=="consumeables"
    local shop=area_name and area_name:match("^shop_")
    return {
        index = index,
        key = not identity_hidden and center_key(card) or nil,
        name = not identity_hidden and center_name(card) or nil,
        identity_hidden = identity_hidden or nil,
        localized_name = details.name,
        set = ability.set or (config.center and config.center.set),
        suit = not suitless and base.suit or nil,
        rank = not rankless and base.value or nil,
        nominal = not rankless and base.nominal or nil,
        rankless = rankless or nil,
        suitless = suitless or nil,
        cost = shop and card.cost or nil,
        sell_cost = owned and card.sell_cost or nil,
        highlighted = card.highlighted and true or false,
        debuffed = card.debuff and true or false,
        seal = card.seal,
        edition = edition_name(card),
        edition_effects = BalatroMCP.util.edition_effects(card),
        tooltip_info = details.info or {},
        badges = details.badges or {},
        stickers = {eternal=ability.eternal or false,perishable=ability.perishable or false,
            perish_tally=ability.perish_tally,rental=ability.rental or false},
        effect_status = card.debuff and "disabled" or "active",
        blocked_operations = blocked,
        selection_locked = ability.forced_selection and true or nil,
        target_selection = ability.consumeable and BalatroMCP.observations.targets(card) or nil,
        facing = card.facing,
        pinned = card.pinned and not card.ignore_pinned and true or false,
        description_template = not identity_hidden and primitive_table(G and G.localization and G.localization.descriptions and G.localization.descriptions[ability.set or ""] and G.localization.descriptions[ability.set or ""][center_key(card) or ""]) or nil,
        description = details.description,
        description_status = details.description and "native_resolved" or "template_only",
    }
end

local function area_cards(area,name)
    local cards = {}
    if not area or type(area.cards) ~= "table" then
        return cards
    end

    for index, card in ipairs(area.cards) do
        cards[#cards + 1] = card_payload(card, index,name)
    end
    return cards
end

local function highlighted_indices(area)
    local indices = {}
    if not area or type(area.highlighted) ~= "table" or type(area.cards) ~= "table" then
        return indices
    end

    for _, highlighted in ipairs(area.highlighted) do
        for index, card in ipairs(area.cards) do
            if card == highlighted then
                indices[#indices + 1] = index
                break
            end
        end
    end
    return indices
end

local function add_action(actions, name, description, args)
    actions[#actions + 1] = {
        name = name,
        description = description,
        args = args or {},
    }
end

local function round_eval_ready()
    return G and G.round_eval and G.GAME and G.GAME.current_round and
        type(G.GAME.current_round.dollars) == "number"
end

local function build_actions(mcp)
    local actions, names = mcp.policy.available(mcp), {}
    local seen = {}
    for _, action in ipairs(actions) do
        if action.enabled and not seen[action.name] then
            names[#names+1], seen[action.name] = action.name, true
        end
    end
    return actions, names
end

local function build_blind()
    local game = G and G.GAME or {}
    local blind = game.blind or {}
    local round_resets = game.round_resets or {}
    local choices = {}
    local rewards=BalatroMCP.observations.skip_rewards(BalatroMCP)

    if type(round_resets.blind_choices) == "table" then
        for key, value in pairs(round_resets.blind_choices) do
            local blind_key = type(value) == "table" and value.key or value
            local box = G and G.blind_select_opts and G.blind_select_opts[string.lower(key)]
            local description = safe_call(function()
                return BalatroMCP.util.ui_text(box:get_UIE_by_ID("blind_desc"))
            end, nil)
            choices[#choices + 1] = {
                key = key,
                name = type(value) == "table" and (value.name or value.key) or tostring(value),
                localized_name = safe_call(function() return localize{type="name_text",set="Blind",key=blind_key} end, tostring(blind_key)),
                description = description,
                description_template = primitive_table(G and G.localization and G.localization.descriptions and G.localization.descriptions.Blind and G.localization.descriptions.Blind[blind_key]),
                description_status = description and "native_resolved" or "template_only",
                state = round_resets.blind_states and round_resets.blind_states[key],
                tag = not (rewards[key] and rewards[key].hidden) and round_resets.blind_tags and round_resets.blind_tags[key] or nil,
                skip_reward = rewards[key],
            }
        end
    end

    return {
        on_deck = game.blind_on_deck,
        name = blind.name,
        localized_name = blind.loc_name,
        description = safe_call(function() return blind:get_loc_debuff_text() end, blind.loc_debuff_text),
        description_lines = primitive_table(blind.loc_debuff_lines),
        information_source = "native_blind_description_and_visible_state_no_per_card_predictions",
        block_play = blind.block_play and true or false,
        required_hand = blind.only_hand,
        key = blind.config and blind.config.blind and blind.config.blind.key,
        chips = blind.chips,
        chip_text = blind.chip_text,
        disabled = blind.disabled and true or false,
        choices = choices,
    }
end

local function build_round_scores(scores)
    local result = {}
    if type(scores) ~= "table" then
        return result
    end

    for key, value in pairs(scores) do
        if type(value) == "table" then
            result[key] = primitive_table(value)
        elseif type(value) == "string" or type(value) == "number" or type(value) == "boolean" then
            result[key] = value
        end
    end
    return result
end

local function build_run(hidden_hand)
    local game = G and G.GAME or {}
    local round = game.current_round or {}
    local resets = game.round_resets or {}
    local result_button=BalatroMCP.util.find_button(G.OVERLAY_MENU,"notify_then_setup_run")
    local results_visible=state_name()=="GAME_OVER" or (result_button and result_button.config.id=="from_game_won")

    return {
        seed = (game.seeded or game.won or state_name()=="GAME_OVER") and game.pseudorandom and game.pseudorandom.seed or nil,
        seeded = game.seeded and true or false,
        dollars = game.dollars,
        won = game.won and true or false,
        bankrupt_at = game.bankrupt_at,
        chips = game.chips,
        deck_key = game.selected_back and game.selected_back.effect and game.selected_back.effect.center and game.selected_back.effect.center.key,
        deck_name = game.selected_back and game.selected_back.name,
        stake = game.stake,
        challenge = game.challenge,
        round = game.round,
        hand_limit = G.hand and G.hand.config and G.hand.config.card_limit,
        play_limit = game.starting_params and game.starting_params.play_limit or 5,
        discard_limit = game.starting_params and game.starting_params.discard_limit or 5,
        round_score = results_visible and build_round_scores(game.round_scores) or nil,
        ante = resets.ante,
        hands_left = round.hands_left,
        discards_left = round.discards_left,
        reroll_cost = round.reroll_cost,
    }
end

local function build_shop()
    return {
        jokers = area_cards(G and G.shop_jokers,"shop_jokers"),
        vouchers = area_cards(G and G.shop_vouchers,"shop_vouchers"),
        boosters = area_cards(G and G.shop_booster,"shop_booster"),
    }
end

local function build_pack()
    return {
        choices_left = G and G.GAME and G.GAME.pack_choices,
        size = G and G.GAME and G.GAME.pack_size,
        cards = area_cards(G and G.pack_cards,"pack"),
    }
end

function State.build_state(mcp, options)
    options=options or {}
    local compact=options.detail=="compact"
    local section=options.section or "all"
    local screen = state_name()
    local function has_hidden(cards)
        for _, card in ipairs(cards or {}) do if card.facing == "back" then return true end end
        return false
    end
    local hidden_hand = has_hidden(G and G.hand and G.hand.cards)
    local function distribution(cards, redact)
        if redact then return {count=#(cards or {}),hidden=true} end
        local result = mcp.util.card_counts(cards)
        result.ranks, result.suits = mcp.JSON.object(result.ranks), mcp.JSON.object(result.suits)
        return result
    end
    local busy = mcp.pending ~= nil or mcp.policy.engine_busy()
    local deck=mcp.observations.deck(mcp,hidden_hand)
    local actions, available_actions = build_actions(mcp)
    mcp.tooltip_context = mcp.util.canonical({language=G and G.SETTINGS and G.SETTINGS.language,
        money=G and G.GAME and G.GAME.dollars,round=primitive_table(G and G.GAME and G.GAME.current_round),
        hand_levels=primitive_table(G and G.GAME and G.GAME.hands),
        deck=deck.remaining,hand=distribution(G and G.hand and G.hand.cards,hidden_hand)})
    local tutorial_button = mcp.policy.tutorial_button(mcp)
    local can_resume, resume_status = mcp.policy.saved_run(mcp)

    local snapshot = {
        state_version = 7,
        mod_version = mcp and mcp.version or "0.0.0",
        timestamp = os.time(),
        screen = screen,
        stage = stage_name(),
        busy = busy,
        pending_action = mcp.pending and {request_id=mcp.pending.request_id, action=mcp.pending.action, status=mcp.pending.status,
            phase=mcp.pending.status=="outcome_unknown" and "uncertain" or mcp.pending.phase or "accepted",stalled=mcp.pending.stalled or false} or nil,
        actionable = (not busy) and #available_actions > 0,
        available_actions = available_actions,
        actions = actions,
        can_resume = can_resume,
        resume_status = resume_status,
        tutorial = {active=G and G.OVERLAY_TUTORIAL ~= nil, step=G and G.OVERLAY_TUTORIAL and G.OVERLAY_TUTORIAL.step,
            section=G and G.SETTINGS and G.SETTINGS.tutorial_progress and G.SETTINGS.tutorial_progress.section,
            awaiting_next=tutorial_button ~= nil,
            expected_button=G and G.OVERLAY_TUTORIAL and G.OVERLAY_TUTORIAL.button_listen},
        readiness = {native_input_locked=mcp.policy.engine_busy(), scene_ready=mcp.policy.ready(mcp),
            result_menu_ready=mcp.policy.result_menu_button(mcp) ~= nil,
            overlay_menu=G and G.OVERLAY_MENU ~= nil,
            completion_checkpoint=mcp.pending and mcp.pending.fence_passed or false},
        session = {
            language = G and G.SETTINGS and G.SETTINGS.language,
            paused = G and G.SETTINGS and G.SETTINGS.paused and true or false,
            speed = G and G.SETTINGS and G.SETTINGS.GAMESPEED,
        },
        run = screen~="MENU" and G.STAGES and G.STAGE==G.STAGES.RUN and build_run(hidden_hand) or nil,
        economy = mcp.observations.economy(mcp),
        run_setup = mcp.observations.setup(mcp,not compact or section=="run_setup"),
        collection = mcp.library and mcp.library.collection(mcp) or nil,
        progress = mcp.library and mcp.library.progress(mcp) or nil,
        notifications = mcp.util.copy(mcp.notifications or {}),
        last_score_report = mcp.last_score_report,
        overlay = {kind=G.OVERLAY_MENU and (mcp.overlay_ref==G.OVERLAY_MENU and mcp.overlay_kind or "native_menu") or nil,
            escapable=G.OVERLAY_MENU and not (G.OVERLAY_MENU.config and G.OVERLAY_MENU.config.no_esc) or false,
            text=mcp.overlay_ref==G.OVERLAY_MENU and mcp.overlay_kind and not ({open_collection=true,open_statistics=true,open_usage=true,open_challenge_progress=true})[mcp.overlay_kind] and mcp.util.ui_text(G.OVERLAY_MENU) or nil},
        hand_levels = mcp.JSON.object({}),
        vouchers = mcp.JSON.object(primitive_table(G and G.GAME and G.GAME.used_vouchers)),
        tags = {},
        deck = deck,
        blind = build_blind(),
        hand = {
            cards = area_cards(G and G.hand,"hand"),
            highlighted_indices = highlighted_indices(G and G.hand),
        },
        jokers = {
            cards = area_cards(G and G.jokers,"jokers"),
            limit = G and G.jokers and G.jokers.config and G.jokers.config.card_limit,
        },
        consumeables = {
            cards = area_cards(G and G.consumeables,"consumeables"),
            limit = G and G.consumeables and G.consumeables.config and G.consumeables.config.card_limit,
        },
        shop = build_shop(),
        pack = build_pack(),
    }
    for key,hand in pairs(G and G.GAME and G.GAME.hands or {}) do
        local visible=hand.visible~=false
        if SMODS and type(SMODS.is_poker_hand_visible)=="function" then
            local ok,value=pcall(SMODS.is_poker_hand_visible,key)
            visible=ok and not not value
        end
        if visible then snapshot.hand_levels[key]={level=hand.level,chips=hand.chips,mult=hand.mult,played=hand.played} end
    end
    local selected,selected_hidden=highlighted_indices(G.hand),false
    for _,index in ipairs(selected) do if G.hand.cards[index].facing=="back" then selected_hidden=true end end
    local preview_available=screen=="SELECTING_HAND" and #selected>0 and not selected_hidden
    snapshot.hand.preview={available=preview_available,
        hidden=selected_hidden,source="native_selection_preview_not_final_score",
        values=nil,
        warning=mcp.util.ui_text(G.boss_warning_text)}
    if preview_available then
        local current=G.GAME.current_round.current_hand or {}
        snapshot.hand.preview.values={handname=current.handname,hand_level=current.hand_level,chips=current.chips,mult=current.mult}
    end
    for _, tag in ipairs(G and G.GAME and G.GAME.tags or {}) do
        snapshot.tags[#snapshot.tags+1] = mcp.observations.tag(mcp,tag)
    end
    local stamp,notifications = snapshot.timestamp,snapshot.notifications
    snapshot.timestamp = nil
    -- Native alert history has its own sequence; a toast arriving must not
    -- invalidate an otherwise unchanged action context.
    snapshot.notifications = nil
    -- Optional resolved setup descriptions are presentation, not action input.
    -- Both views use the same complete public card/deck and eligibility state
    -- for token validation. Do not reuse snapshots across frames or writes.
    local token_snapshot={}
    for key,value in pairs(snapshot) do token_snapshot[key]=value end
    if snapshot.run_setup then
        local setup={challenges=snapshot.run_setup.challenges}
        for _,field in ipairs({"decks","stakes"}) do
            setup[field]={}
            for _,entry in ipairs(snapshot.run_setup[field] or {}) do
                local item={}
                for key,value in pairs(entry) do
                    if key~="description" and key~="description_template" and key~="description_status" then item[key]=value end
                end
                setup[field][#setup[field]+1]=item
            end
        end
        token_snapshot.run_setup=setup
    end
    local signature = mcp.util.canonical(token_snapshot)
    if signature ~= mcp.last_signature then
        mcp.revision = (mcp.revision or 0) + 1
        mcp.last_signature = signature
    end
    snapshot.timestamp = stamp
    snapshot.notifications = notifications
    snapshot.revision = mcp.revision
    snapshot.instance_id = mcp.instance_id
    snapshot.state_token = mcp.instance_id .. ":" .. tostring(mcp.revision)
    if section~="all" then
        return {screen=snapshot.screen,state_token=snapshot.state_token,state_version=snapshot.state_version,
            mod_version=snapshot.mod_version,busy=snapshot.busy,pending_action=snapshot.pending_action,
            [section]=snapshot[section]}
    end
    if compact then
        snapshot.deck={remaining_count=deck.remaining_count,discard_count=deck.discard_count,total_count=deck.total_count}
        snapshot.hand_levels=nil
    end
    return snapshot
end

return State
