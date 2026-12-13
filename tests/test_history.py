import asyncio
import copy
import json
import sqlite3

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from balatro_mcp.history import HistoryStore, account_identity
from balatro_mcp.history_client import JournalClient
from balatro_mcp.server import create_server, project_state
from .test_compact_and_receipts import call


class Native:
    def __init__(self, *, account="PRIVATE_ACCOUNT_A", profile="PRIVATE_PROFILE", instance="game-1"):
        self.context = {"account": account, "profile": profile, "instance_id": instance, "run_epoch": 0, "run_origin": "unobserved"}
        self.state = {"screen": "SHOP", "state_version": 7, "state_token": instance + ":1", "actions": [], "run": {"dollars": 10}}
        self.posts = []
        self.receipts = {}
        self.offline = False
        self.error = None
        self.store = None

    async def request(self, method, path, payload=None):
        if self.offline:
            raise ToolError('{"code":"game_unreachable"}')
        if path == "/context":
            return copy.deepcopy(self.context)
        if path == "/state":
            return copy.deepcopy(self.state)
        if path == "/health":
            return {"version": "0.6.0"}
        raise AssertionError((method, path))

    async def action(self, action, state_token, request_id, **params):
        if self.store:
            row = self.store.db.execute("SELECT phase FROM requests WHERE id=?", (request_id,)).fetchone()
            assert row and row[0] == "sent", "Intent must be durable before native dispatch"
        self.posts.append(request_id)
        if self.error:
            raise self.error
        if action == "start_run":
            self.context.update(run_epoch=1, run_origin="new_run")
            self.state["screen"] = "BLIND_SELECT"
        reply = {"request_id": request_id, "action": action, "status": "completed", "phase": "completed", "state": copy.deepcopy(self.state)}
        self.receipts[request_id] = copy.deepcopy(reply)
        return reply

    async def result(self, identity):
        if self.offline or identity not in self.receipts:
            raise ToolError('{"code":"unknown_request"}')
        return copy.deepcopy(self.receipts[identity])


@pytest.fixture
def store(tmp_path):
    value = HistoryStore(tmp_path / "private" / "history.sqlite3")
    yield value
    value.close()


async def test_write_is_durable_before_dispatch_and_survives_reopen(store):
    native = Native(); native.store = store
    client = JournalClient(native, store, project_state)
    result = await client.action("buy", "game-1:1", "receipt-persist", index=1)
    assert result["journal_persisted"] and not result["state"]["history"]["pending_requests"]
    reopened = HistoryStore(store.path)
    try:
        second = JournalClient(Native(instance="game-2"), reopened, project_state)
        result = await second.action("buy", "game-1:1", "receipt-persist", index=1)
        assert result["historical_receipt"] and result["replayed"]
        assert result["state"]["state_token"] == "game-2:1"
        assert second.client.posts == []
    finally:
        reopened.close()


async def test_conflicting_persistent_request_id_never_sends_another_write(store):
    native = Native(); client = JournalClient(native, store, project_state)
    await client.action("buy", "game-1:1", "receipt-conflict", index=1)
    with pytest.raises(ToolError, match="request_id_conflict"):
        await client.action("buy", "game-1:2", "receipt-conflict", index=2)
    assert len(native.posts) == 1


async def test_prepared_request_after_restart_is_unknown_not_retried(store):
    original = Native()
    binding = store.bind(original.context)
    payload = {"action": "buy", "state_token": "game-1:1", "request_id": "receipt-crash", "index": 1}
    store.prepare(binding, "receipt-crash", payload)
    native = Native(instance="game-2")
    client = JournalClient(native, store, project_state)
    result = await client.action("buy", "game-1:1", "receipt-crash", index=1)
    assert result["status"] == "outcome_unknown" and not native.posts
    handoff = await client.history(view="handoff")
    assert handoff["pending_requests"][0]["phase"] == "uncertain"
    assert handoff["pending_requests"][0]["last_known_phase"] == "prepared"
    assert handoff["historical_unconfirmed_count"] == 1 and handoff["pending_request_count"] == 0
    assert not handoff["pending_requests"][0]["receipt_query_available"]


