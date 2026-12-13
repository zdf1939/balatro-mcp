import json


def state(game):
    return json.loads(game.eval('BalatroMCP.JSON.encode(BalatroMCP.state.build_state(BalatroMCP))'))


def test_stone_internal_base_is_absent_from_slots_catalog_and_counts(game):
    game.execute('''
        G.STATE=3; stone=make_card("Enhanced"); stone.ability.effect="Stone Card"
        stone.config.center.key="m_stone"; stone.config.center.name="Stone Card"
        stone.base={value="Ace",suit="Spades",id=14,nominal=11}
        stone.ability.played_this_ante=true; stone.ability.hands_played_at_create=7
        G.hand.cards={stone}; G.playing_cards={stone}
    ''')
    first=state(game)
    card=first["hand"]["cards"][0]
    assert card["rankless"] and card["suitless"]
    assert not {"rank", "suit", "id", "sort_id", "nominal", "ability"}.intersection(card)
    assert first["deck"]["total"]["ranks"] == {} and first["deck"]["total"]["suits"] == {}
    assert "rank" not in first["deck"]["catalog"][0] and "suit" not in first["deck"]["catalog"][0]
    game.execute('stone.base={value="Queen",suit="Hearts",id=12,nominal=10}; stone.ability.played_this_ante=false')
    assert state(game)["state_token"] == first["state_token"]


def test_visible_card_exposes_native_text_without_engine_state_or_future_resale_price(game):
    game.execute('''
        G.STATE=5; G.shop={}; card=make_card("Joker"); card.sort_id=9821
        card.ability.hands_played_at_create=7; card.ability.debuff_sources={hidden_engine_source=true}
        function card:generate_UIBox_ability_table() return {main={{{config={text="Native effect +30 Chips"}}}}} end
        G.shop_jokers={cards={card}}
    ''')
    card=state(game)["shop"]["jokers"][0]
    assert card["description"] == "Native effect +30 Chips" and card["cost"] == 2
    assert not {"ability", "sort_id", "id", "sell_cost"}.intersection(card)


def test_native_selected_boss_warning_is_returned_without_forbidding_play(game):
    game.execute('''
        G.STATE=3; card=make_card("Default"); card.highlighted=true
        G.hand.cards={card}; G.hand.highlighted={card}
        G.boss_warning_text={UIRoot={children={{config={text="Hand will not score"}}}}}
        G.GAME.current_round.current_hand={handname="Pair",chips=10,mult=2,engine_future_total=9999}
    ''')
    s=state(game)
    assert s["hand"]["preview"]["warning"] == "Hand will not score"
    assert "engine_future_total" not in s["hand"]["preview"]["values"]
    assert game.eval('BalatroMCP.policy.check(BalatroMCP,"play_hand",{})')[0]


def test_native_warning_can_be_observed_when_selected_cards_are_face_down(game):
    game.execute('''
        G.STATE=3; card=make_card("Default"); card.facing="back"; card.highlighted=true
        G.hand.cards={card}; G.hand.highlighted={card}
        G.boss_warning_text={children={{config={text="Native visible warning"}}}}
    ''')
    preview=state(game)["hand"]["preview"]
    assert preview["hidden"] and "values" not in preview and preview["warning"] == "Native visible warning"


def test_winning_once_does_not_expose_live_endless_counters(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}; G.GAME.won=true
        G.GAME.round_scores={cards_played={amt=111}}
    ''')
    assert "round_score" not in state(game)["run"]
    game.execute('G.OVERLAY_MENU={children={{config={button="notify_then_setup_run",id="from_game_won"}}}}')
    assert state(game)["run"]["round_score"]["cards_played"]["amt"]==111
