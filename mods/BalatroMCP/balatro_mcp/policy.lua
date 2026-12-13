local Policy = {}
local PACK = {TAROT_PACK=true, PLANET_PACK=true, SPECTRAL_PACK=true, STANDARD_PACK=true, BUFFOON_PACK=true,
    SMODS_BOOSTER_OPENED=true}
local SCREENS = {MENU=true, BLIND_SELECT=true, SELECTING_HAND=true, ROUND_EVAL=true, SHOP=true, GAME_OVER=true}

function Policy.area(name)
    local areas = {
        hand=G and G.hand, jokers=G and G.jokers, consumeables=G and G.consumeables,
        shop_jokers=G and G.shop_jokers, shop_vouchers=G and G.shop_vouchers,
        shop_booster=G and G.shop_booster, pack=G and G.pack_cards,
    }
    return areas[name]
end

function Policy.engine_busy()
    if not G then return true end
    if G.screenwipe then return true end
    if G.CONTROLLER and G.CONTROLLER.locked then return true end
    for key, value in pairs(G.CONTROLLER and G.CONTROLLER.locks or {}) do
        if value and key ~= "frame" and key ~= "frame_set" then return true end
    end
    -- Native queues also contain conditions waiting for player input. Their
    -- presence is not an input lock and must not block the action they await.
    return false
end

function Policy.tutorial_button(mcp)
    local overlay = G and G.OVERLAY_TUTORIAL
    return overlay and mcp.util.find_button(overlay.Jimbo, "tut_next") or nil
end

function Policy.is_pack(screen)
    return PACK[screen] == true
end

function Policy.stake_unlocked(deck_key, index)
    local stake=G.P_CENTER_POOLS and G.P_CENTER_POOLS.Stake and G.P_CENTER_POOLS.Stake[index]
    if SMODS and type(SMODS.stake_is_unlocked)=="function" and stake then
        local ok,value=pcall(SMODS.stake_is_unlocked,stake.key,deck_key)
        return ok and not not value
    end
    if index==1 then return true end
    if type(get_deck_win_stake)=="function" then
        local ok,value=pcall(get_deck_win_stake,deck_key)
        return ok and index<=(value or 0)+1
    end
    return false
end

function Policy.challenge_unlocked(challenge)
    if type(challenge.unlocked)=="function" then
        local ok,value=pcall(challenge.unlocked,challenge)
        return ok and not not value
    end
    return challenge.unlocked==true
end

function Policy.endless_button(mcp)
    if not (G and G.GAME and G.GAME.won) then return nil end
    local start=mcp.util.find_button(G.OVERLAY_MENU,"notify_then_setup_run")
    if not start or start.config.id~="from_game_won" then return nil end
    return mcp.util.find_button(G.OVERLAY_MENU,"exit_overlay_menu")
end

function Policy.saved_run(mcp)
    if not G or mcp.util.screen() ~= "MENU" then return false, "not_main_menu" end
    local check = G.FUNCS and G.FUNCS.can_continue
    if type(check) ~= "function" then return false, "save_check_failed" end
    -- The game loads this cache lazily when its run-setup screen opens. Ask the
    -- native gate to read/validate the active profile; nil cache is not no save.
    local ok, available = pcall(check, {config={func=true}})
    if not ok then return false, "save_check_failed" end
    if not available then return false, "no_saved_run_available" end
    if type(G.SAVED_GAME) ~= "table" or type(G.SAVED_GAME.GAME) ~= "table" or type(G.SAVED_GAME.STATE) ~= "number" then
        return false, "saved_run_invalid"
    end
    if SMODS and SMODS.Scoring_Calculations then
        local params = G.SAVED_GAME.GAME.starting_params
        local scoring = G.SAVED_GAME.SCORING_CALC
        if type(params) ~= "table" or type(params.play_limit) ~= "number" or type(params.discard_limit) ~= "number" or
            type(scoring) ~= "table" or not SMODS.Scoring_Calculations[scoring.key] then
            return false, "saved_run_incompatible"
        end
    end
    return true, "available"
end

