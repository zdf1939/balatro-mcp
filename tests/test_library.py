import json

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from balatro_mcp.server import create_server, project_state
from .conftest import MOD
from .test_compact_and_receipts import call
from .test_native_operations import execute
from .test_protocol import make_client


def value(game, expression):
    return json.loads(game.eval('BalatroMCP.JSON.encode(' + expression + ')'))


def collection_fixture(game):
    game.execute('''
        function populate(page)
            local card=make_card("Joker")
            card.config.center={key="secret_"..page,name="INTERNAL_SECRET",discovered=false,unlocked=true}
            function card:generate_UIBox_ability_table()
                return {card_type="Undiscovered",name="Undiscovered",main={{{config={text="Native visible text"}}}}}
            end
            collection_area={config={collection=true},cards={card}}
        end
        G.FUNCS.your_collection_jokers=function()
            native_calls.collection=(native_calls.collection or 0)+1
            populate(1)
            cycle={opt_callback="SMODS_card_collection_page",options={"Page 1/2","Page 2/2"},current_option=1}
            left={config={button="option_cycle",ref_table=cycle,ref_value="l"}}
            right={config={button="option_cycle",ref_table=cycle,ref_value="r"}}
            G.OVERLAY_MENU={config={},children={{config={object=collection_area}},left,right}}
            G.SETTINGS.paused=true
        end
        G.FUNCS.option_cycle=function(e)
            native_calls.page=(native_calls.page or 0)+1
            cycle.current_option=cycle.current_option+(e.config.ref_value=="l" and -1 or 1)
            populate(cycle.current_option)
            G.OVERLAY_MENU.children[1].config.object=collection_area
        end
        G.FUNCS.exit_overlay_menu=function() G.OVERLAY_MENU=nil; G.SETTINGS.paused=false end
    ''')


def test_collection_native_open_page_close_and_replay(game):
    collection_fixture(game)
    execute(game, '{action="open_collection",category="jokers"}')
    game.execute('finish_events()')
    state = value(game, 'BalatroMCP.state.build_state(BalatroMCP)')
    page = state["collection"]
    assert page["page"] == 1 and page["pages"] == 2
    assert page["entries"][0]["name"] == "Undiscovered"
    assert "secret_1" not in json.dumps(state) and "INTERNAL_SECRET" not in json.dumps(state)
    actions = project_state(state)["actions"]
    assert {"tool": "manage_run", "arguments": {"operation": "collection_page", "page": 2}, "status": "ready"} in actions
    game.execute('''
        page_request={action="collection_page",page=2,request_id="library-page",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
        BalatroMCP.actions.execute(BalatroMCP,page_request); finish_events()
        BalatroMCP.actions.execute(BalatroMCP,page_request)
    ''')
    assert game.eval('native_calls.page') == 1
    assert game.eval('left.config.ref_value') == "l" and game.eval('right.config.ref_value') == "r"
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"library-page").status') == "completed"
    assert value(game, 'BalatroMCP.state.build_state(BalatroMCP)')["collection"]["page"] == 2
    game.execute('request={action="close_overlay",request_id="close-library",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}; BalatroMCP.actions.execute(BalatroMCP,request); finish_events()')
    assert value(game, 'BalatroMCP.state.build_state(BalatroMCP)').get("collection") is None


@pytest.mark.parametrize("page", [0, 3, 1.5, "2"])
def test_invalid_page_rejected_before_native_navigation(game, page):
    collection_fixture(game)
    execute(game, '{action="open_collection",category="jokers"}')
    game.execute('finish_events()')
    game.globals().requested_page = page
    allowed, reason = game.eval('function() return BalatroMCP.policy.check(BalatroMCP,"collection_page",{page=requested_page}) end')()[:2]
    assert not allowed and reason == "invalid_collection_page"
    assert game.eval('native_calls.page') is None


def test_collection_respects_forced_modal_and_category_allowlist(game):
    collection_fixture(game)
    game.execute('G.OVERLAY_MENU={config={no_esc=true}}')
    _, error = execute(game, '{action="open_collection",category="jokers"}')
    assert error.code == "native_menu_unavailable"
    assert game.eval('native_calls.collection') is None
    game.execute('G.OVERLAY_MENU=nil')
    _, error = execute(game, '{action="open_collection",category="arbitrary_callback"}')
    assert error.code == "invalid_collection_category"


def test_collection_only_reads_rendered_areas_and_hidden_blinds(game):
    game.execute('''
        local area={config={collection=true},cards={{config={blind={key="SECRET_BLIND",discovered=false}}}}}
        G.OVERLAY_MENU={children={{config={object=area}}}}
        BalatroMCP.overlay_kind="open_collection"; BalatroMCP.overlay_ref=G.OVERLAY_MENU; BalatroMCP.collection_category="blinds"
        G.your_collection={{cards={make_card("Joker")}}}
        function create_UIBox_blind_popup() error("hidden blind must not be resolved") end
        localize=function() return "Undiscovered" end
    ''')
    data = value(game, 'BalatroMCP.library.collection(BalatroMCP)')
    assert data["entries"] == [{"index": 1, "discovered": False, "name": "Undiscovered"}]


