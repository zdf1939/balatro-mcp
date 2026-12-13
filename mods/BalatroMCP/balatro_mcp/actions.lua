local Actions = {}
local FIELDS = {
    start_run={stake=true,seed=true,deck_key=true,challenge_id=true}, resume_run={}, tutorial_next={}, select_blind={blind=true}, skip_blind={},
    select_cards={card_indices=true}, play_hand={card_indices=true}, discard={card_indices=true},
    sort_hand={mode=true}, reorder_cards={area=true,order=true}, cash_out={}, end_shop={}, reroll_shop={},
    buy={area=true,index=true},buy_use={area=true,index=true}, use={area=true,index=true,card_indices=true}, sell={area=true,index=true},
    skip_booster={}, return_to_menu={},reroll_boss={},continue_endless={},
    open_run_info={},open_deck_info={},open_hand_levels={},open_collection={category=true},collection_page={page=true},close_overlay={},
    open_statistics={},open_usage={category=true},open_challenge_progress={},progress_page={page=true},
}
local CALLBACKS = {start_run="start_run",tutorial_next="tut_next",select_blind="select_blind",skip_blind="skip_blind",
    play_hand="play_cards_from_highlighted",discard="discard_cards_from_highlighted",cash_out="cash_out",
    end_shop="toggle_shop",reroll_shop="reroll_shop",skip_booster="skip_booster",return_to_menu="go_to_menu"}

local function fail(code, message, details, status)
    return nil, {code=code,message=message or code,details=details,status=status or 409,retryable=false}
end

-- Observe completion of the native deferred money event, rather than assuming
-- inventory removal means payment has already happened. The native callback
-- remains the only code that changes money; our marker has identical queue
-- ordering/clear behavior and never predicts the final balance.
function Actions.track_money(mcp, native, amount, instant)
    local pending=mcp.pending
    local paid_action=pending and ({buy=true,buy_use=true,sell=true,reroll_shop=true})[pending.action]
    if not paid_action or instant or not G.E_MANAGER or not Event then return native(amount,instant) end
    pending.money_wait=(pending.money_wait or 0)+1
    local result=native(amount,instant)
    G.E_MANAGER:add_event(Event({trigger="immediate",blocking=false,blockable=true,func=function()
        pending.money_wait=pending.money_wait-1
        return true
    end}))
    return result
end

local function select_cards(indices)
    G.hand:unhighlight_all()
    for _, index in ipairs(indices) do
        if not G.hand.cards[index].highlighted then G.hand:add_to_highlighted(G.hand.cards[index], true) end
    end
end

