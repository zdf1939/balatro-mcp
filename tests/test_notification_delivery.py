import asyncio
import copy
import sys

import httpx
import pytest

from balatro_mcp.history import HistoryStore
from balatro_mcp.notifications import NotificationDelivery
from balatro_mcp.server import LocalAuth, create_server
from .test_compact_and_receipts import call
from .test_history import Native
from .test_protocol import TOKEN


@pytest.fixture(autouse=True)
async def persistent_protocol_clients(monkeypatch):
    # One real ASGI lifespan per server, across all repeated/concurrent reads.
    clients, workers, lock = {}, [], asyncio.Lock()
    async def serve(server, initialized, stop):
        try:
            app = server.streamable_http_app()
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=LocalAuth(app, TOKEN, 18082)),
                    base_url="http://127.0.0.1:18082") as client:
                    initialized.set_result(client)
                    await stop.wait()
        except BaseException as error:
            if not initialized.done():
                initialized.set_exception(error)
            raise
    try:
        async def request(server, name, args):
            async with lock:
                if server not in clients:
                    initialized, stop = asyncio.get_running_loop().create_future(), asyncio.Event()
                    task = asyncio.create_task(serve(server, initialized, stop))
                    workers.append((task, stop))
                    clients[server] = await initialized
            response = await clients[server].post("/mcp", headers={"Authorization": "Bearer " + TOKEN,
                "Accept": "application/json, text/event-stream"}, json={"jsonrpc": "2.0", "id": 1,
                "method": "tools/call", "params": {"name": name, "arguments": args}})
            return response.json()["result"]
        monkeypatch.setattr(sys.modules[__name__], "call", request)
        yield
    finally:
        for task, stop in workers:
            stop.set()
        await asyncio.gather(*(task for task, _ in workers))


def notices(count):
    return [{"sequence": i, "text": f"Native unlock {i}", "source": "native_notification"} for i in range(1, count + 1)]


@pytest.fixture
def store(tmp_path):
    value = HistoryStore(tmp_path / "history.sqlite3")
    yield value
    value.close()


def with_notices(count=1):
    native = Native()
    native.state.update(instance_id="game-1", notifications=notices(count))
    return native


async def state(server, **args):
    result = await call(server, "get_game_state", args)
    assert not result.get("isError")
    return result["structuredContent"]


async def test_repeated_state_reads_drain_all_notices_in_order_without_tail_loss(store):
    native = with_notices(8)
    server = create_server(native, history=store)
    responses = [await state(server) for _ in range(4)]
    assert [[n["sequence"] for n in r["notifications"]] for r in responses] == [[1, 2, 3], [4, 5, 6], [7, 8], []]
    assert responses[0]["notification_delivery"]["pending"] == 5
    assert {r["state_token"] for r in responses} == {"game-1:1"}
    assert len(native.state["notifications"]) == 8, "Native history must not be cleared"


async def test_old_notifications_do_not_repeat_after_service_and_database_reopen(store):
    native = with_notices(1)
    assert (await state(create_server(native, history=store)))["notifications"]
    reopened = HistoryStore(store.path)
    try:
        response = await state(create_server(native, history=reopened))
        assert response["notifications"] == []
        archive = reopened.read(reopened.bind(native.context))
        recorded = [event for event in archive["history"] if event["kind"] == "notification"]
        assert len(recorded) == 1 and recorded[0]["notification"]["text"] == "Native unlock 1"
    finally:
        reopened.close()


async def test_new_sequence_with_identical_text_remains_a_new_native_notice(store):
    native = with_notices()
    server = create_server(native, history=store)
    await state(server)
    native.state["notifications"].append({**native.state["notifications"][0], "sequence": 2})
    assert [n["sequence"] for n in (await state(server))["notifications"]] == [2]


async def test_account_profile_and_game_instance_sequences_are_independent(store):
    native = with_notices()
    server = create_server(native, history=store)
    await state(server)
    assert (await state(server))["notifications"] == []
    for key, value in [("profile", "SECOND_PROFILE"), ("account", "SECOND_ACCOUNT")]:
        native.context[key] = value
        assert len((await state(server))["notifications"]) == 1
    native.context["instance_id"] = native.state["instance_id"] = "game-2"
    assert len((await state(server))["notifications"]) == 1


