from .conftest import MOD
import pytest
import json


def test_state_token_changes_with_visible_tooltip_but_not_read_time(game):
    game.execute('''G.hand.cards={make_card("Default")}
        G.hand.cards[1].generate_UIBox_ability_table=function(self)
            return {main={{{config={text=tostring(self.ability.extra.chips)}}}}}
        end''')
    first = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    game.execute('test_time=100')
    second = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert first.state_token == second.state_token
    assert second.hand.cards[1].ability is None
    assert second.hand.cards[1].description == "30"
    game.execute('G.hand.cards[1].ability.extra.chips=31')
    third = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert third.revision > second.revision


def test_stale_request_cannot_start_a_run(game):
    result, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="start_run",request_id="test-0001",state_token="old"})')
    assert result is None and error.code == "stale_state"
    assert game.eval('native_calls.start_run') is None


def test_duplicate_write_returns_receipt_and_never_executes_twice(game):
    game.execute('request={action="start_run",request_id="test-0001",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}')
    result = game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')
    assert result.status == "accepted"
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').replayed
    assert game.eval('native_calls.start_run') == 1
    game.execute('G.blind_select={}; G.blind_prompt_box={}; finish_events()')
    result = game.eval('BalatroMCP.actions.result(BalatroMCP,"test-0001")')
    assert result.status == "completed"
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').status == "completed"
    assert game.eval('native_calls.start_run') == 1


def test_request_id_cannot_change_intent(game):
    game.execute('request={action="start_run",request_id="test-0001",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}; BalatroMCP.actions.execute(BalatroMCP,request); request.seed="DIFFERENT"')
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')
    assert error.code == "request_id_conflict"


def test_boss_skip_is_rejected_by_query_and_execution(game):
    game.execute('G.STATE=2; G.blind_select={}; G.blind_prompt_box={}; G.GAME.blind_on_deck="Boss"')
    allowed, reason = game.eval('BalatroMCP.policy.check(BalatroMCP,"skip_blind",{})')
    assert not allowed and reason == "boss_cannot_be_skipped"
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="skip_blind",request_id="test-boss",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == reason
    assert game.eval('native_calls.skip_blind') is None


def test_cash_out_calls_native_callback_and_preserves_pending_events(game):
    game.execute('''G.STATE=4; G.round_eval={children={{config={button="cash_out"}}}};
        G.E_MANAGER.queues.base={{blocking=false,func=function() native_calls.existing_event=true end}}''')
    result = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="cash_out",request_id="test-cash",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert result.status == "accepted"
    assert game.eval('native_calls.cash_out')
    assert game.eval('G.GAME.dollars') == 10  # The bridge did not rewrite rewards.
    game.execute('finish_events()')
    assert game.eval('native_calls.existing_event')


def test_cash_out_finds_separate_native_box_for_current_round_only(game):
    game.execute('''
        G.STATE=4; G.round_eval={UIRoot={children={}}}
        payout_button={config={button="cash_out",id="cash_out_button"}}
        G.I={UIBOX={
            {config={major={}},UIRoot={children={{config={button="cash_out"}}}}},
            {config={major=G.round_eval},UIRoot={children={payout_button}}}
        }}
        G.FUNCS.cash_out=function(e)
            assert(e==payout_button); native_calls.cash_out=(native_calls.cash_out or 0)+1
            e.config.button=nil; G.STATE=5; G.shop={}
        end
        request={action="cash_out",request_id="separate-cashout",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
    ''')
    result = game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')
    assert result.status == "accepted"
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').replayed
    assert game.eval('native_calls.cash_out') == 1


def test_cash_out_waits_for_payout_and_ignores_unrelated_buttons(game):
    game.execute('''
        G.STATE=4; G.round_eval={}; G.GAME.current_round.dollars=nil
        button={config={button="cash_out"}}
        box={config={major=G.round_eval},UIRoot={children={button}}}
        G.I={UIBOX={box}}
    ''')
    assert not game.eval('BalatroMCP.policy.check(BalatroMCP,"cash_out",{})')[0]
    game.execute('G.GAME.current_round.dollars=0')
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"cash_out",{})')[0]
    game.execute('box.config.major={}')
    assert not game.eval('BalatroMCP.policy.check(BalatroMCP,"cash_out",{})')[0]
    game.execute('box.config.major=G.round_eval; button.config.button=nil')
    assert not game.eval('BalatroMCP.policy.check(BalatroMCP,"cash_out",{})')[0]