function Policy.cash_out_button(mcp)
    if not G or not G.round_eval then return nil end
    local button = mcp.util.find_button(G.round_eval, "cash_out")
    if button then return button end
    -- The native payout event creates a separate UIBox aligned to round_eval;
    -- it is registered in G.I.UIBOX, not in round_eval's children.
    for _, box in ipairs(G.I and G.I.UIBOX or {}) do
        if box.config and box.config.major == G.round_eval then
            button = mcp.util.find_button(box, "cash_out")
            if button then return button end
        end
    end
end

function Policy.result_menu_button(mcp)
    if not G or not G.GAME then return nil end
    local screen = mcp.util.screen()
    local menu = mcp.util.find_button(G.OVERLAY_MENU, "go_to_menu")
    if screen == "GAME_OVER" then return menu end
    if not G.GAME.won then return nil end
    local start = mcp.util.find_button(G.OVERLAY_MENU, "notify_then_setup_run")
    if menu and start and start.config.id == "from_game_won" then return menu end
    -- A resumed winning checkpoint has already acknowledged its victory
    -- overlay. Ending a completed won round is still allowed, never combat.
    if screen == "ROUND_EVAL" and Policy.cash_out_button(mcp) then return {config={button="go_to_menu"}} end
end

function Policy.ready(mcp)
    if not G or Policy.engine_busy() then return false end
    local screen = mcp.util.screen()
    if Policy.result_menu_button(mcp) then return true end
    if mcp.overlay_kind and mcp.overlay_ref==G.OVERLAY_MENU and G.OVERLAY_MENU then return true end
    if G.OVERLAY_MENU or (G.SETTINGS and G.SETTINGS.paused and not G.OVERLAY_TUTORIAL) then return false end
    if screen == "SELECTING_HAND" then return G.hand ~= nil and type(G.hand.cards) == "table" and #G.hand.cards > 0 end
    if screen == "BLIND_SELECT" then return G.blind_select ~= nil and G.blind_prompt_box ~= nil end
    if screen == "SHOP" then return G.shop ~= nil end
    if screen == "ROUND_EVAL" then return G.round_eval ~= nil end
    if PACK[screen] then
        if G.GAME and (G.GAME.STOP_USE or 0) > 0 then return false end
        if not G.pack_cards or type(G.pack_cards.cards) ~= "table" or #G.pack_cards.cards == 0 then return false end
        for _, card in ipairs(G.pack_cards.cards) do if card.facing == "back" then return false end end
        local booster = SMODS and SMODS.OPENED_BOOSTER
        local draws_hand = screen == "TAROT_PACK" or screen == "SPECTRAL_PACK" or
            (booster and booster.config and booster.config.center and booster.config.center.draw_hand)
        if draws_hand and G.deck and type(G.deck.cards) == "table" and #G.deck.cards > 0 then
            return G.hand ~= nil and type(G.hand.cards) == "table" and
                (#G.hand.cards > 0 or (G.hand.config and G.hand.config.card_limit <= 0)) or false
        end
        return true
    end
    return SCREENS[screen] == true
end

local function native_gate(name, card, expected)
    local fn = G and G.FUNCS and G.FUNCS[name]
    if type(fn) ~= "function" then return false end
    local event = {config={ref_table=card}, children={},UIBox={states={visible=true}}}
    local ok = pcall(fn, event)
    return ok and event.config.button == expected
end

local function capacity(card)
    local ability = card.ability or {}
    local extra = ability.card_limit or (card.edition and card.edition.negative and 1 or 0)
    local needed=1+(ability.extra_slots_used or 0)
    if ability.set == "Joker" then
        return G.jokers and #G.jokers.cards+needed <= G.jokers.config.card_limit + extra
    elseif ability.consumeable then
        return G.consumeables and #G.consumeables.cards+needed <= G.consumeables.config.card_limit + extra
    end
    return true
end

function Policy.check(mcp, action, request)
    request = request or {}
    if not G or not G.FUNCS then return false, "game_unavailable" end
    if mcp.pending then return false, "action_pending" end
    if Policy.engine_busy() then return false, "game_busy" end
    if action=="continue_endless" then
        local button=Policy.endless_button(mcp)
        return button~=nil,"victory_endless_button_unavailable",button,"exit_overlay_menu"
    end
    if action=="close_overlay" then
        local escapable=type(G.OVERLAY_MENU)=="table" and not (G.OVERLAY_MENU.config and G.OVERLAY_MENU.config.no_esc)
        local button=escapable and (mcp.util.find_button(G.OVERLAY_MENU,"exit_overlay_menu") or {config={}})
        return not not button and type(G.FUNCS.exit_overlay_menu)=="function","overlay_not_escapable",button,"exit_overlay_menu"
    end
    if action == "return_to_menu" then
        local button = mcp.util.find_button(G.OVERLAY_MENU,"go_to_menu") or Policy.result_menu_button(mcp)
        if button then return type(G.FUNCS.go_to_menu) == "function", "menu_callback_unavailable", button end
        local screen=mcp.util.screen()
        if screen=="MENU" then return false,"already_main_menu" end
        if G.OVERLAY_TUTORIAL and G.SETTINGS and G.SETTINGS.paused then return false,"advance_tutorial_first" end
        if G.OVERLAY_MENU and (not G.OVERLAY_MENU.config or G.OVERLAY_MENU.config.no_esc) then return false,"native_menu_unavailable" end
        return (SCREENS[screen] or PACK[screen]) and type(G.FUNCS.options)=="function" and type(G.FUNCS.go_to_menu)=="function","native_menu_unavailable"
    end
    if action == "tutorial_next" then
        local button = Policy.tutorial_button(mcp)
        return button ~= nil and type(G.FUNCS.tut_next) == "function", "tutorial_next_not_ready", button
    end
    if action=="open_collection" then
        local callback=mcp.library.categories[request.category or "overview"]
        if not callback then return false,"invalid_collection_category" end
        if G.OVERLAY_MENU and G.OVERLAY_MENU.config and G.OVERLAY_MENU.config.no_esc then return false,"native_menu_unavailable" end
        if G.OVERLAY_TUTORIAL and G.SETTINGS.paused then return false,"advance_tutorial_first" end
        if not G.OVERLAY_MENU and not Policy.ready(mcp) then return false,"native_menu_unavailable" end
        return type(G.FUNCS[callback])=="function","native_collection_unavailable",{config={}},callback
    end
    if action=="open_statistics" or action=="open_usage" or action=="open_challenge_progress" then
        if G.OVERLAY_MENU and G.OVERLAY_MENU.config and G.OVERLAY_MENU.config.no_esc then return false,"native_menu_unavailable" end
        if G.OVERLAY_TUTORIAL and G.SETTINGS.paused then return false,"advance_tutorial_first" end
        if not G.OVERLAY_MENU and not Policy.ready(mcp) then return false,"native_menu_unavailable" end
        if action=="open_usage" and not mcp.library.usage_categories[request.category or "jokers"] then return false,"invalid_usage_category" end
        local callback=({open_statistics="high_scores",open_usage="usage",open_challenge_progress="challenge_list"})[action]
        return type(G.FUNCS[callback])=="function","native_progress_unavailable",{config={}},callback
    end
    if action=="collection_page" or action=="progress_page" then
        local expected=action=="collection_page" and "open_collection" or "open_challenge_progress"
        if not G.OVERLAY_MENU or mcp.overlay_ref~=G.OVERLAY_MENU or mcp.overlay_kind~=expected then return false,"collection_not_open" end
        local cycle,button=mcp.library.cycle()
        if not cycle then return false,"collection_has_single_page" end
        if type(request.page)~="number" or request.page%1~=0 or request.page<1 or request.page>#cycle.options then return false,"invalid_collection_page" end
        return type(G.FUNCS.option_cycle)=="function" and button~=nil,"native_page_unavailable",button
    end
    if G.OVERLAY_TUTORIAL and G.SETTINGS and G.SETTINGS.paused then return false, "advance_tutorial_first" end
    if G.OVERLAY_MENU or (G.SETTINGS and G.SETTINGS.paused) then return false, "close_game_overlay_first" end
    local screen = mcp.util.screen()
    local util = mcp.util
    if action=="open_run_info" or action=="open_deck_info" or action=="open_hand_levels" then
        if not Policy.ready(mcp) or screen=="MENU" then return false,"run_ui_not_ready" end
        local callback=({open_run_info="run_info",open_deck_info="deck_info",open_hand_levels="current_hands"})[action]
        return type(G.FUNCS[callback])=="function","native_info_unavailable",{config={}},callback
    end
    if action == "resume_run" then
        return Policy.saved_run(mcp)
    elseif action == "start_run" then
        if screen ~= "MENU" then return false, "new_run_requires_main_menu" end
        local stake = request.stake or 1
        if type(stake) ~= "number" or stake % 1 ~= 0 or stake < 1 or stake > 8 then return false, "invalid_stake" end
        local deck=request.deck_key and G.P_CENTERS and G.P_CENTERS[request.deck_key]
        if request.deck_key and (not deck or deck.set~="Back" or deck.omit) then return false,"invalid_deck" end
        if deck and not deck.unlocked then return false,"deck_locked" end
        local current=G.GAME and (G.GAME.viewed_back or G.GAME.selected_back)
        local key=request.deck_key or (current and current.effect and current.effect.center and current.effect.center.key) or "b_red"
        if not Policy.stake_unlocked(key,stake) then return false,"stake_locked" end
        if request.challenge_id then
            if request.seed or request.deck_key or stake~=1 then return false,"challenge_requires_own_deck_white_stake_no_seed" end
            local found
            for _,challenge in ipairs(G.CHALLENGES or {}) do if challenge.id==request.challenge_id then found=challenge; break end end
            if not found then return false,"invalid_challenge" end
            if not Policy.challenge_unlocked(found) then return false,"challenge_locked" end
        end
        return type(G.FUNCS.start_run) == "function", "start_run_unavailable"
    elseif action=="reroll_boss" then
        if screen~="BLIND_SELECT" or not G.blind_select or not G.blind_prompt_box then return false,"blind_ui_not_ready" end
        if G.GAME.round_resets and G.GAME.round_resets.blind_states and G.GAME.round_resets.blind_states.Boss=="Defeated" then return false,"boss_already_defeated" end
        local button=util.find_button(G.blind_prompt_box,"reroll_boss","reroll_boss_button") or util.find_button(G.blind_select,"reroll_boss","reroll_boss_button")
        if not button then return false,"boss_reroll_button_unavailable" end
        local probe={config={},children={{children={{config={}}}},{children={{config={}}}}}}
        local ok=pcall(G.FUNCS.reroll_boss_button,probe)
        return ok and probe.config.button=="reroll_boss","boss_reroll_not_available",button,"reroll_boss"
    elseif action == "select_blind" or action == "skip_blind" then
        if screen ~= "BLIND_SELECT" or not G.blind_select or not G.blind_prompt_box then return false, "blind_ui_not_ready" end
        local blind = G.GAME.blind_on_deck
        local box = G.blind_select_opts and G.blind_select_opts[string.lower(blind or "")]
        if request.blind and request.blind ~= blind then return false, "only_current_blind_selectable" end
        if action == "skip_blind" and blind == "Boss" then return false, "boss_cannot_be_skipped" end
        local button = util.find_button(box, action)
        if not button or not button.UIBox then return false, "blind_button_unavailable" end
        if action == "skip_blind" and not button.UIBox:get_UIE_by_ID("tag_container") then return false, "skip_tag_unavailable" end
        return true, nil, button
    elseif action == "cash_out" then
        if screen ~= "ROUND_EVAL" or not G.round_eval then return false, "round_eval_not_ready" end
        local button = Policy.cash_out_button(mcp)
        if not button or type(G.GAME.current_round.dollars) ~= "number" then return false, "payout_not_ready" end
        return true, nil, button
    elseif action == "end_shop" then
        local button = screen == "SHOP" and util.find_button(G.shop, "toggle_shop")
        return not not button, "shop_button_unavailable", button
    elseif action == "reroll_shop" then
        if screen ~= "SHOP" or not G.shop then return false, "shop_not_ready" end
        return native_gate("can_reroll", nil, "reroll_shop"), "reroll_not_affordable", {config={}}
    elseif action == "play_hand" or action == "discard" or action == "select_cards" or action == "sort_hand" or action == "reorder_cards" then
        if action == "reorder_cards" and request.area == "jokers" then
            return screen == "SHOP" or screen == "SELECTING_HAND" or screen == "BLIND_SELECT" or PACK[screen]==true, "cannot_reorder_now"
        end
        local selecting=action=="select_cards" or action=="sort_hand" or action=="reorder_cards"
        if (screen~="SELECTING_HAND" and not (selecting and PACK[screen])) or not G.hand or type(G.hand.cards)~="table" or #G.hand.cards==0 then return false,"hand_not_ready" end
        if PACK[screen] and not Policy.ready(mcp) then return false,"pack_not_ready" end
        if action == "play_hand" then
            return native_gate("can_play", nil, "play_cards_from_highlighted"), "hand_not_playable", {config={}}
        elseif action == "discard" then
            return native_gate("can_discard", nil, "discard_cards_from_highlighted"), "discard_not_available", {config={}}
        elseif action == "sort_hand" then
            return type(G.FUNCS[request.mode == "suit" and "sort_hand_suit" or "sort_hand_value"]) == "function", "sort_callback_unavailable"
        end
        return true
    elseif action == "buy" or action == "buy_use" or action == "use" or action == "sell" then
        local name = request.area
        local allowed = (action == "buy" or action=="buy_use") and {shop_jokers=true,shop_vouchers=true,shop_booster=true}
            or action == "sell" and {jokers=true,consumeables=true} or {consumeables=true,pack=true}
        if not allowed[name] then return false, "invalid_target_area" end
        if (action == "buy" or action=="buy_use") and screen ~= "SHOP" then return false, "shop_not_active" end
        if name == "pack" and not PACK[screen] then return false, "pack_not_active" end
        if screen=="MENU" then return false,"run_not_active" end
        local area = Policy.area(name)
        local index = request.index
        if not area or type(index) ~= "number" or index % 1 ~= 0 or index < 1 or index > #area.cards then return false, "invalid_index" end
        local card = area.cards[index]
        if card.facing == "back" and action~="sell" then return false, "card_face_down" end
        local event = {config={ref_table=card}}
        if action=="buy_use" then
            if not (card.ability and card.ability.consumeable) then return false,"buy_and_use_requires_consumable" end
            event.config.id="buy_and_use"
            return native_gate("can_buy_and_use",card,"buy_from_shop"),"card_cannot_be_bought_and_used",event,"buy_from_shop"
        elseif action == "buy" then
            if not capacity(card) then return false, "inventory_full" end
            local set = card.ability and card.ability.set
            local gate = set == "Voucher" and "can_redeem" or set == "Booster" and "can_open" or "can_buy"
            local callback = (set == "Voucher" or set == "Booster") and "use_card" or "buy_from_shop"
            return native_gate(gate, card, callback), "cannot_afford_or_buy", event, callback
        elseif action == "sell" then
            return native_gate("can_sell_card", card, "sell_card"), "card_cannot_be_sold", event, "sell_card"
        elseif name == "pack" then
            if not capacity(card) then return false, "inventory_full" end
            local set = card.ability and card.ability.set
            if set == "Joker" or set == "Default" or set == "Enhanced" then return true, nil, event, "use_card" end
        end
        return native_gate("can_use_consumeable", card, "use_card"), "consumable_not_usable_with_current_selection", event, "use_card"
    elseif action == "skip_booster" then
        if not PACK[screen] then return false, "pack_not_active" end
        return native_gate("can_skip_booster", nil, "skip_booster"), "pack_not_ready", {config={}}
    end
    return false, "unknown_action"
end

function Policy.available(mcp)
    local result = {}
    local tools = {start_run="start_run", resume_run="resume_run", tutorial_next="advance_tutorial", select_blind="choose_blind", skip_blind="choose_blind",
        select_cards="select_hand",reroll_boss="manage_run",continue_endless="manage_run",open_run_info="manage_run",open_deck_info="manage_run",open_hand_levels="manage_run",open_collection="manage_run",collection_page="manage_run",open_statistics="manage_run",open_usage="manage_run",open_challenge_progress="manage_run",progress_page="manage_run",close_overlay="manage_run",
        play_hand="play_hand", discard="discard", cash_out="cash_out", end_shop="manage_shop",
        reroll_shop="manage_shop", buy="manage_shop", buy_use="manage_shop", use="manage_card", sell="manage_card",
        skip_booster="skip_booster", return_to_menu="return_to_menu", reorder_cards="reorder_cards", sort_hand="sort_hand"}
    local function add(action, args)
        local enabled, reason = Policy.check(mcp, action, args)
        local selected_ok = enabled
        local selection_required = action == "play_hand" or action == "discard"
        if selection_required and not enabled and (reason == "hand_not_playable" or reason == "discard_not_available") then
            local selectable = Policy.check(mcp, "select_cards", {})
            local round = G.GAME and G.GAME.current_round or {}
            enabled = selectable and G.hand and #G.hand.cards > 0 and
                (action ~= "discard" or (round.discards_left or 0) > 0) and
                (action ~= "play_hand" or not (G.GAME.blind and G.GAME.blind.block_play))
        end
        local tool_args = mcp.util.copy(args or {})
        if action == "select_blind" or action == "skip_blind" then tool_args={choice=action == "select_blind" and "select" or "skip"}
        elseif action == "buy" or action == "buy_use" or action == "use" or action == "sell" then tool_args.operation=action=="buy_use" and "buy_and_use" or action
        elseif action == "reroll_shop" then tool_args={operation="reroll"}
        elseif action == "end_shop" then tool_args={operation="leave"}
        elseif tools[action]=="manage_run" then tool_args.operation=({open_run_info="run_info",open_deck_info="deck_info",open_hand_levels="hand_levels",open_collection="collection",open_statistics="statistics",open_usage="usage",open_challenge_progress="challenge_progress"})[action] or action end
        local target_selection
        if action=="use" then
            local area=Policy.area(args.area)
            local card=area and area.cards[args.index]
            if card and card.facing~="back" then target_selection=mcp.observations.targets(card) end
        end
        local current_selection_allowed
        if selection_required then current_selection_allowed=not not selected_ok end
        result[#result+1] = {name=action, tool=tools[action], tool_arguments=mcp.JSON.object(tool_args),
            args=mcp.JSON.object(args or {}), enabled=not not enabled, reason=not enabled and reason or nil,
            requires_card_indices=selection_required or (target_selection and target_selection.required) or action=="select_cards" or nil,
            target_selection=target_selection,
            selection_status=target_selection and target_selection.required and not selected_ok and reason=="consumable_not_usable_with_current_selection" and "choose_valid_targets_then_recheck_native_gate" or nil,
            current_selection_allowed=current_selection_allowed}
    end
    for _, action in ipairs({"start_run","resume_run","tutorial_next","select_blind","skip_blind","select_cards","play_hand","discard","cash_out","end_shop","reroll_shop","reroll_boss","continue_endless","open_run_info","open_deck_info","open_hand_levels","open_collection","open_statistics","open_usage","open_challenge_progress","close_overlay","skip_booster","return_to_menu"}) do add(action) end
    if mcp.library and G.OVERLAY_MENU and mcp.overlay_ref==G.OVERLAY_MENU and (mcp.overlay_kind=="open_collection" or mcp.overlay_kind=="open_challenge_progress") then
        local cycle=mcp.library.cycle()
        local action=mcp.overlay_kind=="open_collection" and "collection_page" or "progress_page"
        if cycle and #cycle.options>1 then
            if cycle.current_option>1 then add(action,{page=cycle.current_option-1}) end
            if cycle.current_option<#cycle.options then add(action,{page=cycle.current_option+1}) end
        end
    end
    add("reorder_cards", {area="hand"})
    add("reorder_cards", {area="jokers"})
    add("sort_hand", {mode="value"})
    add("sort_hand", {mode="suit"})
    for _, spec in ipairs({{"buy","shop_jokers"},{"buy_use","shop_jokers"},{"buy","shop_vouchers"},{"buy","shop_booster"},{"use","pack"},{"use","consumeables"},{"sell","consumeables"},{"sell","jokers"}}) do
        local area = Policy.area(spec[2])
        for index,card in ipairs(area and area.cards or {}) do
            if spec[1]~="buy_use" or (card.facing~="back" and card.ability and card.ability.consumeable) then add(spec[1], {area=spec[2],index=index}) end
        end
    end
    return result
end

return Policy