async def test_full_state_and_achievement_reads_share_delivery_cursor(store):
    native = with_notices(6)
    original = native.request
    async def request(method, path, payload=None):
        if path == "/achievements":
            return {"state_version": 7, "achievements": {"notifications": copy.deepcopy(native.state["notifications"])}}
        return await original(method, path, payload)
    native.request = request
    server = create_server(native, history=store)
    assert len((await state(server, detail="full"))["notifications"]) == 6
    assert (await state(server, section="achievements"))["achievements"]["notifications"] == []
    assert len(native.state["notifications"]) == 6


async def test_section_only_and_available_actions_reads_do_not_consume_notices(store):
    native = with_notices()
    native.state["deck"] = {"remaining_count": 52}
    server = create_server(native, history=store)
    assert "notifications" not in await state(server, section="deck")
    await call(server, "get_available_actions", {})
    assert len((await state(server))["notifications"]) == 1


async def test_receipt_without_state_does_not_consume_and_replayed_receipts_do_not_repeat(store):
    native = with_notices()
    native.receipts["receipt-notice"] = {"request_id": "receipt-notice", "status": "completed", "state": copy.deepcopy(native.state)}
    server = create_server(native, history=store)
    first = await call(server, "get_action_result", {"request_id": "receipt-notice", "include_state": False})
    assert "state" not in first["structuredContent"]
    second = await call(server, "get_action_result", {"request_id": "receipt-notice"})
    assert len(second["structuredContent"]["state"]["notifications"]) == 1
    third = await call(server, "get_action_result", {"request_id": "receipt-notice"})
    assert third["structuredContent"]["state"]["notifications"] == []


async def test_internal_action_and_receipt_polling_do_not_consume_foreground_notice(store):
    native = with_notices(5)
    async def action(*args, **kwargs):
        return {"request_id": "notice-action", "status": "accepted", "state": copy.deepcopy(native.state)}
    async def result(identity):
        return {"request_id": identity, "status": "completed", "state": copy.deepcopy(native.state)}
    native.action, native.result = action, result
    server = create_server(native, history=store)
    reply = await call(server, "manage_shop", {"state_token": "game-1:1", "request_id": "notice-action", "operation": "reroll"})
    assert [n["sequence"] for n in reply["structuredContent"]["state"]["notifications"]] == [1, 2, 3]
    assert [n["sequence"] for n in (await state(server))["notifications"]] == [4, 5]


async def test_explicit_history_preserves_notices_without_consuming_pending_batch(store):
    native = with_notices(5)
    server = create_server(native, history=store)
    await state(server)
    archive = await call(server, "get_action_history", {})
    assert len([event for event in archive["structuredContent"]["history"] if event["kind"] == "notification"]) == 5
    assert len((await state(server))["notifications"]) == 2


async def test_persisted_pending_notices_survive_native_ring_truncation(store):
    native = with_notices(8)
    server = create_server(native, history=store)
    await state(server)
    native.state["notifications"] = native.state["notifications"][-2:]
    assert [n["sequence"] for n in (await state(server))["notifications"]] == [4, 5, 6]


async def test_concurrent_reads_do_not_duplicate_the_same_notice(store):
    server = create_server(with_notices(2), history=store)
    values = await asyncio.gather(state(server), state(server))
    assert sorted(n["sequence"] for value in values for n in value["notifications"]) == [1, 2]


async def test_without_journal_deduplication_is_explicitly_ephemeral():
    native = with_notices()
    server = create_server(native)
    first = await state(server)
    assert not first["notification_delivery"]["persisted"]
    assert (await state(server))["notifications"] == []


def test_failed_archive_write_rolls_back_delivery_mark_and_can_be_retried(store, monkeypatch):
    binding = store.bind(Native().context)
    original = store.event
    monkeypatch.setattr(store, "event", lambda *a, **k: (_ for _ in ()).throw(OSError("fixture write failure")))
    with pytest.raises(OSError):
        store.deliver_notifications(binding, notices(1), 3)
    assert store.db.execute("SELECT COUNT(*) FROM notification_inbox").fetchone()[0] == 0
    monkeypatch.setattr(store, "event", original)
    assert store.deliver_notifications(binding, notices(1), 3)[0] == notices(1)