@pytest.mark.parametrize("screen", ["SMODS_BOOSTER_OPENED", "BUFFOON_PACK", "TAROT_PACK", "PLANET_PACK", "SPECTRAL_PACK", "STANDARD_PACK"])
def test_booster_purchase_completes_when_choices_ready_then_allows_pick(game, screen):
    game.globals().pack_screen = screen
    game.execute('''
        G.STATES[pack_screen]=999; G.STATE=5; G.shop={}
        booster=make_card("Booster",4); G.shop_booster={cards={booster}}
        G.FUNCS.can_open=function(e) e.config.button="use_card" end
        G.FUNCS.use_card=function(e)
            if e.config.ref_table==booster then
                native_calls.open=(native_calls.open or 0)+1
                G.shop_booster.cards={}; G.STATE=999; G.pack_cards={cards={}}
                G.GAME.pack_choices=1; G.GAME.dollars=G.GAME.dollars-4
            else
                native_calls.pick=true
                G.jokers.cards={table.remove(G.pack_cards.cards,1)}
                G.pack_cards=nil; G.STATE=5
            end
        end
        request={action="buy",area="shop_booster",index=1,request_id="open-booster",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
    game.execute('''G.pack_cards.cards={make_card("Joker"),make_card("Joker")}; test_time=60; finish_events()''')
    result = game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)')
    assert result.status == "completed" and result.stalled is False
    assert game.eval('BalatroMCP.pending') is None
    assert game.eval('G.GAME.dollars') == 6
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').replayed
    assert game.eval('native_calls.open') == 1
    game.execute('''
        choice={action="use",area="pack",index=1,request_id="pick-booster",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,choice); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,choice.request_id)').status == "completed"
    assert game.eval('native_calls.pick')


