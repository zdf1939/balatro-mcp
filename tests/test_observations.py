import json

import pytest

from balatro_mcp.server import project_state


def snapshot(game):
    return json.loads(game.eval('BalatroMCP.JSON.encode(BalatroMCP.state.build_state(BalatroMCP))'))


def test_secondary_tooltips_editions_and_actual_blocking_stickers(game):
    game.execute('''
        card=make_card("Joker"); card.debuff=true; card.pinned=true
        card.edition={polychrome=true,type="polychrome",x_mult=1.5}
        card.ability.eternal=true; card.ability.perishable=true; card.ability.perish_tally=3; card.ability.rental=true
        function card:generate_UIBox_ability_table()
            return {name={{{config={text="Test Joker"}}}},main={{{config={text="Main effect"}}}},
                info={{name="Polychrome",{{config={text="X1.5 Mult"}}}},{name="Rental",{{config={text="$3 each round"}}}}},
                badges={"polychrome","eternal","perishable","rental","pinned_left"}}
        end
        G.jokers.cards={card}
    ''')
    card = snapshot(game)["jokers"]["cards"][0]
    assert card["localized_name"] == "Test Joker"
    assert card["edition_effects"]["x_mult"] == 1.5
    assert card["tooltip_info"][0] == {"name": "Polychrome", "description": "X1.5 Mult"}
    assert "rental" in card["badges"]
    assert card["stickers"]["perish_tally"] == 3
    assert card["effect_status"] == "disabled"
    assert card["blocked_operations"] == [{"operation": "sell", "reason": "eternal"}, {"operation": "reorder", "reason": "pinned"}]
    assert "copy_target" not in card


def test_normal_back_facing_discard_does_not_hide_public_composition(game):
    game.execute('''
        G.discard.cards={{facing="back",ability={},base={value="Ace",suit="Hearts"}}}
        G.deck.cards={{ability={},base={value="King",suit="Spades"}}}
        G.playing_cards={G.discard.cards[1],G.deck.cards[1]}
    ''')
    deck = snapshot(game)["deck"]
    assert deck["remaining"]["ranks"] == {"King": 1}
    assert deck["discard"] == {"count": 1}
    assert deck["unplayed"]["ranks"] == {"King": 1}


def test_native_unknown_pool_supports_deduction_without_position_identity(game):
    game.execute('''
        G.STATE=3
        hidden=make_card("Default"); hidden.facing="back"; hidden.ability.wheel_flipped=true
        hidden.base={value="Ace",suit="Spades"}
        draw=make_card("Default"); draw.base={value="King",suit="Hearts"}
        G.hand.cards={hidden}; G.deck.cards={draw}; G.playing_cards={hidden,draw}
    ''')
    first = snapshot(game)
    assert first["hand"]["cards"][0] == {"index": 1, "facing": "back", "hidden": True, "highlighted": False}
    assert first["deck"]["unplayed"]["ranks"] == {"Ace": 1, "King": 1}
    assert first["deck"]["remaining"]["hidden"]
    assert first["deck"]["unknown_outside_deck"] == 1
    assert all("sort_id" not in card and "index" not in card for card in first["deck"]["catalog"])
    game.execute('hidden.base,draw.base=draw.base,hidden.base; G.playing_cards={draw,hidden}')
    second = snapshot(game)
    assert first["state_token"] == second["state_token"]
    assert first["deck"] == second["deck"]


def test_hidden_discard_marked_native_unknown_is_kept_in_combined_pool(game):
    game.execute('''
        hidden=make_card("Default"); hidden.facing="back"; hidden.ability.wheel_flipped=true
        hidden.base={value="Ace",suit="Hearts"}
        G.discard.cards={hidden}; G.playing_cards={hidden}
    ''')
    deck = snapshot(game)["deck"]
    assert deck["discard"] == {"count": 1}
    assert deck["unplayed"]["ranks"] == {"Ace": 1}


