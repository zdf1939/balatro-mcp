"""Performance contracts: no live game, native saves, or production journal."""
import asyncio
import copy
import json
import socket
import threading
import time

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from balatro_mcp.client import GameClient, GameReply
from balatro_mcp.history import HistoryStore
from balatro_mcp.history_client import JournalClient
from balatro_mcp.server import create_server, project_state
from .conftest import MOD, game as game_fixture
from .test_compact_and_receipts import call
from .test_history import Native
from .test_protocol import TOKEN, make_client


@pytest.fixture
def store(tmp_path):
    value = HistoryStore(tmp_path / "history.sqlite3")
    yield value
    value.close()


def test_progress_receipts_do_not_generate_any_state(game):
    game.execute('''
        BalatroMCP.requests={['original-id']={request_id='original-id',action='play_hand',status='accepted',phase='executing'}}
        BalatroMCP.state.build_state=function() error('Progress must not build state') end
        for i=1,25 do
            local r=BalatroMCP.actions.result(BalatroMCP,'original-id',{receipt_only=true})
            assert(r.phase=='executing' and r.state==nil and r.observation.screen)
        end
        assert(BalatroMCP.pending==nil and native_calls.play==nil)
    ''')


def test_compact_full_and_section_share_token_and_lazy_setup_descriptions(game):
    game.execute('''
        G.P_CENTER_POOLS={Back={{key='b_red',name='Red Deck',unlocked=true}},Stake={{key='stake_white',name='White'}}}
        BalatroMCP.policy.stake_unlocked=function() return true end
        Back=function() return {generate_UI=function()
            native_calls.setup=(native_calls.setup or 0)+1
            return {config={text='Native deck description'}}
        end} end
        local compact=BalatroMCP.state.build_state(BalatroMCP,{detail='compact'})
        assert(native_calls.setup==nil and compact.deck.catalog==nil and compact.hand_levels==nil)
        local full=BalatroMCP.state.build_state(BalatroMCP)
        assert(native_calls.setup==1 and full.deck.catalog and full.hand_levels)
        assert(full.run_setup.decks[1].description=='Native deck description')
        local section=BalatroMCP.state.build_state(BalatroMCP,{detail='compact',section='run_setup'})
        assert(native_calls.setup==2 and section.hand==nil and section.run_setup.decks[1].description)
        assert(compact.state_token==full.state_token and full.state_token==section.state_token)
        G.P_CENTER_POOLS.Back[1].unlocked=false
        assert(BalatroMCP.state.build_state(BalatroMCP,{detail='compact'}).state_token~=compact.state_token)
    ''')


def test_overlapping_deck_pools_resolve_each_suit_once_per_snapshot(game):
    game.execute('''
        G.playing_cards={};G.deck.cards={};native_calls.suits=0
        for i=1,52 do
            local card=make_card('Default')
            card.base={value='Ace',suit='Spades'}
            function card:is_suit(suit) native_calls.suits=native_calls.suits+1;return suit=='Spades' end
            G.playing_cards[i]=card;G.deck.cards[i]=card
        end
        local first=BalatroMCP.state.build_state(BalatroMCP)
        assert(native_calls.suits==52*4)
        assert(first.deck.total.suits.Spades==52 and first.deck.remaining.suits.Spades==52 and first.deck.unplayed.suits.Spades==52)
        G.playing_cards[1].debuff=true
        local next_state=BalatroMCP.state.build_state(BalatroMCP)
        assert(native_calls.suits==52*4*2)
        assert(next_state.deck.total.effective_ranks.Ace==51 and first.state_token~=next_state.state_token)
    ''')


def setup_http(game):
    game.execute('package.preload.socket=function() return {bind=function() return nil,"fixture" end} end')
    game.globals().HTTP = game.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
    game.execute('server=HTTP.new(BalatroMCP,{port=18081,token=string.rep("x",32)})')