def test_native_tags_and_deck_preview_do_not_leak_hidden_objects(game):
    game.execute('''
        tag={key="SECRET_TAG",hide_ability=true,get_uibox_table=function() error("hidden tag must not be resolved") end}
        G.OVERLAY_MENU={children={{config={object={config={tag=tag}}}}}}
        BalatroMCP.overlay_kind="open_collection"; BalatroMCP.overlay_ref=G.OVERLAY_MENU; BalatroMCP.collection_category="tags"
    ''')
    data = value(game, 'BalatroMCP.library.collection(BalatroMCP)')
    assert data["entries"] == [{"index": 1, "hidden": True}]
    game.execute('''
        BalatroMCP.collection_category="decks"
        G.sticker_card={sticker={private_internal=true}}
        G.OVERLAY_MENU.children={{config={text="Native locked deck description"}}, {config={object={config={collection=true},cards={make_card("Default")}}}}}
    ''')
    data = value(game, 'BalatroMCP.library.collection(BalatroMCP)')
    assert data["text"] == "Native locked deck description" and data["entries"] == []
    assert "win_sticker" not in data


def test_achievement_platform_failure_is_unknown_not_unearned(game):
    game.execute('''
        G.ACHIEVEMENTS={a={order=1,steamid="TEST_A",earned=true},b={order=2,steamid="TEST_B",earned=false}}
        G.STEAM={userStats={getAchievement=function(key) if key=="TEST_A" then return false,false else return true,false end end}}
        fetch_achievements=function() error("reader must not fetch or unlock") end
        unlock_achievement=function() error("reader must not unlock") end
        localize=function(key,set) return set..":"..key end
    ''')
    data = value(game, 'BalatroMCP.library.achievements(BalatroMCP)')
    assert data["entries"][0]["status"] == "unknown"
    assert "earned" not in data["entries"][0] and data["entries"][0]["cached_earned"] is True
    assert data["entries"][1]["earned"] is False and data["entries"][1]["source"] == "steam_confirmed"


def test_hidden_achievements_never_fall_back_to_real_name_or_description(game):
    game.execute('''
        G.ACHIEVEMENTS={SECRET_ID={order=1,steamid="TEST_HIDDEN",earned=false}}
        G.STEAM={userStats={getAchievement=function() return true,false end,
            getAchievementDisplayAttribute=function(_,attribute) return attribute=="hidden" and "1" or "SECRET_CONTENT" end}}
        localize=function() return "ERROR" end
    ''')
    data = value(game, 'BalatroMCP.library.achievements(BalatroMCP)')
    item = data["entries"][0]
    assert item["hidden"] and "key" not in item and "name" not in item and "description" not in item
    assert "SECRET" not in json.dumps(data)


def test_mod_hidden_fields_and_uninitialized_achievement_cache(game):
    assert value(game, 'BalatroMCP.library.achievements(BalatroMCP)')["status"] == "not_initialized"
    game.execute('''
        G.ACHIEVEMENTS={hidden={mod={},earned=false,hidden_name=true,hidden_text=true}}
        localize=function(key) if key=="hidden_achievement" then return "Hidden achievement" end return "ERROR" end
    ''')
    item = value(game, 'BalatroMCP.library.achievements(BalatroMCP)')["entries"][0]
    assert item["name"] == "Hidden achievement" and item["description"] == "Hidden achievement" and "key" not in item


def test_cold_cache_uses_native_read_refresh_once_without_unlocking(game):
    game.execute('''
        function fetch_achievements()
            native_calls.fetch=(native_calls.fetch or 0)+1
            G.ACHIEVEMENTS={native={earned=true}}
        end
        function unlock_achievement() error("never award during a read") end
    ''')
    for _ in range(2):
        assert value(game, 'BalatroMCP.library.achievements(BalatroMCP)')["entries"][0]["earned"] is True
    assert game.eval('native_calls.fetch') == 1


def test_notifications_observe_actual_native_boxes_once_and_bound_memory(game):
    before = game.eval('BalatroMCP.state.build_state(BalatroMCP).state_token')
    game.execute('''
        for i=1,25 do
            G.achievement_notification={children={{config={text="Actual native alert "..i}}}}
            BalatroMCP.library.observe_notification(BalatroMCP)
            BalatroMCP.library.observe_notification(BalatroMCP)
        end
    ''')
    data = value(game, 'BalatroMCP.library.achievements(BalatroMCP)')
    assert len(data["notifications"]) == 20 and data["notifications"][-1]["sequence"] == 25
    compact = project_state(value(game, 'BalatroMCP.state.build_state(BalatroMCP)'))
    assert len(compact["notifications"]) == 3
    assert compact["state_token"] == before