async def test_network_failure_is_persisted_and_reconciled_only_by_get(store):
    native = Native(); native.error = ToolError('{"code":"outcome_unknown"}')
    client = JournalClient(native, store, project_state)
    with pytest.raises(ToolError):
        await client.action("buy", "game-1:1", "receipt-lost", index=1)
    native.receipts["receipt-lost"] = {"request_id": "receipt-lost", "action": "buy", "status": "completed", "state": native.state}
    handoff = await client.history(view="handoff")
    assert not handoff["pending_requests"] and native.posts == ["receipt-lost"]


async def test_cancellation_leaves_unresolved_intent(store):
    native = Native(); native.error = asyncio.CancelledError()
    client = JournalClient(native, store, project_state)
    with pytest.raises(asyncio.CancelledError):
        await client.action("buy", "game-1:1", "receipt-cancelled")
    binding = store.bind(native.context)
    assert store.pending(binding)[0]["phase"] == "uncertain"
    assert native.posts == ["receipt-cancelled"]


async def test_rejection_is_retained_without_resending(store):
    native = Native(); native.error = ToolError('{"code":"stale_state"}')
    client = JournalClient(native, store, project_state)
    for _ in range(2):
        with pytest.raises(ToolError, match="stale_state"):
            await client.action("buy", "game-1:1", "receipt-stale")
    assert len(native.posts) == 1
    assert not store.pending(store.bind(native.context))


async def test_history_namespaces_never_return_another_account_or_profile(store):
    first = JournalClient(Native(), store, project_state)
    observed = await first.request("GET", "/state")
    ref = observed["history"]["run_ref"]
    for native in (Native(account="PRIVATE_ACCOUNT_B"), Native(profile="OTHER_PROFILE")):
        second = JournalClient(native, store, project_state)
        history = await second.history(view="recent")
        assert all(event["run_ref"] != ref for event in history["history"])
        with pytest.raises(ToolError, match="unknown_run"):
            await second.history(run_ref=ref)
    public = json.dumps(observed)
    dump = "\n".join(store.db.iterdump())
    for private in ("PRIVATE_ACCOUNT_A", "PRIVATE_ACCOUNT_B", "PRIVATE_PROFILE", "OTHER_PROFILE"):
        assert private not in public and private not in dump


async def test_handoff_contains_no_usable_old_tokens(store):
    client = JournalClient(Native(), store, project_state)
    await client.action("buy", "game-1:1", "receipt-handoff")
    result = await client.history(view="handoff", include_states=True)
    assert result["current_state_required"]
    assert "state_token" not in json.dumps(result)
    assert result["historical_observation"]["run"]["dollars"] == 10


def test_cursor_pagination_has_no_duplicates_and_remains_scope_bound(store):
    binding = store.bind(Native().context)
    for i in range(8):
        store.event(binding, "native_test", {"number": i})
    numbers, cursor = [], None
    while True:
        result = store.read(binding, limit=3, cursor=cursor)
        numbers += [row["number"] for row in result["history"]]
        cursor = result["next_cursor"]
        if cursor is None:
            break
    assert numbers == list(reversed(range(8)))


def test_run_list_paginates_separate_segments_without_merging(store):
    context = Native().context
    for epoch in range(8):
        binding = store.bind({**context, "run_epoch": epoch})
    refs, cursor = [], None
    while True:
        result = store.read(binding, view="runs", limit=3, cursor=cursor)
        refs += [row["run_ref"] for row in result["runs"]]
        cursor = result["next_cursor"]
        if not cursor:
            break
    assert len(refs) == len(set(refs)) == 8
    with pytest.raises(ValueError, match="invalid_cursor"):
        store.read(binding, cursor="9999999999999999999")