def test_payout_uses_native_total_and_rows_without_reinvoking_bonus(game):
    game.execute('''
        G.STATE=4; G.GAME.current_round.dollars=6
        G.round_eval={children={{config={button="cash_out"}}}}
        BalatroMCP.payout_rows={{name="blind1",dollars=3},{name="hands",dollars=3},{name="bottom",dollars=6}}
        G.GAME.interest_cap=25; G.GAME.interest_amount=1
    ''')
    economy = snapshot(game)["economy"]
    assert economy["payout"]["ready"]
    assert economy["payout"]["total"] == 6
    assert len(economy["payout"]["rows"]) == 3
    assert "at_current_balance" not in economy["interest"]
    game.execute('G.round_eval.children={}')
    assert "total" not in snapshot(game)["economy"]["payout"]


@pytest.mark.parametrize("key,config,minimum,maximum", [("c_aura", {}, 1, 1), ("c_death", {"max_highlighted": 2, "min_highlighted": 2}, 2, 2), ("c_strength", {"max_highlighted": 2, "mod_num": 2}, 1, 2)])
def test_target_requirements_do_not_claim_unselected_card_is_unusable(game, key, config, minimum, maximum):
    game.globals().center_key = key
    game.globals().target_config = game.table_from(config)
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default"),make_card("Default")}
        card=make_card("Tarot"); card.config.center.key=center_key; card.ability.consumeable=target_config
        G.consumeables.cards={card}
        G.FUNCS.can_use_consumeable=function(e) if #G.hand.highlighted>=1 then e.config.button="use_card" end end
    ''')
    state = snapshot(game)
    target = state["consumeables"]["cards"][0]["target_selection"]
    assert target["required"] and target["min"] == minimum and target["max"] == maximum
    action = next(a for a in state["actions"] if a["name"] == "use")
    assert not action["enabled"]
    assert action["selection_status"] == "choose_valid_targets_then_recheck_native_gate"


def test_boss_information_stays_native_and_does_not_predict_card_outcomes(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        G.GAME.blind={name="The Ox",loc_debuff_text="Playing a Pair sets money to $0",only_hand="Pair",
            config={blind={key="bl_ox",debuff={h_size_ge=5}}}}
    ''')
    state = snapshot(game)
    assert state["blind"]["description"] == "Playing a Pair sets money to $0"
    assert state["blind"]["required_hand"] == "Pair"
    assert state["hand"]["cards"][0]["blocked_operations"] == []
    assert "predictions" not in state["blind"] and "warning" not in state["hand"]["cards"][0]


def test_compact_retains_facts_fallbacks_and_token_without_mutating_source():
    value = {"state_token": "i:1", "screen": "SHOP", "actions": [{"enabled": False}, {"enabled": True}],
        "cards": [{"description_status": "native_resolved", "description": "X1.5 Mult", "description_template": {"text": ["raw"]}, "tooltip_info": ["Seal"]},
                  {"description_status": "template_only", "description_template": {"text": ["fallback"]}}]}
    compact = project_state(value)
    assert compact["state_token"] == value["state_token"]
    assert len(compact["actions"]) == 1
    assert "description_template" not in compact["cards"][0]
    assert compact["cards"][0]["tooltip_info"] == ["Seal"]
    assert compact["cards"][1]["description_template"]["text"] == ["fallback"]
    assert "description_template" in value["cards"][0]
    assert project_state(value, "full") is value


def test_unseeded_live_seed_and_native_invisible_hands_stay_unexposed(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        G.GAME.pseudorandom={seed="NOT-PUBLIC-YET"}; G.GAME.seeded=false
        G.GAME.hands["Flush Five"]={level=2,chips=160,mult=16,visible=false}
    ''')
    s=snapshot(game)
    assert "seed" not in s["run"] and "Flush Five" not in s["hand_levels"]
    game.execute('G.GAME.seeded=true')
    assert snapshot(game)["run"]["seed"] == "NOT-PUBLIC-YET"
    game.execute('G.GAME.seeded=false; G.STATE=6')
    assert snapshot(game)["run"]["seed"] == "NOT-PUBLIC-YET"


def test_pack_target_selection_does_not_expose_stale_combat_preview(game):
    game.execute('''
        G.STATES.TAROT_PACK=99; G.STATE=99
        card=make_card("Default"); card.highlighted=true
        G.hand.cards={card}; G.hand.highlighted={card}
        G.pack_cards={cards={make_card("Tarot")}}
        G.GAME.current_round.current_hand={handname="Old combat hand",chips=999,mult=999}
    ''')
    preview=snapshot(game)["hand"]["preview"]
    assert not preview["available"] and "values" not in preview
