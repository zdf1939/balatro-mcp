import pytest


def execute(game, action):
    game.execute('request=' + action + '; request.request_id="operation-test"; request.state_token=BalatroMCP.state.build_state(BalatroMCP).state_token')
    return game.eval('BalatroMCP.actions.execute(BalatroMCP,request)')


def test_selection_unselection_and_hidden_preview(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default"),make_card("Default")}
        G.hand.cards[2].facing="back"
        G.GAME.current_round.current_hand={handname="Pair",chips=10,mult=2}
    ''')
    execute(game, '{action="select_cards",card_indices={1}}')
    game.execute('finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "completed"
    assert result.state.hand.preview.available and result.state.hand.preview["values"].handname == "Pair"
    game.execute('request.request_id="hidden-selection"; request.card_indices={2}; request.state_token=BalatroMCP.state.build_state(BalatroMCP).state_token; BalatroMCP.actions.execute(BalatroMCP,request); finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"hidden-selection")')
    assert result.state.hand.preview.hidden and result.state.hand.preview["values"] is None
    game.execute('request.request_id="clear-selection"; request.card_indices={}; request.state_token=BalatroMCP.state.build_state(BalatroMCP).state_token; BalatroMCP.actions.execute(BalatroMCP,request); finish_events()')
    assert game.eval('#G.hand.highlighted') == 0
    assert game.eval('native_calls.play') is None


def test_selection_cannot_mutate_stale_hand_from_shop(game):
    game.execute('G.STATE=5; G.shop={}; G.hand.cards={make_card("Default")}')
    _,error=execute(game, '{action="use",area="consumeables",index=1,card_indices={1}}')
    assert error.code == "hand_not_ready"
    assert not game.eval('G.hand.cards[1].highlighted')


def test_pack_hand_reorder_changes_native_death_direction(game):
    game.execute('''
        G.STATES.TAROT_PACK=99; G.STATE=99; G.pack_cards={cards={make_card("Tarot")}}
        left=make_card("Default"); left.T={x=0,w=1}
        right=make_card("Default"); right.T={x=1,w=0.1}; G.hand.cards={left,right}
        function G.hand:align_cards() table.sort(self.cards,function(a,b) return a.T.x+a.T.w/2<b.T.x+b.T.w/2 end) end
    ''')
    assert execute(game, '{action="reorder_cards",area="hand",order={2,1}}').status == "accepted"
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"
    assert game.eval('G.hand.cards[1]==right and G.hand.cards[2]==left and left.T.x>right.T.x')


def test_native_click_notifies_tutorial_listener_once(game):
    game.execute('''
        G.STATE=2; G.blind_select={}; G.blind_prompt_box={}
        G.OVERLAY_TUTORIAL={button_listen="select_blind"}
        button={config={button="select_blind"},UIBox={}}
        function button:click() native_calls.listener=(native_calls.listener or 0)+1; G.FUNCS.select_blind(self) end
        G.blind_select_opts={small={children={button}}}
        G.FUNCS.select_blind=function() G.STATE=3; G.hand.cards={make_card("Default")}; native_calls.select=(native_calls.select or 0)+1 end
    ''')
    execute(game, '{action="select_blind"}')
    game.execute('finish_events(); BalatroMCP.actions.execute(BalatroMCP,request)')
    assert game.eval('native_calls.listener') == 1
    assert game.eval('native_calls.select') == 1


def test_deck_and_stake_unlocks_checked_before_native_start(game):
    game.execute('''
        G.P_CENTERS={b_blue={key="b_blue",name="Blue Deck",set="Back",unlocked=true},b_locked={key="b_locked",set="Back",unlocked=false}}
        G.P_CENTER_POOLS={Back={G.P_CENTERS.b_blue},Stake={{key="stake_white"},{key="stake_red"},{key="stake_green"}}}
        SMODS={stake_is_unlocked=function(key,deck) assert(deck=="b_blue"); return key~="stake_green" end}
        G.FUNCS.start_run=function(_,args) assert(args.deck_choice==G.P_CENTERS.b_blue and args.stake==2); native_calls.start=true; G.STATE=2; G.blind_select={}; G.blind_prompt_box={} end
    ''')
    _,error=execute(game, '{action="start_run",deck_key="b_locked"}')
    assert error.code == "deck_locked"
    _,error=execute(game, '{action="start_run",deck_key="b_blue",stake=3}')
    assert error.code == "stake_locked"
    assert game.eval('native_calls.start') is None
    execute(game, '{action="start_run",deck_key="b_blue",stake=2}')
    game.execute('finish_events()')
    assert game.eval('native_calls.start')


def test_locked_challenge_never_starts(game):
    game.execute('G.CHALLENGES={{id="locked",unlocked=function() return false end}}')
    _,error=execute(game, '{action="start_run",challenge_id="locked"}')
    assert error.code == "challenge_locked"
    assert game.eval('native_calls.start_run') is None


def test_unlocked_challenge_uses_exact_native_object_without_custom_deck_or_seed(game):
    game.execute('''
        challenge={id="challenge_test",unlocked=function() return true end,deck={type="Blue Deck"}}
        G.CHALLENGES={challenge}
        G.FUNCS.start_run=function(_,args)
            assert(args.challenge==challenge and args.stake==1 and args.deck_choice==nil and args.seed==nil)
            native_calls.challenge=true; G.STATE=2; G.blind_select={}; G.blind_prompt_box={}
        end
    ''')
    execute(game, '{action="start_run",challenge_id="challenge_test"}')
    game.execute('finish_events()')
    assert game.eval('native_calls.challenge')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"


def test_boss_reroll_requires_native_button_and_waits_for_new_box(game):
    game.execute('''
        G.STATE=2; G.blind_select={}; button={config={button="reroll_boss",func="reroll_boss_button"}}
        G.blind_prompt_box={children={button}}; G.blind_select_opts={boss={}}
        G.FUNCS.reroll_boss_button=function(e) if G.GAME.used_vouchers.v_directors_cut then e.config.button="reroll_boss" else e.config.button=nil end end
        G.FUNCS.reroll_boss=function(e) assert(e==button); G.GAME.dollars=G.GAME.dollars-10; G.GAME.round_resets.boss_rerolled=true end
    ''')
    _,error=execute(game, '{action="reroll_boss"}')
    assert error.code == "boss_reroll_not_available"
    game.execute('G.GAME.used_vouchers.v_directors_cut=true; button.config.button="reroll_boss"')
    execute(game, '{action="reroll_boss"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "accepted"
    game.execute('G.blind_select_opts.boss={}; finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "completed"
    assert result.changes.dollars.before == 10 and result.changes.dollars.after == 0
    assert not result.persistence.confirmed


def test_endless_only_dismisses_native_victory_screen(game):
    game.execute('''
        G.STATE=4; G.GAME.won=true; G.round_eval={}; G.SETTINGS.paused=true
        G.OVERLAY_MENU={children={{config={button="exit_overlay_menu"}}}}
        G.FUNCS.exit_overlay_menu=function() G.OVERLAY_MENU=nil; G.SETTINGS.paused=false end
    ''')
    _,error=execute(game, '{action="continue_endless"}')
    assert error.code == "victory_endless_button_unavailable"
    game.execute('table.insert(G.OVERLAY_MENU.children,{config={button="notify_then_setup_run",id="from_game_won"}})')
    execute(game, '{action="continue_endless"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"


@pytest.mark.parametrize("action,callback", [("open_run_info", "run_info"), ("open_deck_info", "deck_info"), ("open_hand_levels", "current_hands")])
def test_native_information_overlays_can_be_read_and_closed(game, action, callback):
    game.globals().info_callback=callback
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        G.FUNCS[info_callback]=function() G.SETTINGS.paused=true; G.OVERLAY_MENU={children={{config={text="Native information"}},{config={button="exit_overlay_menu"}}}} end
        G.FUNCS.exit_overlay_menu=function() G.SETTINGS.paused=false; G.OVERLAY_MENU=nil end
    ''')
    execute(game, '{action="' + action + '"}')
    game.execute('finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "completed" and result.state.overlay.text == "Native information"
    game.execute('request={action="close_overlay",request_id="close-info",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}; BalatroMCP.actions.execute(BalatroMCP,request); finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"close-info")').status == "completed"
    assert game.eval('G.OVERLAY_MENU') is None


def test_native_no_escape_overlay_cannot_be_closed(game):
    game.execute('G.OVERLAY_MENU={config={no_esc=true},children={{config={button="exit_overlay_menu"}}}}; G.SETTINGS.paused=true; G.FUNCS.exit_overlay_menu=function() error("forced modal must not close") end')
    _,error=execute(game, '{action="close_overlay"}')
    assert error.code == "overlay_not_escapable"


def test_native_forced_selection_is_reported_and_cannot_be_cleared_or_duplicated(game):
    game.execute('''
        G.STATE=3; forced=make_card("Default"); forced.ability.forced_selection=true; forced.highlighted=true
        G.hand.cards={forced,make_card("Default")}; G.hand.highlighted={forced}
        function G.hand:unhighlight_all()
            for _,card in ipairs(self.cards) do if not card.ability.forced_selection then card.highlighted=false end end
            self.highlighted={forced}
        end
    ''')
    state=game.eval('BalatroMCP.state.build_state(BalatroMCP)')
    assert state.hand.cards[1].selection_locked
    assert state.hand.cards[1].blocked_operations[1].reason == "forced_selection"
    _,error=execute(game, '{action="select_cards",card_indices={2}}')
    assert error.code == "forced_selection" and game.eval('#G.hand.highlighted') == 1
    execute(game, '{action="select_cards",card_indices={1,2}}')
    game.execute('finish_events()')
    assert game.eval('#G.hand.highlighted') == 2
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"


def test_nested_information_page_without_back_button_closes_via_native_escape(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        G.FUNCS.current_hands=function()
            G.SETTINGS.paused=true
            G.OVERLAY_MENU={children={{config={object={UIRoot={children={{config={text="Native nested hand levels"}}}}}}}}}
        end
        G.FUNCS.exit_overlay_menu=function() G.OVERLAY_MENU=nil; G.SETTINGS.paused=false end
    ''')
    execute(game, '{action="open_hand_levels"}')
    game.execute('finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.state.overlay.text == "Native nested hand levels"
    game.execute('request={action="close_overlay",request_id="close-nested",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}; BalatroMCP.actions.execute(BalatroMCP,request); finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"close-nested")').status == "completed"


def test_current_native_escape_overlay_can_be_closed_regardless_of_origin(game):
    game.execute('''
        G.OVERLAY_MENU={config={},children={{config={button="exit_overlay_menu"}}}}
        BalatroMCP.overlay_kind="open_run_info"; BalatroMCP.overlay_ref={}
        G.FUNCS.exit_overlay_menu=function() G.OVERLAY_MENU=nil end
    ''')
    result=execute(game, '{action="close_overlay"}')
    assert result.status == "accepted" and game.eval('G.OVERLAY_MENU') is None