async def test_start_run_attaches_result_to_new_segment(store):
    client = JournalClient(Native(), store, project_state)
    before = await client.request("GET", "/state")
    result = await client.action("start_run", "game-1:1", "receipt-start")
    assert result["state"]["history"]["run_ref"] != before["history"]["run_ref"]
    handoff = await client.history(view="handoff")
    assert handoff["run_origin"] == "new_run" and handoff["previous_segment"]
    assert handoff["historical_observation"]["screen"] == "BLIND_SELECT"


def test_resume_does_not_merge_saved_timelines_by_similar_visible_state(store):
    one = store.bind(Native().context)
    native = Native(instance="another-process")
    native.context.update(run_origin="resume_unverified", run_epoch=1)
    two = store.bind(native.context)
    assert one["run_ref"] != two["run_ref"]
    result = store.read(two, view="handoff")
    assert result["previous_segment"] == one["run_ref"] and "not_proof" in result["continuity"]


async def test_journal_failure_degrades_explicitly_without_extra_post(store, monkeypatch):
    def fail(*_):
        raise sqlite3.OperationalError("private local file details")
    monkeypatch.setattr(store, "prepare", fail)
    native = Native(); client = JournalClient(native, store, project_state)
    result = await client.action("buy", "game-1:1", "receipt-degraded")
    assert not result["journal_persisted"] and len(native.posts) == 1
    assert "private local file details" not in json.dumps(result)


async def test_failed_receipt_write_never_claims_result_was_persisted(store, monkeypatch):
    def fail(*_, **__):
        raise sqlite3.OperationalError("private database details")
    monkeypatch.setattr(store, "result", fail)
    native = Native(); client = JournalClient(native, store, project_state)
    result = await client.action("buy", "game-1:1", "receipt-result-io-failure")
    assert result["status"] == "completed" and not result["journal_persisted"]
    assert not result["state"]["history"]["persisted"] and len(native.posts) == 1


def test_missing_platform_identity_keeps_sessions_separate(store):
    one = store.bind({**Native().context, "account": "0ULL"})
    two = store.bind({**Native(instance="game-2").context, "account": "0"})
    assert one["scope"] != two["scope"]
    assert one["confidence"] == two["confidence"] == "unidentified_session"


def test_future_database_version_is_preserved(tmp_path):
    path = tmp_path / "future.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=99")
    with pytest.raises(ValueError, match="preserved"):
        HistoryStore(path, key=b"t" * 32)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 99


def test_two_clients_share_request_tombstone(store):
    other = HistoryStore(store.path)
    try:
        binding = store.bind(Native().context)
        payload = {"action": "buy", "request_id": "receipt-concurrent", "state_token": "i:1"}
        assert store.prepare(binding, payload["request_id"], payload) is None
        assert other.prepare(binding, payload["request_id"], payload)["phase"] == "prepared"
        with pytest.raises(ValueError):
            other.prepare(binding, payload["request_id"], {**payload, "action": "sell"})
        assert len(store.read(binding)["history"]) == 1
    finally:
        other.close()


async def test_offline_handoff_uses_only_the_active_account_last_observed_profile(store, monkeypatch):
    import balatro_mcp.history_client as module
    native = Native(account="42"); client = JournalClient(native, store, project_state)
    await client.request("GET", "/state")
    native.offline = True
    monkeypatch.setattr(module, "active_account", lambda: "42")
    result = await client.history(view="handoff")
    assert result["scope_confidence"] == "last_observed_profile"
    monkeypatch.setattr(module, "active_account", lambda: "43")
    assert not (await client.history(view="handoff"))["available"]


async def test_missing_native_context_prevents_dispatch(store):
    native = Native(); native.offline = True
    client = JournalClient(native, store, project_state)
    with pytest.raises(ToolError, match="no action was sent"):
        await client.action("buy", "game-1:1", "receipt-no-context")
    assert not native.posts


def test_scope_normalization_does_not_expose_platform_numbers():
    assert account_identity(str(2**40 + 42) + "ULL") == "42"


async def test_persistent_history_is_available_through_existing_mcp_tool(store):
    server = create_server(Native(), history=store)
    result = await call(server, "get_action_history", {"view": "handoff"})
    assert result["structuredContent"]["persisted"]
    assert len(await server.list_tools()) == 20
