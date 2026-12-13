import json

import httpx
import pytest

from balatro_mcp.client import GameClient
from balatro_mcp.server import LocalAuth, create_server, project_state
from .test_protocol import TOKEN, make_client


def test_compact_scene_and_on_demand_sections_preserve_token():
    raw={"screen":"SELECTING_HAND","state_version":7,"state_token":"game:4","hand":{"cards":[]},
        "shop":{"jokers":[{"name":"Previously viewed shop"}]},"pack":{"cards":[]},
        "hand_levels":{"Pair":{"chips":10,"mult":2}},
        "deck":{"remaining_count":44,"total_count":52,"catalog":[{"rank":"Ace","count":4}]},
        "actions":[{"name":"play_hand","tool":"play_hand","enabled":True,"current_selection_allowed":False,"tool_arguments":{}},
                   {"name":"cash_out","tool":"cash_out","enabled":False,"reason":"round_eval_not_ready"}]}
    compact=project_state(raw)
    assert compact["actions"]==[{"tool":"play_hand","arguments":{},"status":"needs_selection"}]
    assert not {"shop","pack","hand_levels"}.intersection(compact)
    assert "catalog" not in compact["deck"]
    deck=project_state(raw,section="deck")
    assert deck["state_token"]==compact["state_token"]==raw["state_token"]
    assert deck["deck"]["catalog"]==raw["deck"]["catalog"] and "hand" not in deck
    assert project_state(raw,"full") is raw


def test_menu_does_not_look_like_an_empty_loaded_run():
    raw={"screen":"MENU","state_version":7,"state_token":"game:1","run":{"dollars":0},"hand":{},"actions":[]}
    compact=project_state(raw)
    assert "run" not in compact and "hand" not in compact


def test_archived_receipt_still_prevents_replay_and_id_conflict(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}
        for i=1,260 do
            local r={action="select_cards",card_indices={},request_id="selection-"..i,state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
            if i==1 then first_request=r end
            assert(BalatroMCP.actions.execute(BalatroMCP,r)); finish_events()
        end
    ''')
    receipt=game.eval('BalatroMCP.actions.execute(BalatroMCP,first_request)')
    assert receipt.replayed and receipt.archived and receipt.status=="completed"
    assert game.eval('BalatroMCP.requests["selection-260"].before') is None
    assert game.eval('BalatroMCP.requests["selection-260"].selected_indices') is None
    game.execute('first_request.card_indices={1}')
    _,error=game.eval('BalatroMCP.actions.execute(BalatroMCP,first_request)')
    assert error.code=="request_id_conflict"


def test_new_actions_are_not_cut_off_after_4096_receipts(game):
    game.execute('''
        G.STATE=3; G.hand.cards={make_card("Default")}; BalatroMCP.requests={}; BalatroMCP.request_order={}
        for i=1,4096 do
            local id="archived-"..i
            BalatroMCP.requests[id]={request_id=id,action="select_cards",signature="prior",status="completed",archived=true}
            BalatroMCP.request_order[i]=id
        end
        request={action="select_cards",card_indices={},request_id="after-limit",state_token=BalatroMCP.state.build_state(BalatroMCP).state_token}
    ''')
    assert game.eval('BalatroMCP.actions.execute(BalatroMCP,request)').status=="accepted"
    game.execute('finish_events()')
    assert game.eval('BalatroMCP.actions.result(BalatroMCP,"after-limit")').status=="completed"


async def call(server,name,args):
    inner=server.streamable_http_app()
    async with inner.router.lifespan_context(inner):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=LocalAuth(inner,TOKEN,18082)),base_url="http://127.0.0.1:18082") as http:
            response=await http.post("/mcp",headers={"Authorization":"Bearer "+TOKEN,"Accept":"application/json, text/event-stream"},
                json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})
            return response.json()["result"]


async def test_short_wait_polls_same_id_and_sends_buy_and_use_once():
    calls=[]
    def handler(request):
        calls.append(request)
        if request.method=="POST":
            payload=json.loads(request.content)
            assert payload["action"]=="buy_use" and payload["request_id"]=="receipt-0001"
            status="accepted"
        else:
            assert request.url.path=="/action-result/receipt-0001"
            status="completed"
        return httpx.Response(200,json={"ok":True,"data":{"status":status,"request_id":"receipt-0001",
            "state":{"screen":"SHOP","state_version":7,"state_token":"game:2","actions":[]}}})
    result=await call(create_server(make_client(handler)),"manage_shop",{"operation":"buy_and_use","index":1,"state_token":"game:1","request_id":"receipt-0001"})
    assert result["structuredContent"]["status"]=="completed"
    assert [r.method for r in calls]==["POST","GET"]


async def test_zero_wait_returns_pending_without_replaying_or_forced_read():
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={"ok":True,"data":{"status":"accepted","request_id":"receipt-0001"}})
    result=await call(create_server(make_client(handler),settle_seconds=0),"select_hand",{"card_indices":[],"state_token":"game:1","request_id":"receipt-0001"})
    assert result["structuredContent"]["status"]=="accepted" and len(calls)==1


async def test_status_publishes_contract_even_when_game_is_closed():
    def handler(request): raise httpx.ConnectError("private detail")
    result=await call(create_server(make_client(handler)),"status",{})
    data=result["structuredContent"]
    assert not data["connected"] and data["tool_contract"]["version"]=="0.6.2"
    assert len(data["tool_contract"]["tools"])==20


def test_native_tag_tooltip_is_preserved_without_raw_ability(game):
    game.execute('''
        tag={key="tag_orbital",ability={secret=999}}
        function tag:get_uibox_table(sprite) sprite.ability_UIBox_table={main={{{config={text="Native visible Tag rule"}}}}}; return sprite end
        G.GAME.tags={tag,{hide_ability=true,key="hidden-tag",ability={secret=999}}}
    ''')
    tags=game.eval('BalatroMCP.state.build_state(BalatroMCP)').tags
    assert tags[1].description=="Native visible Tag rule" and tags[1].ability is None
    assert tags[2].hidden and tags[2].key is None