local function public_summary(mcp)
    local game,round=G.GAME or {},(G.GAME or {}).current_round or {}
    return {screen=mcp.util.screen(),dollars=game.dollars,chips=game.chips,
        hands_left=round.hands_left,discards_left=round.discards_left,
        hand_count=#(G.hand and G.hand.cards or {}),joker_count=#(G.jokers and G.jokers.cards or {}),
        consumable_count=#(G.consumeables and G.consumeables.cards or {})}
end

local function receipt(mcp, record, replayed, options)
    local result={request_id=record.request_id,action=record.action,status=record.status,
        phase=record.status=="completed" and "completed" or record.status=="outcome_unknown" and "uncertain" or record.phase or "accepted",
        replayed=replayed or false,stalled=record.stalled or false,error=record.error,
        archived=record.archived or nil,
        card_moves=record.card_moves,
        target=record.target,changes=record.changes,
        score_report=record.score_report,
        persistence={confirmed=false,boundary="native_game_save_checkpoints_not_action_receipts"}}
    if options and options.receipt_only then
        result.observation={screen=mcp.util.screen(),busy=mcp.pending~=nil or mcp.policy.engine_busy(),
            pending_action=mcp.pending and {request_id=mcp.pending.request_id,action=mcp.pending.action} or nil}
    else result.state=mcp.state.build_state(mcp,options) end
    return result
end

function Actions.result(mcp, id, options)
    local record = (mcp.requests or {})[id]
    if not record then return fail("unknown_request", "No receipt in this game instance; do not replay an uncertain action with a new ID.", nil, 404) end
    return receipt(mcp, record,false,options)
end

function Actions.history(mcp)
    local history = {}
    for index=#(mcp.request_order or {}),math.max(1,#(mcp.request_order or {})-19),-1 do
        local record = mcp.requests[mcp.request_order[index]]
        history[#history+1]={request_id=record.request_id,action=record.action,status=record.status,error=record.error,
            target=record.target,changes=record.changes,card_moves=record.card_moves}
    end
    return {history=history}
end

local function shop_signature(mcp)
    local cards = {}
    for _, card in ipairs(G and G.shop_jokers and G.shop_jokers.cards or {}) do cards[#cards+1]=tostring(card) end
    return table.concat(cards, ",")
end

local function outcome_observed(mcp, pending)
    local screen = mcp.util.screen()
    local round = G and G.GAME and G.GAME.current_round or {}
    local action = pending.action
    if action == "start_run" then return screen == "BLIND_SELECT" end
    if action == "resume_run" then
        -- Native loading installs the saved GAME table, then may replay the
        -- saved ACTION and move past the saved STATE before input unlocks.
        return G and G.STAGES and G.STAGE == G.STAGES.RUN and screen ~= "MENU" and
            pending.resume_game ~= nil and G.GAME == pending.resume_game
    end
    if action == "tutorial_next" then
        return not G.OVERLAY_TUTORIAL or G.OVERLAY_TUTORIAL.step ~= pending.tutorial_step
    end
    if action == "select_blind" then return screen == "SELECTING_HAND" or screen == "ROUND_EVAL" or screen == "GAME_OVER" end
    if action == "skip_blind" then return G.GAME.blind_on_deck ~= pending.before_blind end
    if action == "cash_out" then
        local expected = G.GAME and G.GAME.shop and G.GAME.shop.joker_max
        return screen == "SHOP" and type(expected) == "number" and
            (expected == 0 or (G.shop_jokers and type(G.shop_jokers.cards) == "table" and #G.shop_jokers.cards >= expected))
    end
    if action == "end_shop" then return screen == "BLIND_SELECT" end
    if action == "return_to_menu" then return screen == "MENU" end
    if action=="open_run_info" or action=="open_deck_info" or action=="open_hand_levels" then return G.OVERLAY_MENU~=nil end
    if action=="open_collection" then return G.OVERLAY_MENU~=nil and mcp.overlay_ref==G.OVERLAY_MENU end
    if action=="open_statistics" or action=="open_usage" or action=="open_challenge_progress" then return G.OVERLAY_MENU~=nil and mcp.overlay_ref==G.OVERLAY_MENU end
    if action=="collection_page" or action=="progress_page" then
        local cycle=mcp.library.cycle()
        return cycle and cycle.current_option==pending.page
    end
    if action=="close_overlay" or action=="continue_endless" then return G.OVERLAY_MENU==nil end
    if action=="reroll_boss" then
        return G.GAME.round_resets.boss_rerolled and
            (G.GAME.round_resets.blind_choices.Boss~=pending.boss_before or
                (G.blind_select_opts and G.blind_select_opts.boss~=pending.boss_box_before))
    end
    if action == "play_hand" then
        return (screen=="SELECTING_HAND" and (round.hands_played or 0)>pending.hands_played) or
            (screen=="ROUND_EVAL" and (mcp.policy.cash_out_button(mcp)~=nil or mcp.policy.result_menu_button(mcp)~=nil)) or screen=="GAME_OVER"
    end
    if action == "discard" then return (round.discards_used or 0) > pending.discards_used end
    if action == "reroll_shop" then
        for _,card in ipairs(G.shop_jokers and G.shop_jokers.cards or {}) do if card.facing=="back" then return false end end
        return shop_signature(mcp) ~= pending.shop_before
    end
    if action == "reorder_cards" then
        local area = mcp.policy.area(pending.area)
        for index, card in ipairs(pending.expected_order or {}) do
            if not area or area.cards[index] ~= card then return false end
        end
        return true
    end
    if action=="select_cards" then
        for index,card in ipairs(G.hand.cards) do
            if (not not card.highlighted)~=(not not pending.selected_indices[index]) then return false end
        end
        return true
    end
    -- Opening and choosing from a pack are separate actions. Completion waits
    -- for the pack scene (and Policy.ready's populated choices), not a choice.
    if action == "buy" and pending.target_set == "Booster" then
        return mcp.policy.is_pack(screen) and G.pack_cards ~= pending.pack_before
    end
    if action == "skip_booster" or (action == "use" and pending.area == "pack") then
        -- Closing a pack can trigger another native pack with the same
        -- screen and choice count. Track the original card area instead.
        local same_pack = mcp.policy.is_pack(screen) and G.pack_cards == pending.pack_before
        if action == "skip_booster" then return not same_pack end
        if same_pack and (pending.pack_choices <= 1 or
            (G.GAME.pack_choices or pending.pack_choices) >= pending.pack_choices) then return false end
    end
    if action=="buy_use" and (G.GAME.STOP_USE or 0)>0 then return false end
    if action == "buy" or action=="buy_use" or action == "use" or action == "sell" then
        local area = pending.area == "pack" and pending.pack_before or mcp.policy.area(pending.area)
        for _, card in ipairs(area and area.cards or {}) do if card == pending.target_card then return false end end
        return true
    end
    return true
end

function Actions.update(mcp)
    local pending = mcp.pending
    if not pending or pending.status == "outcome_unknown" then return end
    local ok, completed = pcall(function()
        local information=({open_run_info=true,open_deck_info=true,open_hand_levels=true,open_collection=true,
            open_statistics=true,open_usage=true,open_challenge_progress=true,collection_page=true,progress_page=true})[pending.action]
        return pending.fence_passed and (pending.money_wait or 0)==0 and (mcp.frame or 0) > pending.accepted_frame + 1 and
            (information or mcp.util.screen()=="MENU" or G.OVERLAY_MENU or not G.GAME or (G.GAME.STOP_USE or 0)==0) and
            mcp.policy.ready(mcp) and outcome_observed(mcp, pending)
    end)
    if not ok then
        pending.status, pending.error = "outcome_unknown", "Bridge completion check failed; inspect the game and retain this request ID. Do not replay the action."
        return
    end
    if completed then
        if mcp.telemetry then mcp.telemetry.finish(mcp,pending) end
        local after=public_summary(mcp)
        pending.changes=mcp.JSON.object({})
        for key,value in pairs(after) do
            if pending.before[key]~=value then pending.changes[key]={before=pending.before[key],after=value} end
        end
        pending.status = "completed"
        pending.stalled = false
        mcp.pending = nil
        -- Keep replay tombstones for this process, but release all native
        -- object references as soon as completion has been observed.
        pending.target_card,pending.expected_order,pending.pack_before=nil,nil,nil
        pending.boss_box_before,pending.before,pending.selected_indices=nil,nil,nil
        pending.resume_game=nil
        local old_id=mcp.request_order[#mcp.request_order-256]
        local old=old_id and mcp.requests[old_id]
        if old and old.status=="completed" then
            mcp.requests[old_id]={request_id=old.request_id,action=old.action,signature=old.signature,
                status=old.status,error=old.error,archived=true}
        end
    elseif mcp.util.time() - pending.accepted_at > 45 then pending.stalled = true end
end

function Actions.execute(mcp, request, options)
    if type(request) ~= "table" then return fail("invalid_request", "Expected an object", nil, 400) end
    local action, id = request.action, request.request_id
    if not FIELDS[action] then return fail("unknown_action", "Action is not allowlisted", nil, 400) end
    if type(id) ~= "string" or #id < 8 or #id > 80 or not id:match("^[A-Za-z0-9_-]+$") then return fail("invalid_request_id", nil, nil, 400) end
    for key in pairs(request) do
        if key ~= "action" and key ~= "request_id" and key ~= "state_token" and not FIELDS[action][key] then return fail("unknown_parameter", tostring(key), nil, 400) end
    end
    local signature = mcp.util.canonical(request)
    mcp.requests, mcp.request_order = mcp.requests or {}, mcp.request_order or {}
    if mcp.requests[id] then
        if mcp.requests[id].signature ~= signature then return fail("request_id_conflict", "Use one ID for one immutable request") end
        return receipt(mcp, mcp.requests[id], true,options)
    end
    local state = mcp.state.build_state(mcp,{detail="compact"})
    if request.state_token ~= state.state_token then return fail("stale_state", "Read the current state before choosing another action", {state_token=state.state_token}) end
    if mcp.pending then return fail("action_pending", "Query the previous receipt; do not submit a new action") end
    if mcp.policy.engine_busy() then return fail("game_busy", "Wait for the native game transition or close its overlay") end
    if action=="select_cards" and request.card_indices==nil then return fail("invalid_selection","Supply card_indices, including [] to unselect",nil,400) end
    if request.card_indices~=nil and action~="select_cards" and action~="play_hand" and action~="discard" and action~="use" then return fail("invalid_selection",nil,nil,400) end
    -- Reject wrong screens/overlays BEFORE changing native selection. In
    -- particular, a shop consumable must not select stale combat hand objects.
    if request.card_indices~=nil then
        local selectable,why=mcp.policy.check(mcp,"select_cards",{})
        if not selectable then return fail(why) end
    end
    local selected, old_selection
    if request.card_indices ~= nil then
        if not G or not G.hand or not G.hand.cards then return fail("hand_not_ready") end
        local err
        selected, err = mcp.util.array_indices(request.card_indices, #(G.hand and G.hand.cards or {}), action == "select_cards")
        if not selected then return fail("invalid_selection", err, nil, 400) end
        local requested={}
        for _,index in ipairs(selected) do requested[index]=true end
        for index,card in ipairs(G.hand.cards) do
            if card.ability and card.ability.forced_selection and not requested[index] then
                return fail("forced_selection","Include every visibly forced hand card; it cannot be unselected")
            end
        end
        old_selection = {}
        for index, card in ipairs(G.hand.cards) do if card.highlighted then old_selection[#old_selection+1]=index end end
        select_cards(selected)
        if #G.hand.highlighted ~= #selected then select_cards(old_selection); return fail("selection_rejected", "Native hand selection rejected the requested cards") end
    end
    local allowed, reason, event, callback = mcp.policy.check(mcp, action, request)
    if not allowed then
        if old_selection then select_cards(old_selection) end
        return fail(reason or "invalid_action")
    end
    if action == "start_run" and request.seed ~= nil and (type(request.seed) ~= "string" or #request.seed > 16 or not request.seed:match("^[A-Za-z0-9]+$")) then return fail("invalid_seed", nil, nil, 400) end
    if action == "sort_hand" and request.mode ~= "value" and request.mode ~= "suit" then return fail("invalid_sort_mode", nil, nil, 400) end
    local order, area
    if action == "reorder_cards" then
        area = mcp.policy.area(request.area)
        if not area or (request.area ~= "hand" and request.area ~= "jokers") then return fail("invalid_target_area") end
        order = request.order
        if type(order) ~= "table" or #order ~= #area.cards then return fail("invalid_order", "Supply a permutation of every current card index") end
        local seen = {}
        for position, index in ipairs(order) do
            if type(index) ~= "number" or index % 1 ~= 0 or not area.cards[index] or seen[index] then return fail("invalid_order") end
            seen[index] = true
            if area.cards[index].pinned and not area.cards[index].ignore_pinned and index ~= position then
                return fail("card_pinned", "Pinned cards cannot be moved")
            end
        end
    end
    local round = G.GAME and G.GAME.current_round or {}
    local area = request.area and mcp.policy.area(request.area)
    local selected_indices={}
    for _,index in ipairs(selected or {}) do selected_indices[index]=true end
    local target_card=area and area.cards[request.index]
    local target_known=target_card and target_card.facing~="back" and not mcp.util.identity_hidden(target_card,mcp.util.tooltip_details(target_card))
    local record = {request_id=id,action=action,signature=signature,status="accepted",accepted_frame=mcp.frame or 0,accepted_at=mcp.util.time(),
        before=public_summary(mcp),selected_indices=selected_indices,
        target=mcp.JSON.object({area=request.area,index=request.index,card_indices=mcp.util.copy(request.card_indices),order=mcp.util.copy(request.order),
            mode=request.mode,deck_key=request.deck_key,stake=request.stake,challenge_id=request.challenge_id,category=request.category,page=request.page,
            key=target_known and target_card.config and target_card.config.center and target_card.config.center.key or nil}),
        boss_before=G.GAME and G.GAME.round_resets and G.GAME.round_resets.blind_choices and G.GAME.round_resets.blind_choices.Boss,
        boss_box_before=G.blind_select_opts and G.blind_select_opts.boss,
        before_blind=G.GAME and G.GAME.blind_on_deck, hands_played=round.hands_played or 0,
        discards_used=round.discards_used or 0, shop_before=shop_signature(mcp), area=request.area,
        target_card=area and area.cards[request.index], tutorial_step=G.OVERLAY_TUTORIAL and G.OVERLAY_TUTORIAL.step,
        target_set=area and area.cards[request.index] and area.cards[request.index].ability and area.cards[request.index].ability.set,
        pack_choices=request.area == "pack" and (G.GAME.pack_choices or 1) or nil,
        pack_before=G.pack_cards,
        resume_game=action == "resume_run" and G.SAVED_GAME.GAME or nil,page=request.page}
    mcp.requests[id], mcp.pending = record, record
    if action=="play_hand" and mcp.telemetry then mcp.telemetry.begin(record) end
    mcp.request_order[#mcp.request_order+1] = id
    local ok = pcall(function()
        if action == "select_cards" then
            -- Selection was atomically validated before the receipt was reserved.
        elseif action == "sort_hand" then
            local before = {}
            for index, card in ipairs(G.hand.cards) do before[card]=index end
            G.FUNCS[request.mode == "suit" and "sort_hand_suit" or "sort_hand_value"]({config={}})
            record.card_moves = {}
            for index, card in ipairs(G.hand.cards) do
                record.card_moves[#record.card_moves+1]={from_index=before[card],to_index=index}
            end
        elseif action == "reorder_cards" then
            local cards = {}
            for _, index in ipairs(order) do cards[#cards+1] = area.cards[index] end
            record.expected_order = {}
            for index, card in ipairs(cards) do record.expected_order[index] = card end
            area.cards = cards
            -- Native drag order is physical left-to-right. align_cards sorts
            -- an area by T.x; update positions to the same requested order.
            for index,card in ipairs(cards) do
                if card.T then card.T.x=(area.T and area.T.x or 0)+index*(G.CARD_W or 1)-(card.T.w or 0)/2 end
            end
            if area.align_cards then area:align_cards() end
        elseif action == "resume_run" then
            mcp.payout_rows,mcp.overlay_kind,mcp.overlay_ref=nil,nil,nil
            G.FUNCS.start_run(nil, {savetext=G.SAVED_GAME})
        elseif action == "start_run" then
            mcp.payout_rows,mcp.overlay_kind,mcp.overlay_ref=nil,nil,nil
            local challenge
            for _,item in ipairs(G.CHALLENGES or {}) do if item.id==request.challenge_id then challenge=item; break end end
            G.FUNCS.start_run(nil, {stake=request.stake or 1,seed=request.seed,
                deck_choice=request.deck_key and G.P_CENTERS[request.deck_key] or nil,challenge=challenge})
        elseif action=="collection_page" or action=="progress_page" then
            local cycle,button=mcp.library.cycle()
            for _=1,#cycle.options do
                cycle=mcp.library.cycle()
                if cycle.current_option==request.page then break end
                cycle,button=mcp.library.cycle(cycle.current_option<request.page and "r" or "l")
                G.FUNCS.option_cycle(button)
            end
        elseif action=="return_to_menu" and not event then
            if G.OVERLAY_MENU then G.FUNCS.exit_overlay_menu() end
            G.FUNCS.options({config={}})
            local button=assert(mcp.util.find_button(G.OVERLAY_MENU,"go_to_menu"),"Native menu button unavailable")
            if type(button.click)=="function" then button:click() else G.FUNCS.go_to_menu(button) end
        else
            local name = callback or CALLBACKS[action]
            assert(type(G.FUNCS[name]) == "function", "Native callback unavailable")
            local information=action=="open_run_info" or action=="open_deck_info" or action=="open_hand_levels" or action=="open_collection" or action=="open_statistics" or action=="open_usage" or action=="open_challenge_progress"
            if information then mcp.overlay_kind=action end
            -- Native UI clicks notify tutorial listeners before the callback.
            if event and type(event.click)=="function" and event.config and event.config.button==name then event:click()
            else G.FUNCS[name](event or {config={}}) end
            if information then mcp.overlay_ref=G.OVERLAY_MENU end
            if action=="open_collection" then mcp.collection_category=request.category or "overview" end
            if action=="open_usage" then
                mcp.usage_category=request.category or "jokers"
                if mcp.usage_category~="jokers" then
                    local tab=assert(mcp.library.usage_tab(mcp.usage_category),"Native statistics tab unavailable")
                    if type(tab.click)=="function" then tab:click() else G.FUNCS.change_tab(tab) end
                end
            end
            if action=="close_overlay" then mcp.overlay_kind,mcp.overlay_ref=nil,nil end
        end
        -- Stage changes clear ordinary events, including events queued by this
        -- bridge. Keep this checkpoint across native clears; action-specific
        -- postconditions, not the checkpoint alone, determine completion.
        if G.E_MANAGER and Event then
            G.E_MANAGER:add_event(Event({trigger="immediate",blocking=false,blockable=false,no_delete=true,pause_force=true,func=function() record.fence_passed=true; return true end}))
        else record.fence_passed=true end
        record.phase="executing"
    end)
    if not ok then
        record.status, record.error = "outcome_unknown", "Native callback failed; inspect the game before restarting. This request will never run again."
    end
    return receipt(mcp, record,false,options)
end

return Actions
