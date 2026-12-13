import asyncio
import json

import httpx
import pytest
from mcp.server.fastmcp.exceptions import ToolError

from balatro_mcp.client import GameClient
from balatro_mcp.server import LocalAuth, create_server

TOKEN = "test-only-" + "x" * 32


def make_client(handler):
    return GameClient("http://127.0.0.1:18081", TOKEN, transport=httpx.MockTransport(handler))


def test_client_refuses_nonlocal_upstream():
    for url in ("http://example.com", "http://127.0.0.1@evil.example", "https://127.0.0.1", "http://127.0.0.1/private"):
        with pytest.raises(ValueError):
            GameClient(url, TOKEN)


async def test_write_connection_failure_is_sent_once_and_reports_receipt_id():
    calls = []
    def handler(request):
        calls.append(request)
        raise httpx.ReadError("private connection details")
    with pytest.raises(ToolError) as error:
        await make_client(handler).action("buy", "instance:1", "request-0001", area="shop_jokers", index=1)
    assert len(calls) == 1
    assert "request-0001" in str(error.value)
    assert "private connection details" not in str(error.value)


async def test_repeated_cancellation_retains_action_lock_until_worker_exits():
    release = asyncio.Event()
    entered = asyncio.Event()
    calls = []
    async def handler(request):
        calls.append(request)
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"ok": True, "data": {"status": "accepted"}})
    client = make_client(handler)
    first = asyncio.create_task(client.action("buy", "i:1", "request-0001"))
    await entered.wait()
    first.cancel()
    await asyncio.sleep(0)
    first.cancel()
    second = asyncio.create_task(client.action("buy", "i:2", "request-0002"))
    await asyncio.sleep(0.01)
    assert len(calls) == 1
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert len(calls) == 2


async def test_tool_metadata_and_strict_schemas():
    server = create_server(make_client(lambda _: httpx.Response(200, json={"ok": True, "data": {}})))
    tools = await server.list_tools()
    names = {tool.name for tool in tools}
    assert len(tools) == 20
    assert {"resume_run", "advance_tutorial", "sort_hand", "select_hand", "manage_run"} <= names
    assert not names.intersection({"act", "get_raw_game_state", "continue_run", "end_turn"})
    for tool in tools:
        assert tool.inputSchema["type"] == "object"
        assert tool.inputSchema["additionalProperties"] is False
        assert tool.annotations is not None
        if not tool.annotations.readOnlyHint:
            assert {"state_token", "request_id"} <= set(tool.inputSchema["required"])
            assert tool.annotations.idempotentHint


async def test_authenticated_stateless_http_lifecycle_errors_and_tool_call():
    client = make_client(lambda _: httpx.Response(200, json={"ok": True, "data": {"service": "balatro-mcp"}}))
    server = create_server(client)
    inner = server.streamable_http_app()
    app = LocalAuth(inner, TOKEN, 18082)
    async with inner.router.lifespan_context(inner):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:18082") as http:
            assert (await http.get("/health")).status_code == 200
            assert (await http.post("/mcp", json={})).status_code == 401
            headers = {"Authorization": "Bearer " + TOKEN, "Accept": "application/json, text/event-stream"}
            assert (await http.post("/mcp", headers={**headers, "Origin": "https://evil.example"}, json={})).status_code == 403
            assert (await http.post("/mcp", headers={**headers, "Host": "evil.example"}, json={})).status_code == 403
            assert (await http.get("/other", headers=headers)).status_code == 404
            init = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}})
            assert init.status_code == 200
            assert "protocolVersion" in init.json()["result"]
            headers["MCP-Protocol-Version"] = init.json()["result"]["protocolVersion"]
            notification = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            assert notification.status_code == 202
            listed = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            assert len(listed.json()["result"]["tools"]) == 20
            call = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {}}})
            assert call.json()["result"]["structuredContent"]["connected"] is True
            bad = await http.post("/mcp", headers={**headers, "Content-Type": "application/json"}, content="{")
            assert bad.status_code == 400
            unknown = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "missing", "arguments": {}}})
            assert unknown.json()["result"]["isError"]
            extra = await http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "status", "arguments": {"unexpected": True}}})
            assert extra.json()["result"]["isError"]
            huge = await http.post("/mcp", headers={**headers, "Content-Type": "application/json"}, content=" " * (256 * 1024 + 1))
            assert huge.status_code == 413
