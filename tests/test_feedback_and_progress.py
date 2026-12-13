import json

import httpx
import pytest

from balatro_mcp.server import create_server
from .test_compact_and_receipts import call
from .test_native_operations import execute
from .test_protocol import make_client


def state(game):
    return json.loads(game.eval('BalatroMCP.JSON.encode(BalatroMCP.state.build_state(BalatroMCP))'))


def scoring_fixture(game):
    game.execute('''
        G.STATE=3; G.STATES.HAND_PLAYED=7
        G.hand.cards={make_card("Default")}
        G.GAME.current_round.hands_played=0; G.GAME.chips=0
        G.FUNCS.play_cards_from_highlighted=function()
            native_calls.play=(native_calls.play or 0)+1
            G.GAME.current_round.hands_played=1;G.STATE=7
        end
        update_hand_text=function(config,values) native_calls.display=(native_calls.display or 0)+1;return "native-display-result" end
        attention_text=function(config) native_calls.message=(native_calls.message or 0)+1;return "native-message-result" end
        Card={shatter=function(card) native_calls.shatter=(native_calls.shatter or 0)+1; G.play.cards={};return "native-shatter-result" end}
        SMODS={calculate_round_score=function() error("observer must never rescore") end}
        BalatroMCP.telemetry.install(BalatroMCP)
    ''')