def test_native_response_views_are_validated_and_legacy_full_remains(game):
    setup_http(game)
    game.execute('''
        local headers={host='127.0.0.1:18081',authorization='Bearer '..string.rep('x',32)}
        local request={method='GET',path='/state',headers=headers}
        local status,reply=server:handle_request(request)
        assert(status==200 and reply.data.deck.catalog)
        headers['x-balatro-view']='compact'
        status,reply=server:handle_request(request)
        assert(status==200 and reply.data.deck.catalog==nil)
        headers['x-balatro-section']='deck'
        status,reply=server:handle_request(request)
        assert(status==200 and reply.data.deck.catalog and reply.data.hand==nil)
        headers['x-balatro-section']='hidden_engine'
        assert(server:handle_request(request)==400)
        headers.authorization=nil
        assert(server:handle_request(request)==401)
    ''')


def test_native_keepalive_consumes_post_once_and_closes_on_idle(game):
    setup_http(game)
    game.globals().fixture_decode = lambda value: game.table_from(json.loads(value))
    game.execute('BalatroMCP.JSON.decode=fixture_decode')
    game.execute(r'''
        local token=BalatroMCP.state.build_state(BalatroMCP).state_token
        local body=BalatroMCP.JSON.encode({action='start_run',request_id='keepalive-write',state_token=token})
        local base='Host: 127.0.0.1:18081\r\nAuthorization: Bearer '..string.rep('x',32)..
            '\r\nConnection: keep-alive\r\nX-Balatro-View: receipt\r\n'
        wire={feed='POST /action HTTP/1.1\r\n'..base..'Content-Type: application/json\r\nContent-Length: '..#body..'\r\n\r\n'..body,sends={}}
        function wire:receive() local value=self.feed;self.feed=nil;return nil,'timeout',value or '' end
        function wire:send(value) self.sends[#self.sends+1]=value;return #value end
        function wire:close() self.closed=true end
        local peer={socket=wire,buffer='',accepted_at=test_time}
        server.clients={peer}
        server:read_clients();server:read_clients();server:read_clients()
        assert(native_calls.start_run==1 and not wire.closed and #wire.sends==1 and peer.buffer=='')
        assert(string.find(wire.sends[1],'Connection: keep%-alive'))
        wire.feed='GET /action-result/keepalive-write HTTP/1.1\r\n'..base..'\r\n'
        server:read_clients();server:read_clients();server:read_clients()
        assert(native_calls.start_run==1 and #wire.sends==2 and not wire.closed)
        assert(server.timing.count==2)
        test_time=test_time+6
        server:read_clients()
        assert(wire.closed and #server.clients==0)
    ''')


def test_optional_private_context_failure_never_escapes_game_loop(game):
    setup_http(game)
    game.execute(r'''
        BalatroMCP.telemetry.context=function() error('private failure') end
        local client={buffer='GET /state HTTP/1.1\r\nHost: 127.0.0.1:18081\r\nX-Balatro-Context: bundled\r\nAuthorization: Bearer '..string.rep('x',32)..'\r\n\r\n'}
        assert(pcall(server.handle_client,server,client))
        assert(string.find(client.output,'HTTP/1.1 200 OK',1,true))
        assert(not string.find(client.output,'private failure',1,true) and not string.find(client.output,'_context',1,true))
    ''')


def test_older_transports_never_receive_bundled_private_context(game):
    setup_http(game)
    game.execute(r'''
        BalatroMCP.telemetry.context=function() return {account='PRIVATE_ACCOUNT',profile='PRIVATE_PROFILE',instance_id='fixture'} end
        local request='GET /state HTTP/1.1\r\nHost: 127.0.0.1:18081\r\nAuthorization: Bearer '..string.rep('x',32)..'\r\n'
        local client={buffer=request..'\r\n'}
        server:handle_client(client)
        assert(not string.find(client.output,'_context',1,true) and not string.find(client.output,'PRIVATE_ACCOUNT',1,true))
        client.buffer=request..'X-Balatro-Context: bundled\r\n\r\n'
        server:handle_client(client)
        assert(string.find(client.output,'_context',1,true))
    ''')


async def test_http_pool_reused_and_closed_explicitly():
    client = make_client(lambda _: httpx.Response(200, json={"ok": True, "data": {}}))
    await client.request("GET", "/health")
    pooled = client._http
    await client.request("GET", "/health")
    assert client._http is pooled and not pooled.is_closed
    await client.aclose()
    assert pooled.is_closed and client._http is None


