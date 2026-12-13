from .test_native_operations import execute


def test_owned_joker_can_be_sold_inside_pack_then_pack_choice_fits(game):
    game.execute('''
        G.STATES.SMODS_BOOSTER_OPENED=99; G.STATE=99
        G.pack_cards={cards={make_card("Joker")}}; G.jokers.cards={make_card("Joker")}
        G.FUNCS.can_sell_card=function(e) if not e.config.ref_table.ability.eternal then e.config.button="sell_card" end end
        G.FUNCS.sell_card=function() G.jokers.cards={}; G.GAME.dollars=G.GAME.dollars+1 end
    ''')
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"use",{area="pack",index=1})')[0] is False
    execute(game,'{action="sell",area="jokers",index=1}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"use",{area="pack",index=1})')[0]


def test_blind_sale_preserves_opaque_card_and_opaque_receipt_target(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        card=make_card("Joker"); card.facing="back"; G.jokers.cards={card}
        G.FUNCS.can_sell_card=function(e) e.config.button="sell_card" end
        G.FUNCS.sell_card=function() native_calls.blind_sale=true; G.jokers.cards={} end
    ''')
    result=execute(game,'{action="sell",area="jokers",index=1}')
    assert result.status == "accepted" and result.target.key is None
    game.execute('finish_events()')
    assert game.eval('native_calls.blind_sale')


def test_full_inventory_buy_and_use_never_needs_a_free_slot_and_waits_for_use(game):
    game.execute('''
        G.STATE=5; G.shop={}; card=make_card("Planet"); card.ability.consumeable={hand_type="Pair"}
        G.shop_jokers={cards={card}}; G.consumeables.cards={make_card("Tarot")}
        G.FUNCS.can_buy_and_use=function(e)
            assert(e.UIBox.states); if G.GAME.dollars>=card.cost then e.config.button="buy_from_shop" end
        end
        G.FUNCS.buy_from_shop=function(e)
            assert(e.config.id=="buy_and_use" and e.config.ref_table==card)
            G.shop_jokers.cards={}; G.GAME.dollars=G.GAME.dollars-card.cost; G.GAME.STOP_USE=2
            native_calls.used=true
        end
    ''')
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"buy",{area="shop_jokers",index=1})')[0] is False
    execute(game,'{action="buy_use",area="shop_jokers",index=1}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "accepted"
    game.execute('G.GAME.STOP_USE=0; finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "completed" and game.eval('#G.consumeables.cards') == 1
    assert result.changes.dollars.after == 8


def test_return_to_menu_uses_native_pause_menu_during_active_run_and_replays_once(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        G.FUNCS.options=function()
            native_calls.options=(native_calls.options or 0)+1; G.SETTINGS.paused=true
            G.OVERLAY_MENU={children={{config={button="go_to_menu"}}}}
        end
        G.FUNCS.go_to_menu=function(e)
            assert(e.config.button=="go_to_menu"); native_calls.menu=(native_calls.menu or 0)+1
            G.STATE=1; G.OVERLAY_MENU=nil; G.SETTINGS.paused=false
        end
    ''')
    execute(game,'{action="return_to_menu"}')
    game.execute('finish_events(); BalatroMCP.actions.execute(BalatroMCP,request)')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status == "completed"
    assert game.eval('native_calls.options') == 1 and game.eval('native_calls.menu') == 1


def test_native_forced_modal_blocks_menu_without_dismissing_it(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}; G.OVERLAY_MENU={config={no_esc=true}}
        G.FUNCS.options=function() error("must not dismiss forced modal") end
        G.FUNCS.go_to_menu=function() error("must not leave forced modal") end
    ''')
    _,error=execute(game,'{action="return_to_menu"}')
    assert error.code == "native_menu_unavailable"


def test_false_button_sentinel_does_not_enable_shop_exit_or_close_on_menu(game):
    game.execute('G.STATE=1; G.FUNCS.exit_overlay_menu=function() error("no overlay") end')
    assert not game.eval('BalatroMCP.policy.check(BalatroMCP,"end_shop",{})')[0]
    assert not game.eval('BalatroMCP.policy.check(BalatroMCP,"close_overlay",{})')[0]


def test_purchase_waits_for_native_deferred_payment_after_inventory_move(game):
    game.execute('''
        G.STATE=5; G.shop={}; card=make_card("Planet",3); card.ability.consumeable={}
        G.shop_jokers={cards={card}}
        native_money=function(amount,instant)
            native_calls.money=(native_calls.money or 0)+1
            G.E_MANAGER:add_event(Event({trigger="immediate",func=function() G.GAME.dollars=G.GAME.dollars+amount; return true end}))
        end
        G.FUNCS.buy_from_shop=function()
            G.shop_jokers.cards={}; G.consumeables.cards={card}
            BalatroMCP.actions.track_money(BalatroMCP,native_money,-3,false)
        end
    ''')
    execute(game,'{action="buy",area="shop_jokers",index=1}')
    game.execute('BalatroMCP.frame=3; BalatroMCP.pending.fence_passed=true; BalatroMCP.actions.update(BalatroMCP)')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")').status=="accepted"
    assert game.eval('G.GAME.dollars')==10
    game.execute('finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status=="completed" and result.changes.dollars.after==7
    assert game.eval('native_calls.money')==1