@pytest.mark.parametrize("followup_pack", [False, True])
def test_skip_booster_waits_for_original_pack_to_close(game, followup_pack):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=999
        G.pack_cards={cards={make_card("Joker")}}
        G.FUNCS.can_skip_booster=function(e) e.config.button="skip_booster" end
        G.FUNCS.skip_booster=function() native_calls.skip=true end
        request={action="skip_booster",request_id="skip-pack",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('native_calls.skip')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
    if followup_pack:
        game.execute('G.pack_cards={cards={}}; finish_events()')
        assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
        game.execute('G.pack_cards.cards={make_card("Joker")}; finish_events()')
    else:
        game.execute('G.STATE=5; G.shop={}; G.pack_cards=nil; finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"


@pytest.mark.parametrize("choices", [1, 2])
def test_pack_choice_waits_for_close_or_choice_counter(game, choices):
    game.globals().initial_choices=choices
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=999
        G.GAME.pack_choices=initial_choices; G.pack_cards={cards={make_card("Joker"),make_card("Joker")}}
        G.FUNCS.use_card=function(e) table.remove(G.pack_cards.cards,1) end
        request={action="use",area="pack",index=1,request_id="pack-animation",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
    if choices == 1:
        game.execute('G.STATE=5; G.shop={}; G.pack_cards=nil; finish_events()')
    else:
        game.execute('G.GAME.pack_choices=1; finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"


def test_last_spectral_choice_completes_when_followup_pack_is_ready(game):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=999
        G.GAME.pack_choices=1
        grim=make_card("Spectral"); grim.config.center.key="c_grim"
        G.pack_cards={cards={grim,make_card("Spectral")}}
        G.FUNCS.can_use_consumeable=function(e) e.config.button="use_card" end
        G.FUNCS.use_card=function(e)
            assert(e.config.ref_table==grim)
            native_calls.use=(native_calls.use or 0)+1
            table.remove(G.pack_cards.cards,1)
        end
        request={action="use",area="pack",index=1,request_id="spectral-followup",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.pending.status') == "accepted"
    game.execute('''
        G.pack_cards={cards={make_card("Spectral"),make_card("Spectral")}}
        G.pack_cards.cards[1].facing="back"; finish_events()
    ''')
    assert game.eval('BalatroMCP.pending.status') == "accepted"
    game.execute('G.pack_cards.cards[1].facing="front"; finish_events()')
    receipt = game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)')
    assert receipt.status == "completed" and receipt.state.screen == "SMODS_BOOSTER_OPENED"
    assert receipt.state.actionable and len(receipt.state.pack.cards) == 2
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').replayed
    assert game.eval('native_calls.use') == 1


def test_targeted_pack_waits_for_hand_draw(game):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=999
        SMODS={OPENED_BOOSTER={config={center={draw_hand=true}}}}
        G.pack_cards={cards={make_card("Tarot")}}; G.deck.cards={make_card("Default")}
    ''')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)') is False
    game.execute('G.hand.cards={make_card("Default")}')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)')


def test_pack_ready_waits_for_native_stop_use_counter(game):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=999
        G.pack_cards={cards={make_card("Planet")}}; G.GAME.STOP_USE=1
    ''')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)') is False
    game.execute('G.GAME.STOP_USE=0')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)')


def test_new_booster_does_not_complete_using_previous_pack_area(game):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=999; G.STATE=5; G.shop={}
        previous_pack={cards={make_card("Joker")}}; G.pack_cards=previous_pack
        G.shop_booster={cards={make_card("Booster")}}
        G.FUNCS.can_open=function(e) e.config.button="use_card" end
        G.FUNCS.use_card=function() G.STATE=999; G.shop_booster.cards={} end
        request={action="buy",area="shop_booster",index=1,request_id="fresh-pack-area",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
    game.execute('G.pack_cards={cards={make_card("Joker")}}; finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"


def test_money_capacity_and_area_checks_are_shared(game):
    game.execute('G.STATE=5; G.shop={}; G.shop_jokers={cards={make_card("Joker",50)}}')
    allowed, reason, *_ = game.eval('BalatroMCP.policy.check(BalatroMCP,"buy",{area="shop_jokers",index=1})')
    assert not allowed and reason == "cannot_afford_or_buy"
    game.execute('G.shop_jokers.cards[1].cost=1; G.jokers.cards={make_card("Joker")}')
    allowed, reason = game.eval('BalatroMCP.policy.check(BalatroMCP,"buy",{area="shop_jokers",index=1})')
    assert not allowed and reason == "inventory_full"
    allowed, reason = game.eval('BalatroMCP.policy.check(BalatroMCP,"buy",{area="hand",index=1})')
    assert not allowed and reason == "invalid_target_area"


def test_invalid_selection_is_atomic(game):
    game.execute('G.STATE=3; G.hand.cards={make_card("Default"),make_card("Default")}; G.hand:add_to_highlighted(G.hand.cards[2])')
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="play_hand",request_id="test-play",card_indices={1,9},state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == "invalid_selection"
    assert game.eval('G.hand.highlighted[1] == G.hand.cards[2]')


def test_native_failure_is_never_retried_and_blocks_later_actions(game):
    game.execute('G.FUNCS.start_run=function() native_calls.start_run=(native_calls.start_run or 0)+1; error("partial failure") end; request={action="start_run",request_id="test-fail",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}')
    result = game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')
    assert result.status == "outcome_unknown"
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').status == "outcome_unknown"
    game.execute('test_time=200; finish_events()')
    assert game.eval('BalatroMCP.pending ~= nil')
    assert game.eval('native_calls.start_run') == 1


def test_reorder_requires_full_permutation(game):
    game.execute('G.STATE=3; G.hand.cards={make_card("Default"),make_card("Default")}; first=G.hand.cards[1]')
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="reorder_cards",area="hand",order={2,2},request_id="test-sort",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == "invalid_order"
    assert game.eval('G.hand.cards[1]==first')


def test_pinned_joker_cannot_be_moved_by_reorder(game):
    game.execute('''
        G.STATE=5; G.shop={}; G.jokers.cards={make_card("Joker"),make_card("Joker")}
        G.jokers.cards[1].pinned=true; first=G.jokers.cards[1]
    ''')
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="reorder_cards",area="jokers",order={2,1},request_id="pinned-order",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == "card_pinned"
    assert game.eval('G.jokers.cards[1]==first')


def test_reorder_receipt_checks_independent_requested_order(game):
    game.execute('''
        G.STATE=5; G.shop={}; G.jokers.cards={make_card("Joker"),make_card("Joker")}
        G.jokers.align_cards=function(self) self.cards[1],self.cards[2]=self.cards[2],self.cards[1] end
        request={action="reorder_cards",area="jokers",order={2,1},request_id="native-order",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"


def test_lua_http_auth_origin_and_receipts(game):
    game.execute('package.preload.socket=function() return {bind=function() return nil,"fixture" end} end')
    http = game.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
    game.globals().HTTP = http
    game.execute('server=HTTP.new(BalatroMCP,{port=18081,token=string.rep("x",32)})')
    status, _ = game.eval('server:handle_request({method="GET",path="/state",headers={host="127.0.0.1:18081"}})')
    assert status == 401
    status, _ = game.eval('server:handle_request({method="GET",path="/state",headers={host="evil.example",authorization="Bearer "..string.rep("x",32)}})')
    assert status == 403
    status, _ = game.eval('server:handle_request({method="GET",path="/history",headers={host="127.0.0.1:18081",origin="https://evil.example",authorization="Bearer "..string.rep("x",32)}})')
    assert status == 403
    status, payload = game.eval('server:handle_request({method="GET",path="/history",headers={host="127.0.0.1:18081",authorization="Bearer "..string.rep("x",32)}})')
    assert status == 200 and payload.ok


def test_stalled_action_does_not_unlock_on_elapsed_time(game):
    game.execute('request={action="start_run",request_id="test-slow",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}; BalatroMCP.actions.execute(BalatroMCP,request); test_time=100; BalatroMCP.actions.update(BalatroMCP)')
    assert game.eval('BalatroMCP.pending.stalled')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"test-slow")').status == "accepted"


def test_native_stage_rebuild_does_not_erase_start_completion(game):
    game.execute('''
        G.FUNCS.start_run=function()
            G.E_MANAGER:add_event({no_delete=true,func=function()
                local keep={}
                for _,event in ipairs(G.E_MANAGER.queues.base) do
                    if event.no_delete then keep[#keep+1]=event end
                end
                G.E_MANAGER.queues.base=keep
                G.STATE=2; G.blind_select={}; G.blind_prompt_box={}
                return true
            end})
        end
        request={action="start_run",request_id="native-rebuild",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request)
        local native=table.remove(G.E_MANAGER.queues.base,1)
        native.func()
        finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"native-rebuild")').status == "completed"


def test_waiting_for_player_event_does_not_lock_ready_scene(game):
    game.execute('G.STATE=2; G.blind_select={}; G.blind_prompt_box={}; G.E_MANAGER.queues.base={{blocking=true,complete=false,trigger="condition"}}')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)')


@pytest.mark.parametrize("scene,area", [("SMODS_BOOSTER_OPENED", "pack_cards"), ("SELECTING_HAND", "hand")])
def test_partial_card_area_during_scene_build_never_crashes(game, scene, area):
    game.globals().partial_scene=scene
    game.globals().partial_area=area
    game.execute('G.STATES[partial_scene]=999; G.STATE=999; G[partial_area]={}')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)') is False


def test_cash_out_completion_waits_for_shop_stock(game):
    game.execute('''
        G.STATE=4; G.round_eval={children={{config={button="cash_out"}}}}
        G.GAME.shop={joker_max=2}
        G.FUNCS.cash_out=function()
            G.STATE=5; G.shop={}; G.shop_jokers={cards={}}
        end
        request={action="cash_out",request_id="stock-loading",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "accepted"
    game.execute('G.shop_jokers.cards={make_card("Joker"),make_card("Joker")}; finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"


def test_bridge_update_error_preserves_receipt_without_crashing_game(game):
    game.execute('''
        request={action="start_run",request_id="update-failure",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request)
        BalatroMCP.policy.ready=function() error("private scene details") end
        finish_events()
    ''')
    assert game.eval('BalatroMCP.pending.status') == "outcome_unknown"
    assert "private scene details" not in game.eval('BalatroMCP.pending.error')
    assert game.eval('native_calls.start_run') == 1


def test_start_receipt_never_completes_in_old_menu(game):
    game.execute('''
        G.FUNCS.start_run=function() end
        request={action="start_run",request_id="not-started",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request)
        finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"not-started")').status == "accepted"


def test_tutorial_next_completes_without_skipping_tutorial(game):
    game.execute('''
        G.STATE=2; G.blind_select={}; G.blind_prompt_box={}; G.SETTINGS.paused=true
        G.OVERLAY_TUTORIAL={step=1,Jimbo={children={button={children={{config={button="tut_next"}}}}}}}
        G.FUNCS.tut_next=function() G.OVERLAY_TUTORIAL.step=2; native_calls.tutorial=(native_calls.tutorial or 0)+1 end
        request={action="tutorial_next",request_id="tutorial-next",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"tutorial-next")').status == "completed"
    assert game.eval('G.SETTINGS.tutorial_complete') is None
    assert game.eval('native_calls.tutorial') == 1
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').replayed


def test_resume_uses_existing_native_save(game):
    game.execute('''
        G.SAVED_GAME={STATE=2,GAME=BalatroMCP.util.copy(G.GAME)}
        G.FUNCS.start_run=function(_,args)
            assert(args.savetext==G.SAVED_GAME); native_calls.resumed=true
            G.GAME=args.savetext.GAME; G.STATE=2; G.blind_select={}; G.blind_prompt_box={}
        end
        request={action="resume_run",request_id="resume-existing",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('native_calls.resumed')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"resume-existing")').status == "completed"


def test_resume_completes_after_native_checkpoint_reopens_booster(game):
    game.execute('''
        G.STAGES.MAIN_MENU=0; G.STAGE=G.STAGES.MAIN_MENU
        G.STATES.SMODS_BOOSTER_OPENED=999
        G.SAVED_GAME={STATE=G.STATES.SHOP,GAME=BalatroMCP.util.copy(G.GAME),ACTION={card=42}}
        saved=G.SAVED_GAME
        G.FUNCS.start_run=function(_,args)
            assert(args.savetext==saved)
            native_calls.resumed=(native_calls.resumed or 0)+1
            G.STAGE=G.STAGES.RUN; G.GAME=args.savetext.GAME; G.SAVED_GAME=nil
            -- Native loading can replay the saved use_card and open its pack.
            G.STATE=G.STATES.SMODS_BOOSTER_OPENED; G.pack_cards={cards={}}
        end
        request={action="resume_run",request_id="resume-booster",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('BalatroMCP.pending.status') == "accepted"
    game.execute('''
        G.pack_cards.cards={make_card("Joker")}
        G.CONTROLLER.locks.load=true; finish_events()
    ''')
    assert game.eval('BalatroMCP.pending.status') == "accepted"
    game.execute('G.CONTROLLER.locks.load=nil; finish_events()')
    result = game.eval('BalatroMCP.actions.result(BalatroMCP,"resume-booster",{receipt_only=true})')
    assert result.status == "completed" and result.observation.screen == "SMODS_BOOSTER_OPENED"
    assert result.observation.busy is False and result.stalled is False
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request,{receipt_only=true})').replayed
    assert game.eval('native_calls.resumed') == 1


def test_menu_checks_native_save_before_reporting_no_run(game):
    game.execute('''
        disk_save={VERSION="1.0.1o-FULL",STATE=2,GAME=BalatroMCP.util.copy(G.GAME)}
        G.SETTINGS.profile=2
        G.FUNCS.can_continue=function(e)
            assert(e.config.func and G.SETTINGS.profile==2)
            G.SAVED_GAME=disk_save; native_calls.save_check=true; return true
        end
    ''')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.can_resume and state.resume_status == "available"
    assert game.eval('native_calls.save_check')
    resume = next(a for a in state.actions.values() if a.name == "resume_run")
    assert resume.enabled
    game.execute('''
        G.SAVED_GAME=nil
        G.FUNCS.start_run=function(_,args)
            assert(args.savetext==disk_save); native_calls.resumed=true
            G.GAME=args.savetext.GAME; G.SAVED_GAME=nil; G.STATE=2; G.blind_select={}; G.blind_prompt_box={}
        end
        request={action="resume_run",request_id="resume-cold-cache",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    assert game.eval('native_calls.resumed')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"


def test_resume_respects_native_rejection_even_with_cached_save(game):
    game.execute('''
        G.SAVED_GAME={VERSION="old",STATE=2,GAME={}}
        G.FUNCS.can_continue=function(e) assert(e.config.func); return false end
    ''')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.can_resume is False
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="resume_run",request_id="invalid-save",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == "no_saved_run_available"
    assert game.eval('native_calls.start_run') is None


def test_resume_reports_check_failure_without_starting_replacement_run(game):
    game.execute('G.FUNCS.can_continue=function() error("private decoder failure") end')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.can_resume is False and state.resume_status == "save_check_failed"
    _, error = game.eval('BalatroMCP.actions.execute(BalatroMCP,{action="resume_run",request_id="broken-save",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token})')
    assert error.code == "save_check_failed"
    assert game.eval('native_calls.start_run') is None


def test_incompatible_legacy_save_is_rejected_before_native_load(game):
    game.execute('''
        SMODS={Scoring_Calculations={multiply={}}}
        G.SAVED_GAME={VERSION="1.0.1o-FULL",STATE=2,GAME={starting_params={hand_size=8}}}
    ''')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.can_resume is False and state.resume_status == "saved_run_incompatible"


def test_save_probe_never_runs_during_active_game(game):
    game.execute('G.STATE=3; G.FUNCS.can_continue=function() error("must not load in a run") end')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.can_resume is False and state.resume_status == "not_main_menu"


def test_boss_mixed_table_encodes_without_global_encoder_or_game_mutation(game):
    game.execute('''
        JSON={encode=function() error("ambient encoder must not own bridge responses") end}
        G.GAME.blind.loc_debuff_lines={
            {{strings={"Every hand"},control={}}},
            {{strings={"Discard 2"},control={}}},vars={2}}
        snapshot=BalatroMCP.state.build_state(BalatroMCP)
    ''')
    body = game.eval('BalatroMCP.JSON.encode({ok=true,data=snapshot})')
    data = json.loads(body)["data"]["blind"]["description_lines"]
    assert data["1"][0]["strings"] == ["Every hand"]
    assert data["2"][0]["strings"] == ["Discard 2"]
    assert data["vars"] == [2]
    assert game.eval('G.GAME.blind.loc_debuff_lines[1][1].strings[1]') == "Every hand"
    assert game.eval('G.GAME.blind.loc_debuff_lines.vars[1]') == 2


def test_json_preserves_sparse_numeric_fields_and_standard_arrays(game):
    body = game.eval('BalatroMCP.JSON.encode({sparse={[1]="first",[3]="third"},array={1,2},mixed={[1]="item",vars={2}}})')
    data = json.loads(body)
    assert data["sparse"] == {"1": "first", "3": "third"}
    assert data["array"] == [1, 2]
    assert data["mixed"] == {"1": "item", "vars": [2]}


def test_wire_action_arguments_and_empty_maps_are_objects(game):
    data = json.loads(game.eval('BalatroMCP.JSON.encode(BalatroMCP.state.build_state(BalatroMCP))'))
    assert data["vouchers"] == {}
    assert data["deck"]["remaining"]["ranks"] == {}
    assert data["hand"]["cards"] == []
    for candidate in data["actions"]:
        assert isinstance(candidate["args"], dict)
        assert isinstance(candidate["tool_arguments"], dict)


def test_response_encoding_failure_is_contained_and_original_receipt_survives(game):
    game.execute('package.preload.socket=function() return {bind=function() return nil,"fixture" end} end')
    game.globals().HTTP = game.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
    game.execute('''
        server=HTTP.new(BalatroMCP,{port=18081,token=string.rep("x",32)})
        request={action="start_run",request_id="encoding-failure",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request)
        G.blind_select={}; G.blind_prompt_box={}; finish_events()
        client={buffer="GET /action-result/encoding-failure HTTP/1.1\\r\\nHost: 127.0.0.1:18081\\r\\nAuthorization: Bearer "..string.rep("x",32).."\\r\\n\\r\\n"}
        old_encode=BalatroMCP.JSON.encode
        BalatroMCP.JSON.encode=function() error("private serialization details") end
        server:handle_client(client)
    ''')
    response = game.eval('client.output')
    assert response.startswith("HTTP/1.1 500 ")
    assert "private serialization details" not in response
    assert json.loads(response.split("\r\n\r\n", 1)[1])["error"]["code"] == "response_encoding_failed"
    # A second GET arrives on a new request; the first request's bytes must
    # already have been consumed (including after a serialization error).
    game.execute('BalatroMCP.JSON.encode=old_encode; client.buffer="GET /action-result/encoding-failure HTTP/1.1\\r\\nHost: 127.0.0.1:18081\\r\\nAuthorization: Bearer "..string.rep("x",32).."\\r\\n\\r\\n"; server:handle_client(client)')
    receipt = json.loads(game.eval('client.output').split("\r\n\r\n", 1)[1])["data"]
    assert receipt["status"] == "completed"
    assert receipt["request_id"] == "encoding-failure"
    assert game.eval('native_calls.start_run') == 1


def test_cyclic_response_does_not_escape_to_game_loop(game):
    game.execute('package.preload.socket=function() return {bind=function() return nil,"fixture" end} end')
    game.globals().HTTP = game.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
    game.execute('''
        server=HTTP.new(BalatroMCP,{port=18081,token=string.rep("x",32)})
        payload={}; payload.loop=payload; client={}
        server:write_response(client,200,payload)
    ''')
    assert game.eval('client.output').startswith("HTTP/1.1 500 ")


def test_native_tooltip_resolves_and_caches_dynamic_text(game):
    game.execute('''
        card=make_card("Joker")
        function card:generate_UIBox_ability_table()
            native_calls.tooltip=(native_calls.tooltip or 0)+1
            return {main={{{config={text="Chips +"}},{config={ref_table=self.ability.extra,ref_value="chips"}}}}}
        end
        G.jokers.cards={card}
    ''')
    first = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    second = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert first.jokers.cards[1].description == "Chips +30"
    assert first.jokers.cards[1].description_status == "native_resolved"
    assert first.state_token == second.state_token
    assert game.eval('native_calls.tooltip') == 1
    game.execute('card.ability.extra.chips=40')
    third = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert third.jokers.cards[1].description == "Chips +40"


def test_deck_distribution_excludes_hidden_draw_order(game):
    game.execute('G.deck.cards={{base={suit="Spades",value="Ace"}},{base={suit="Hearts",value="Ace"}}}')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.deck.remaining.ranks.Ace == 2
    assert state.deck.remaining.suits.Spades == 1
    assert state.deck.remaining.cards is None
    assert state.deck.remaining[1] is None


def test_face_down_cards_never_expose_identity_or_tooltip(game):
    game.execute('''
        card=make_card("Default"); card.facing="back"; card.sort_id=123
        card.base={id=14,value="Ace",suit="Spades",nominal=11}
        function card:generate_UIBox_ability_table() error("hidden tooltip must not run") end
        G.hand.cards={card}; G.jokers.cards={card}
        G.shop_jokers={cards={card}}; G.pack_cards={cards={card}}
    ''')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    for card in [state.hand.cards[1], state.jokers.cards[1], state.shop.jokers[1], state.pack.cards[1]]:
        assert set(card.keys()) == {"index", "facing", "hidden", "highlighted"}
        assert card.hidden and card.facing == "back"


def test_hidden_hand_cannot_be_reconstructed_from_counts_preview_or_token(game):
    game.execute('''
        G.STATE=3
        hidden=make_card("Default"); hidden.facing="back"
        hidden.base={id=12,value="Queen",suit="Spades",nominal=10}
        drawn=make_card("Default"); drawn.facing="back"
        drawn.base={id=13,value="King",suit="Hearts",nominal=10}
        G.hand.cards={hidden}; G.deck.cards={drawn}; G.playing_cards={hidden,drawn}
        G.GAME.current_round.current_hand={handname="Royal Flush",chips=999,mult=999}
    ''')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.deck.remaining.ranks is None and state.deck.remaining.suits is None
    assert state.run.current_hand is None and state.hand.preview["values"] is None
    game.execute('hidden.base,drawn.base=drawn.base,hidden.base')
    changed = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.state_token == changed.state_token
    game.execute('hidden.facing="front"')
    revealed = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert revealed.hand.cards[1].rank == "King" and revealed.hand.cards[1].suit == "Hearts"


def test_hidden_shop_and_pack_cards_cannot_be_used_before_reveal(game):
    game.execute('''
        G.STATE=5; G.shop={}; card=make_card("Joker"); card.facing="back"
        G.shop_jokers={cards={card}}
    ''')
    allowed, reason = game.eval('BalatroMCP.policy.check(BalatroMCP,"buy",{area="shop_jokers",index=1})')
    assert not allowed and reason == "card_face_down"


def test_face_down_hand_can_be_played_without_reading_identity(game):
    game.execute('''
        G.STATE=3; card=make_card("Default"); card.facing="back"; G.hand.cards={card}
        G.FUNCS.play_cards_from_highlighted=function() G.GAME.current_round.hands_played=1 end
        request={action="play_hand",card_indices={1},request_id="blind-hand",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    result = game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)')
    assert result.status == "completed" and result.state.hand.cards[1].hidden


@pytest.mark.parametrize("mode", ["value", "suit"])
def test_native_sort_preserves_hidden_faces_and_returns_only_position_changes(game, mode):
    game.globals().sort_mode=mode
    game.execute('''
        G.STATE=3; low=make_card("Default"); high=make_card("Default")
        low.facing="back"; high.facing="back"; G.hand.cards={low,high}
        G.FUNCS.sort_hand_value=function() native_calls.sort_value=true; G.hand.cards={high,low} end
        G.FUNCS.sort_hand_suit=function() native_calls.sort_suit=true; G.hand.cards={high,low} end
        request={action="sort_hand",mode=sort_mode,request_id="native-sort",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,request); finish_events()
    ''')
    result = game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)')
    assert result.status == "completed"
    assert result.card_moves[1].from_index == 2 and result.card_moves[1].to_index == 1
    assert result.card_moves[2].from_index == 1 and result.card_moves[2].to_index == 2
    assert all(c.hidden and c.rank is None and c.sort_id is None for c in result.state.hand.cards.values())
    assert game.eval(f'native_calls.sort_{mode}')


@pytest.mark.parametrize("won,scene", [(True, 4), (False, 6)])
def test_native_result_overlay_allows_return_and_completion(game, won, scene):
    game.globals().result_won=won
    game.globals().result_scene=scene
    game.execute('''
        G.STATE=result_scene; G.GAME.won=result_won; G.SETTINGS.paused=true
        G.OVERLAY_MENU={children={
            {config={button="go_to_menu"}},
            {config={button="notify_then_setup_run",id=result_won and "from_game_won" or "from_game_over"}}
        }}
        G.FUNCS.go_to_menu=function() native_calls.result_menu=true; G.STATE=1; G.OVERLAY_MENU=nil; G.SETTINGS.paused=false end
        request={action="return_to_menu",request_id="native-result",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
    ''')
    assert game.eval('BalatroMCP.policy.ready(BalatroMCP)')
    result = game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')
    assert result.status == "accepted"
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,request.request_id)').status == "completed"
    assert game.eval('native_calls.result_menu')


def test_native_result_and_pause_menu_buttons_allow_return(game):
    game.execute('''
        G.GAME.won=true; G.STATE=4
        G.round_eval={children={{config={button="cash_out"}}}}
        G.FUNCS.go_to_menu=function() end
    ''')
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"return_to_menu",{})')[0]
    game.execute('G.STATE=3; G.OVERLAY_MENU={children={{config={button="go_to_menu"}}}}; G.SETTINGS.paused=true')
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"return_to_menu",{})')[0] is True


def test_action_candidates_name_the_actual_tool_and_selection_requirement(game):
    game.execute('G.STATE=3; G.hand.cards={make_card("Default")}')
    state = game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    candidates = list(state.actions.values())
    play = next(a for a in candidates if a.name == "play_hand")
    assert play.enabled and play.requires_card_indices
    assert play.current_selection_allowed is False
    shop = next(a for a in candidates if a.name == "end_shop")
    assert shop.tool == "manage_shop"
    assert shop.tool_arguments.operation == "leave"