async def test_real_loopback_reuses_native_http_connection_without_repeating_post():
    """Run the Lua HTTP implementation on isolated Python sockets, not Balatro."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0));listener.listen(4);listener.setblocking(False)
    port = listener.getsockname()[1]
    ready, stop = threading.Event(), threading.Event()
    sockets, errors, metrics = [listener], [], {"accepted": 0, "writes": 0}
    def worker():
        try:
            lua = game_fixture.__wrapped__()
            def accepted(*_):
                try:
                    connection, _address = listener.accept()
                except BlockingIOError:
                    return None
                connection.setblocking(False);sockets.append(connection);metrics["accepted"] += 1
                peer = lua.table()
                peer["settimeout"] = lambda *_: None
                def receive(*_):
                    try:
                        data = connection.recv(65536)
                        return (None, "timeout", data.decode()) if data else (None, "closed", "")
                    except BlockingIOError:
                        return None, "timeout", ""
                def send(_self, value, first=1):
                    try:
                        return first-1+connection.send(value.encode()[first-1:])
                    except BlockingIOError:
                        return None, "timeout", first-1
                peer["receive"], peer["send"] = receive, send
                peer["close"] = lambda *_: connection.close()
                return peer
            server_socket = lua.table()
            server_socket["settimeout"] = lambda *_: None
            server_socket["accept"] = accepted
            lua.globals().fixture_socket = server_socket
            lua.globals().fixture_now = time.monotonic
            lua.globals().fixture_decode = lambda value: lua.table_from(json.loads(value))
            lua.execute('''
                love.timer.getTime=fixture_now
                BalatroMCP.JSON.decode=fixture_decode
                package.preload.socket=function() return {bind=function() return fixture_socket end} end
                local native=G.FUNCS.start_run
                G.FUNCS.start_run=function(...)
                    native(...);G.blind_select={};G.blind_prompt_box={}
                end
            ''')
            lua.globals().HTTP = lua.execute((MOD / "http_server.lua").read_text(encoding="utf-8"))
            lua.globals().fixture_port = port
            lua.execute('server=HTTP.new(BalatroMCP,{port=fixture_port,token="' + TOKEN + '"})')
            ready.set()
            while not stop.wait(.001):
                lua.execute('server:update();finish_events()')
                metrics["writes"] = lua.eval('native_calls.start_run or 0')
        except BaseException as error:
            errors.append(error);ready.set()
        finally:
            for connection in sockets:
                connection.close()
    thread = threading.Thread(target=worker, daemon=True);thread.start()
    client = GameClient(f"http://127.0.0.1:{port}", TOKEN)
    try:
        assert ready.wait(3) and not errors
        state = await client.snapshot()
        result = await client.action("start_run", state["state_token"], "tcp-original")
        assert result["status"] == "accepted" and "state" not in result
        for _ in range(10):
            result = await client.poll("tcp-original")
            if result["status"] == "completed":
                break
            await asyncio.sleep(.01)
        assert result["status"] == "completed" and "state" not in result
        final = await client.result("tcp-original")
        assert final["state"]["screen"] == "BLIND_SELECT"
        assert metrics == {"accepted": 1, "writes": 1} and not errors
    finally:
        await client.aclose();stop.set();thread.join(3)
    assert not thread.is_alive() and not errors


@pytest.mark.parametrize("detail", ["compact", "full"])
async def test_atomic_context_never_reaches_output_or_journal_and_avoids_extra_context_get(store, detail):
    calls = []
    context = Native().context
    def handler(request):
        calls.append(request.url.path)
        assert request.url.path == "/state"
        return httpx.Response(200, json={"ok": True, "data": {**Native().state, "_context": context}})
    result = await call(create_server(make_client(handler), history=store), "get_game_state", {"detail":detail})
    assert not result.get("isError") and calls == ["/state"]
    for output in (json.dumps(result), "\n".join(store.db.iterdump())):
        assert "_context" not in output and "PRIVATE_ACCOUNT_A" not in output and "PRIVATE_PROFILE" not in output


async def test_default_wait_finishes_after_old_four_second_limit_and_reads_state_once():
    calls = []
    started = None
    full_reads = 0
    async def handler(request):
        nonlocal started, full_reads
        calls.append((request.method, request.url.path, request.headers["X-Balatro-View"]))
        if request.method == "POST":
            started = asyncio.get_running_loop().time()
        completed = started is not None and asyncio.get_running_loop().time()-started > 4.1
        data = {"request_id": "auto-completion", "status": "completed" if completed else "accepted",
            "phase": "completed" if completed else "executing"}
        if completed:
            data["score_report"] = {"hand_score": 1234, "total_score": 5678, "events": []}
        if request.headers["X-Balatro-View"] == "compact":
            full_reads += 1
            data["state"] = {"screen": "SELECTING_HAND", "state_version": 7, "state_token": "game:2", "actions": []}
        return httpx.Response(200, json={"ok": True, "data": data})
    result = await call(create_server(make_client(handler)), "play_hand",
        {"request_id": "auto-completion", "state_token": "game:1", "card_indices": [1]})
    data = result["structuredContent"]
    assert data["status"] == "completed" and data["state"]["state_token"] == "game:2"
    assert data["score_report"]["hand_score"] == 1234 and full_reads == 1
    assert sum(method == "POST" for method, _, _ in calls) == 1
    assert all(path == "/action-result/auto-completion" for method, path, _ in calls if method == "GET")


async def test_wait_deadline_includes_dispatch_and_slow_underlying_get():
    calls = []
    async def handler(request):
        calls.append(request.method)
        await asyncio.sleep(.04 if request.method == "POST" else 2)
        return httpx.Response(200, json={"ok": True, "data": {"request_id": "deadline-original", "status": "accepted"}})
    started = asyncio.get_running_loop().time()
    result = await call(create_server(make_client(handler), settle_seconds=.25), "select_hand",
        {"request_id": "deadline-original", "state_token": "game:1", "card_indices": []})
    elapsed = asyncio.get_running_loop().time()-started
    assert elapsed < .65 and calls == ["POST", "GET"]
    data = result["structuredContent"]
    assert data["status"] == "accepted" and data["wait_timed_out"]
    assert "SAME" in data["next_step"] or data["next_step"].startswith("Receipt polling")


async def test_completed_score_is_retained_when_final_snapshot_is_unavailable():
    calls = []
    def handler(request):
        calls.append(request.method)
        if request.headers["X-Balatro-View"] == "compact":
            raise httpx.ReadError("private transport details")
        return httpx.Response(200, json={"ok": True, "data": {"request_id": "final-state-fail",
            "status": "accepted" if request.method == "POST" else "completed", "score_report": {"hand_score": 900}}})
    data = (await call(create_server(make_client(handler)), "play_hand",
        {"request_id": "final-state-fail", "state_token": "game:1", "card_indices": [1]}))["structuredContent"]
    assert data["status"] == "completed" and data["score_report"]["hand_score"] == 900
    assert data["current_state_required"] and "state" not in data and calls == ["POST", "GET", "GET"]


@pytest.mark.parametrize("wait_seconds", [0, 1])
async def test_stateless_receipt_read_never_builds_final_state(wait_seconds):
    calls = []
    def handler(request):
        calls.append(request)
        assert request.headers["X-Balatro-View"] == "receipt"
        return httpx.Response(200, json={"ok": True, "data": {"request_id": "no-state-receipt", "status": "completed",
            "observation": {"screen": "SHOP", "busy": False}}})
    data = (await call(create_server(make_client(handler)), "get_action_result",
        {"request_id": "no-state-receipt", "wait_seconds": wait_seconds, "include_state": False}))["structuredContent"]
    assert len(calls) == 1 and calls[0].method == "GET" and "state" not in data
    assert "state_token" not in data["observation"] and data["current_state_required"]


async def test_stateless_historical_completed_receipt_preserves_known_result(store):
    first = JournalClient(Native(), store, project_state)
    await first.action("buy", "game-1:1", "old-completed")
    second = JournalClient(Native(instance="game-2"), store, project_state)
    result = await second.poll("old-completed")
    assert result["status"] == "completed" and result["historical_receipt"] and "state" not in result
    assert not second.client.posts


async def test_invalid_context_cannot_dispatch_an_action(store):
    native = Native()
    native.context = {}
    client = JournalClient(native, store, project_state)
    with pytest.raises(ToolError, match="no action was sent"):
        await client.action("buy", "game:1", "invalid-context")
    assert not native.posts


async def test_regular_state_read_reconciles_completed_original_request(store):
    native = Native()
    client = JournalClient(native, store, project_state)
    binding = store.bind(native.context)
    store.prepare(binding, "missed-completion", {"request_id": "missed-completion", "action": "buy", "state_token": "game-1:1"})
    store.result(binding, "missed-completion", {"status": "accepted", "phase": "executing"})
    native.receipts["missed-completion"] = {"request_id": "missed-completion", "status": "completed", "phase": "completed"}
    result = await client.snapshot()
    assert not result["history"]["pending_requests"] and native.posts == []
    assert store.previous(binding, "missed-completion")["phase"] == "completed"


async def test_old_unconfirmed_records_never_starve_current_reconciliation(store):
    native = Native(instance="current")
    current = store.bind(native.context)
    store.prepare(current, "current-request", {"request_id": "current-request", "action": "buy"})
    native.receipts["current-request"] = {"request_id": "current-request", "status": "completed"}
    old = store.bind({**native.context, "instance_id": "old"})
    for i in range(60):
        identity = f"old-request-{i:03}"
        store.prepare(old, identity, {"request_id": identity, "action": "buy"})
        store.result(old, identity, {"status": "accepted", "phase": "executing"})
    result = await JournalClient(native, store, project_state).snapshot()
    hint = result["history"]
    assert hint["pending_request_count"] == 0 and hint["pending_requests"] == []
    assert hint["historical_unconfirmed_count"] == hint["unconfirmed_request_count"] == 60
    assert store.previous(old, "old-request-000")["phase"] == "executing"
    historical = store.read(current, view="handoff")["pending_requests"]
    assert all(row["phase"] == "uncertain" and row["last_known_phase"] == "executing" for row in historical)
    assert all(not row["receipt_query_available"] for row in historical) and not native.posts


async def test_missing_receipt_readback_is_bounded_and_does_not_retry_write(store):
    native = Native()
    binding = store.bind(native.context)
    store.prepare(binding, "missing-receipt", {"request_id": "missing-receipt", "action": "buy"})
    queries = []
    original = native.result
    async def result(identity):
        queries.append(identity)
        return await original(identity)
    native.result = result
    client = JournalClient(native, store, project_state)
    await client.snapshot();await client.snapshot()
    assert queries == ["missing-receipt"] and not native.posts
    assert store.previous(binding, "missing-receipt")["phase"] == "uncertain"


async def test_background_readback_deadline_preserves_current_observation(store):
    native = Native()
    binding = store.bind(native.context)
    store.prepare(binding, "slow-readback", {"request_id": "slow-readback", "action": "buy"})
    async def result(_):
        await asyncio.sleep(3)
        return {"status": "completed"}
    native.result = result
    started = asyncio.get_running_loop().time()
    data = await JournalClient(native, store, project_state).snapshot()
    assert asyncio.get_running_loop().time()-started < 1.3
    assert data["run"]["dollars"] == 10 and data["history"]["pending_request_count"] == 1
    assert store.previous(binding, "slow-readback")["phase"] == "prepared" and not native.posts


@pytest.mark.parametrize("code", ["invalid_game_response", "response_encoding_failed", "internal_error", "game_error"])
async def test_ambiguous_post_errors_remain_unconfirmed_and_are_never_retried(store, code):
    native = Native();native.error = ToolError(json.dumps({"code": code}))
    client = JournalClient(native, store, project_state)
    with pytest.raises(ToolError):
        await client.action("buy", "game-1:1", "uncertain-post")
    binding = store.bind(native.context)
    assert store.previous(binding, "uncertain-post")["phase"] == "uncertain"
    data = await client.action("buy", "game-1:1", "uncertain-post")
    assert data["status"] == "outcome_unknown" and native.posts == ["uncertain-post"]


def test_repeated_identical_snapshots_and_receipts_do_not_rewrite_database(store):
    binding = store.bind(Native().context)
    state = project_state(Native().state)
    store.observe(binding, state)
    before = store.db.total_changes
    store.observe(binding, state)
    assert store.db.total_changes == before
    store.prepare(binding, "dedup-receipt", {"request_id": "dedup-receipt", "action": "buy"})
    reply = {"request_id": "dedup-receipt", "status": "accepted", "phase": "executing"}
    store.result(binding, "dedup-receipt", reply)
    before = store.db.total_changes
    store.result(binding, "dedup-receipt", reply)
    assert store.db.total_changes == before


def test_rapid_profile_and_instance_switches_preserve_last_observed_handoff(store, monkeypatch):
    import balatro_mcp.history as module
    clock = [100.0]
    monkeypatch.setattr(module.time, "time", lambda: clock[0])
    native = Native()
    first = store.bind(native.context)
    store.observe(first, project_state(native.state))
    clock[0] += .1
    second = store.bind({**native.context, "profile": "OTHER_PROFILE"})
    store.observe(second, {"screen": "MENU"})
    clock[0] += .1
    again = store.bind(native.context)
    store.observe(again, project_state(native.state))
    assert store.offline("PRIVATE_ACCOUNT_A")["scope"] == first["scope"]
    clock[0] += .1
    newer = store.bind({**native.context, "instance_id": "newer-process"})
    store.observe(newer, {"screen": "MENU"})
    clock[0] += .1
    store.observe(first, project_state(native.state))
    assert store.offline("PRIVATE_ACCOUNT_A")["run_ref"] == first["run_ref"]


async def test_reading_old_completed_receipt_does_not_move_it_to_new_run(store):
    native = Native()
    client = JournalClient(native, store, project_state)
    await client.action("buy", "game-1:1", "previous-run-buy")
    original = store.bind(native.context)
    native.context.update(run_epoch=1, run_origin="new_run")
    current = store.bind(native.context)
    native.state["screen"] = "BLIND_SELECT"
    native.receipts["previous-run-buy"]["state"] = copy.deepcopy(native.state)
    result = await client.result("previous-run-buy")
    assert result["state"]["screen"] == "BLIND_SELECT"
    assert store.previous(current, "previous-run-buy")["run_ref"] == original["run_ref"]
    assert original["run_ref"] != current["run_ref"]


async def test_manual_run_change_does_not_reassign_inflight_buy_intent(store):
    native = Native()
    original_binding = store.bind(native.context)
    original_action = native.action
    async def action(*args, **kwargs):
        reply = await original_action(*args, **kwargs)
        native.context.update(run_epoch=1, run_origin="new_run")
        native.state["screen"] = "BLIND_SELECT"
        reply["state"] = copy.deepcopy(native.state)
        return reply
    native.action = action
    client = JournalClient(native, store, project_state)
    await client.action("buy", "game-1:1", "inflight-original")
    current = store.bind(native.context)
    assert current["run_ref"] != original_binding["run_ref"]
    assert store.previous(current, "inflight-original")["run_ref"] == original_binding["run_ref"]


async def test_section_reads_do_not_overwrite_complete_handoff_snapshot(store):
    native = Native()
    async def snapshot(detail, section):
        if section != "all":
            return {"screen": "SHOP", "state_version": 7, "state_token": "game-1:1", "deck": {"total_count": 52}}
        return copy.deepcopy(native.state)
    native.snapshot = snapshot
    client = JournalClient(native, store, project_state)
    await client.snapshot()
    before = store.read(store.bind(native.context), view="handoff")["historical_observation"]
    await client.snapshot(section="deck")
    after = store.read(store.bind(native.context), view="handoff")["historical_observation"]
    assert before == after and after["run"]["dollars"] == 10


async def test_cancelled_wait_keeps_one_original_write_and_queryable_result():
    entered = asyncio.Event()
    posts = []
    async def handler(request):
        if request.method == "POST":
            posts.append(json.loads(request.content)["request_id"])
        else:
            entered.set()
            await asyncio.sleep(2)
        return httpx.Response(200, json={"ok": True, "data": {"status": "accepted", "request_id": "cancel-original"}})
    server = create_server(make_client(handler))
    # Call the registered function directly so client cancellation reaches the
    # same waiting task, without depending on ASGI disconnect scheduling.
    func = server._tool_manager._tools["select_hand"].fn
    task = asyncio.create_task(func(card_indices=[], state_token="game:1", request_id="cancel-original"))
    await entered.wait();task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert posts == ["cancel-original"]