def test_play_waits_for_native_scoring_scene_and_returns_observed_hand_score(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('finish_events()')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "accepted" and result.phase == "executing"
    game.execute('''
        assert(update_hand_text({immediate=true},{handname="Straight",chip_total=3456})=="native-display-result")
        G.GAME.chips=4000;G.STATE=3;finish_events()
    ''')
    result=game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test")')
    assert result.status == "completed" and result.phase == "completed"
    assert result.score_report.hand_score == 3456 and result.score_report.total_score == 4000
    assert result.score_report.hand_name == "Straight"
    assert result.score_report.coverage.exhaustive is False
    assert game.eval('native_calls.play') == 1 and game.eval('native_calls.display') == 1


def test_native_shatter_keeps_visible_card_before_native_removal(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('''
        glass=make_card("Enhanced");glass.base={value="10",suit="Hearts"}
        glass.generate_UIBox_ability_table=function() return {name="Glass 10",main={}} end
        G.play={cards={glass}}
        assert(Card.shatter(glass)=="native-shatter-result")
        update_hand_text({},{chip_total=100});G.GAME.chips=100;G.STATE=3;finish_events()
    ''')
    report=state(game)["last_score_report"]
    event=next(e for e in report["events"] if e["kind"]=="shatter")
    assert event["card"]["name"] == "Glass 10" and event["card"]["rank"] == "10"
    assert game.eval('native_calls.shatter') == 1


def test_hidden_sources_and_native_messages_never_expose_hidden_identity(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('''
        hidden=make_card("Joker");hidden.facing="back";hidden.config.center.key="SECRET_JOKER"
        function hidden:generate_UIBox_ability_table() error("cannot inspect hidden source") end
        G.jokers.cards={hidden}
        assert(attention_text({text="Actual visible multiplier",major=hidden})=="native-message-result")
        update_hand_text({modded=true},{chips=5,mult=2,chip_total=0})
        G.STATE=3;finish_events()
    ''')
    report=state(game)["last_score_report"]
    assert report["hand_score"] == 0
    assert report["events"][0]["card"] == {"area":"jokers","index":1,"hidden":True}
    assert "SECRET" not in json.dumps(report)


def test_effect_log_is_bounded_and_omissions_are_explicit(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('for i=1,80 do attention_text({text="Native effect "..i}) end;G.STATE=3;finish_events()')
    report=state(game)["last_score_report"]
    assert len(report["events"]) == 64 and report["omitted_events"] == 16
    assert report["status"] == "score_display_not_observed"


def test_observation_hooks_do_nothing_outside_scoring_even_without_game(game):
    scoring_fixture(game)
    game.execute('G.GAME=nil')
    assert game.eval('attention_text({text="Native menu message",major={}})') == "native-message-result"
    assert game.eval('BalatroMCP.last_score_report') is None


def test_reroll_does_not_complete_with_back_facing_shop_items(game):
    game.execute('''
        G.STATE=5;G.shop={};G.shop_jokers={cards={make_card("Joker")}}
        G.FUNCS.can_reroll=function(e) e.config.button="reroll_shop" end
        G.FUNCS.reroll_shop=function() local card=make_card("Joker");card.facing="back";G.shop_jokers.cards={card} end
    ''')
    execute(game, '{action="reroll_shop"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "accepted"
    game.execute('G.shop_jokers.cards[1].facing="front";finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "completed"


def test_completion_waits_for_native_stop_use_after_leaving_shop(game):
    game.execute('''
        G.STATE=5;G.shop={children={{config={button="toggle_shop"}}}}
        G.FUNCS.toggle_shop=function()
            G.STATE=2;G.blind_select={};G.blind_prompt_box={};G.GAME.STOP_USE=1
        end
    ''')
    execute(game, '{action="end_shop"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "accepted"
    game.execute('G.GAME.STOP_USE=0;finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "completed"


def test_native_global_controller_lock_is_an_input_lock(game):
    game.execute('G.CONTROLLER.locked=true')
    assert game.eval('BalatroMCP.policy.engine_busy()') is True


def test_returned_menu_does_not_wait_for_irrelevant_old_use_counter(game):
    game.execute('''
        G.STATE=6;G.OVERLAY_MENU={children={{config={button="go_to_menu"}}}}
        G.FUNCS.go_to_menu=function() G.STATE=1;G.OVERLAY_MENU=nil;G.GAME.STOP_USE=2 end
    ''')
    execute(game, '{action="return_to_menu"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "completed"


def test_close_information_page_waits_for_unpaused_native_use_transition(game):
    game.execute('''
        G.STATE=2;G.blind_select={};G.blind_prompt_box={};G.GAME.STOP_USE=1
        G.OVERLAY_MENU={config={}}
        G.FUNCS.exit_overlay_menu=function() G.OVERLAY_MENU=nil end
    ''')
    execute(game, '{action="close_overlay"}')
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "accepted"
    game.execute('G.GAME.STOP_USE=0;finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"operation-test").status') == "completed"


def test_visible_joker_trigger_source_has_no_decorative_rank_or_suit(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('''
        joker=make_card("Joker");joker.base={value="PRIVATE_BASE",suit="PRIVATE_BASE"}
        function joker:generate_UIBox_ability_table() return {name="Visible Joker",main={}} end
        G.jokers.cards={joker};attention_text({text="+15 Mult",major=joker})
        G.STATE=3;finish_events()
    ''')
    report=state(game)["last_score_report"]
    card=report["events"][0]["card"]
    assert card["area"]=="jokers" and card["name"]=="Visible Joker"
    assert "rank" not in card and "suit" not in card


def test_native_resource_popup_is_labeled_as_hud_not_score_effect(game):
    scoring_fixture(game)
    execute(game, '{action="play_hand",card_indices={1}}')
    game.execute('attention_text({text="-1",major={config={id="hand_UI_count"}}});G.STATE=3;finish_events()')
    report=state(game)["last_score_report"]
    assert report["events"][0]["card"]=={"area":"hud","field":"hands"}


def test_private_context_does_not_treat_nil_platform_identity_as_an_account(game):
    game.execute('G.STEAM={user={getSteamID=function() return nil end}}')
    context=game.eval('BalatroMCP.telemetry.context(BalatroMCP)')
    assert context.account is None


def test_cold_boot_native_splash_with_visible_menu_is_actionable_menu(game):
    game.execute('''
        G.STAGES.MAIN_MENU=2;G.STAGE=2;G.STATES.SPLASH=13;G.STATE=13
        G.MAIN_MENU_UI={children={{config={button="setup_run"}}}}
        G.SAVED_GAME={GAME={},STATE=3}
    ''')
    data=state(game)
    assert data["screen"]=="MENU" and data["can_resume"]
    assert "run" not in data and game.eval('G.STATE')==13
    assert game.eval('BalatroMCP.util.screen()')=="MENU"


def test_loading_without_native_menu_buttons_stays_splash(game):
    game.execute('G.STAGES.MAIN_MENU=2;G.STAGE=2;G.STATES.SPLASH=13;G.STATE=13;G.MAIN_MENU_UI=nil')
    data=state(game)
    assert data["screen"]=="SPLASH" and not data["can_resume"] and "run" not in data


def test_stale_menu_object_does_not_override_active_run_scene(game):
    game.execute('G.STAGES.MAIN_MENU=2;G.STAGE=G.STAGES.RUN;G.STATE=3;G.MAIN_MENU_UI={}')
    assert state(game)["screen"]=="SELECTING_HAND"


def test_statistics_page_reads_only_native_visible_profile_fields(game):
    game.execute('''
        G.SETTINGS.profile=1;G.PROFILES={
            {progress={discovered={tally=3,of=10},deck_stakes={tally=2,of=120}},high_scores={hand={label="Best hand",amt=900},PRIVATE_FIELD={amt=999}}},
            {secret="OTHER_ACCOUNT_SECRET"}}
        G.FUNCS.high_scores=function() G.SETTINGS.paused=true;G.OVERLAY_MENU={config={},children={{config={text="Native statistics"}}}} end
    ''')
    execute(game, '{action="open_statistics"}')
    game.execute('finish_events()')
    data=state(game)["progress"]
    assert data["completion"]["discovered"] == {"tally":3,"of":10}
    assert data["high_scores"]["hand"]["value"] == 900
    assert "SECRET" not in json.dumps(data) and "PRIVATE_FIELD" not in json.dumps(data)


def test_usage_switches_real_tab_and_reads_rendered_chart_only(game):
    game.execute('''
        G.SETTINGS.profile=1;G.PROFILES={{consumeable_usage={c_visible={count=7},c_hidden={count=999}}}}
        G.FUNCS.usage=function()
            G.OVERLAY_MENU={config={},children={{config={button="change_tab",ref_table={tab_definition_function_args={"consumeable_usage","Tarot"}}}}}}
        end
        G.FUNCS.change_tab=function(e)
            assert(e.config.ref_table.tab_definition_function_args[2]=="Tarot")
            native_calls.tab=(native_calls.tab or 0)+1
            local card=make_card("Tarot");card.config.center={key="c_visible",discovered=true}
            function card:generate_UIBox_ability_table() return {name="Native visible tarot",main={}} end
            G.OVERLAY_MENU.children[2]={config={object={cards={card}}}}
        end
    ''')
    execute(game, '{action="open_usage",category="tarots"}')
    game.execute('finish_events()')
    data=state(game)["progress"]
    assert data["category"]=="tarots" and data["cards"][0]["count"]==7
    assert len(data["cards"])==1 and game.eval('native_calls.tab')==1


def test_challenge_progress_obeys_native_locked_rows(game):
    game.execute('''
        G.SETTINGS.profile=1;G.PROFILES={{challenge_progress={completed={visible=true,SECRET_CHALLENGE=true}}}}
        G.CHALLENGES={{id="visible"},{id="SECRET_CHALLENGE"}}
        localize=function(key) return key end
        G.FUNCS.challenge_list=function()
            G.OVERLAY_MENU={config={},children={{config={button="change_challenge_description",id=1}},{config={button="nil",id=2,text="Locked"}}}}
        end
    ''')
    execute(game, '{action="open_challenge_progress"}')
    game.execute('finish_events()')
    data=state(game)["progress"]
    assert data["challenges"]==[{"index":1,"id":"visible","name":"visible","completed":True}]
    assert "SECRET" not in json.dumps(data)


def test_new_progress_pages_respect_native_no_escape_modal(game):
    game.execute('G.OVERLAY_MENU={config={no_esc=true}};G.FUNCS.high_scores=function() error("must not replace forced modal") end')
    _,error=execute(game, '{action="open_statistics"}')
    assert error.code == "native_menu_unavailable"


async def test_receipt_long_poll_only_reads_original_id():
    requests=[]
    def handler(request):
        requests.append(request)
        return httpx.Response(200,json={"ok":True,"data":{"request_id":"long-poll-original","status":"accepted" if len(requests)==1 else "completed","phase":"executing" if len(requests)==1 else "completed"}})
    result=await call(create_server(make_client(handler)),"get_action_result",{"request_id":"long-poll-original","wait_seconds":1})
    assert result["structuredContent"]["status"]=="completed"
    assert len(requests)==3 and all(r.method=="GET" and r.url.path=="/action-result/long-poll-original" for r in requests)
    assert [r.headers["X-Balatro-View"] for r in requests]==["receipt","receipt","compact"]