def test_achievements_http_route_preserves_auth_and_methods(game):
    game.execute('package.preload.socket=function() return {bind=function() return nil,"fixture" end} end')
    game.globals().HTTP = game.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
    game.execute('server=HTTP.new(BalatroMCP,{port=18081,token=string.rep("x",32)})')
    status, _ = game.eval('server:handle_request({method="GET",path="/achievements",headers={host="127.0.0.1:18081"}})')
    assert status == 401
    status, payload = game.eval('server:handle_request({method="GET",path="/achievements",headers={host="127.0.0.1:18081",authorization="Bearer "..string.rep("x",32)}})')
    assert status == 200 and payload.ok and payload.data.state_token
    assert payload.data.achievements.status == "not_initialized"
    status, _ = game.eval('server:handle_request({method="POST",path="/achievements",headers={host="127.0.0.1:18081",["content-type"]="application/json",authorization="Bearer "..string.rep("x",32)}})')
    assert status == 405


def test_native_dynamic_text_references_are_read_as_displayed(game):
    game.execute('dynamic={title="Native deck title"}; ui={children={{config={object={config={string={{ref_table=dynamic,ref_value="title"}}}}}}}}')
    assert game.eval('BalatroMCP.util.ui_text(ui)') == "Native deck title"


def test_undiscovered_shop_identity_is_masked_in_all_views_and_receipts(game):
    game.execute('''
        G.STATE=5; G.shop={}; card=make_card("Joker"); card.config.center={key="SECRET_HOLOGRAM",name="SECRET_ENGLISH",discovered=false,unlocked=true}
        G.shop_jokers={cards={card}}; G.localization={descriptions={Joker={SECRET_HOLOGRAM={text={"SECRET_TEMPLATE"}}}}}
        function card:generate_UIBox_ability_table()
            return {card_type=self.config.center.discovered and "Joker" or "Undiscovered",name=self.config.center.discovered and "Visible name" or "Undiscovered",
                main={{{config={text="Native tooltip text"}}}}}
        end
        G.FUNCS.buy_from_shop=function() card.config.center.discovered=true; G.shop_jokers.cards={} end
    ''')
    state = value(game, 'BalatroMCP.state.build_state(BalatroMCP)')
    for detail in ("compact", "full"):
        encoded = json.dumps(project_state(state, detail))
        assert "SECRET" not in encoded
    result = execute(game, '{action="buy",area="shop_jokers",index=1}')
    assert "SECRET" not in game.eval('BalatroMCP.JSON.encode(BalatroMCP.actions.result(BalatroMCP,"operation-test").target)')
    assert game.eval('BalatroMCP.util.tooltip_details(card).identity_hidden') is False


async def test_library_tools_share_existing_surface_and_read_achievements_on_demand():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "data": {"state_token": "i:2", "state_version": 7, "achievements": {"entries": []}}})
    server = create_server(make_client(handler))
    result = await call(server, "get_game_state", {"section": "achievements"})
    assert result["structuredContent"]["state_token"] == "i:2"
    assert [(r.method, r.url.path) for r in requests] == [("GET", "/achievements")]
    tools = await server.list_tools()
    assert len(tools) == 20
    tool = next(t for t in tools if t.name == "manage_run")
    assert "collection" in tool.inputSchema["properties"]["operation"]["enum"]
    assert "page" in tool.inputSchema["properties"] and "category" in tool.inputSchema["properties"]


async def test_collection_action_sends_only_its_typed_parameters():
    requests = []
    def handler(request):
        if request.method=="GET":
            assert request.url.path=="/action-result/library-seals"
            return httpx.Response(200,json={"ok":True,"data":{"status":"completed","state":{"screen":"MENU","state_version":7,"state_token":"i:2","actions":[]}}})
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "data": {"status": "completed"}})
    server = create_server(make_client(handler))
    result = await call(server, "manage_run", {"operation": "collection", "category": "seals", "state_token": "i:1", "request_id": "library-seals"})
    assert not result.get("isError")
    assert requests == [{"action": "open_collection", "category": "seals", "state_token": "i:1", "request_id": "library-seals"}]


@pytest.mark.parametrize("detail", ["compact", "full"])
def test_older_visibility_contract_cannot_bypass_identity_masking(detail):
    with pytest.raises(ToolError, match="visibility contract is outdated"):
        project_state({"screen": "SHOP", "state_version": 5}, detail)


async def test_achievement_reader_rejects_wrong_mod_contract():
    server = create_server(make_client(lambda _: httpx.Response(200, json={"ok": True, "data": {"state_version": 5}})))
    result = await call(server, "get_game_state", {"section": "achievements"})
    assert result["isError"]


@pytest.mark.parametrize("operation,extra", [("collection_page", {}), ("collection", {"page": 2}), ("close_overlay", {"category": "jokers"})])
async def test_library_parameter_mismatches_never_send_write(operation, extra):
    def handler(_): raise AssertionError("Invalid UI command must not be sent")
    result = await call(create_server(make_client(handler)), "manage_run", {"operation": operation, **extra, "state_token": "i:1", "request_id": "library-bad-args"})
    assert result["isError"]
