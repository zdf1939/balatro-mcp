from __future__ import annotations

import asyncio
import json
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp.server.fastmcp.exceptions import ToolError


# One foreground call shares a deadline across dispatch, context and receipt
# reads. ContextVar keeps concurrent tools from shortening one another's calls.
REQUEST_DEADLINE: ContextVar[float | None] = ContextVar("balatro_request_deadline", default=None)


class GameReply(dict):
    """Private loopback attribution, deliberately absent from mapping/JSON keys."""
    def __init__(self, data: dict, context: dict | None = None):
        super().__init__(data)
        self.context = context


class GameClient:
    """Loopback-only client. Writes are sent once; the Mod owns their receipts."""

    def __init__(self, base_url: str, token: str, *, transport: httpx.AsyncBaseTransport | None = None):
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ValueError("Game API must be a plain 127.0.0.1 HTTP origin")
        if len(token) < 32 or any(c.isspace() for c in token):
            raise ValueError("Invalid local API token")
        self.base_url, self.token, self.transport = base_url.rstrip("/"), token, transport
        self._action_lock = asyncio.Lock()
        self._http: httpx.AsyncClient | None = None

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                      *, view: str | None = None, section: str = "all") -> dict[str, Any]:
        budget = 8.0
        deadline = REQUEST_DEADLINE.get()
        if deadline is not None:
            budget = max(0, min(budget, deadline - asyncio.get_running_loop().time()))
        try:
            if budget <= 0:
                raise TimeoutError
            if self._http is None:
                self._http = httpx.AsyncClient(trust_env=False, transport=self.transport,
                    timeout=httpx.Timeout(8.0), limits=httpx.Limits(max_connections=4, max_keepalive_connections=2, keepalive_expiry=2.0))
            headers = {"Authorization": "Bearer " + self.token, "Accept": "application/json",
                "X-Balatro-View": view or ("receipt" if method == "POST" else "compact"),
                "X-Balatro-Section": section, "X-Balatro-Context": "bundled"}
            async with asyncio.timeout(budget):
                response = await self._http.request(method, self.base_url + path, json=payload, headers=headers)
        except (httpx.HTTPError, TimeoutError):
            detail = {"code": "outcome_unknown" if method == "POST" else "game_unreachable",
                "message": "The local game did not return a response.", "retryable": method != "POST"}
            if payload:
                detail["request_id"] = payload["request_id"]
                detail["next_step"] = "Query get_action_result with this ID. Never resend with a new ID."
            raise ToolError(json.dumps(detail)) from None
        try:
            envelope = response.json()
        except ValueError:
            raise ToolError(json.dumps({"code": "invalid_game_response", "request_id": (payload or {}).get("request_id"),
                "next_step": "For a write, query its receipt before another action."})) from None
        if not isinstance(envelope, dict) or not envelope.get("ok") or response.is_error:
            error = envelope.get("error", {}) if isinstance(envelope, dict) else {}
            # Only fixed protocol fields cross the bridge; raw URLs and tracebacks stay local.
            raise ToolError(json.dumps({"code": error.get("code", "game_error"),
                "message": error.get("message", "Game request failed"), "retryable": False,
                "request_rejected": method == "POST" and response.status_code in (400, 401, 403, 404, 405, 409, 413),
                "request_id": (payload or {}).get("request_id")}))
        data = envelope.get("data")
        if not isinstance(data, dict):
            raise ToolError(json.dumps({"code": "invalid_game_response", "request_id": (payload or {}).get("request_id")}))
        context = data.pop("_context", None)
        return GameReply(data, context if isinstance(context, dict) else None)

    async def snapshot(self, detail: str = "compact", section: str = "all") -> dict[str, Any]:
        return await self.request("GET", "/state", view=detail, section=section)

    async def action(self, action: str, state_token: str, request_id: str, **params: Any) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id):
            raise ToolError("request_id must contain 8-80 letters, digits, hyphens or underscores")
        if not state_token or len(state_token) > 160:
            raise ToolError("Use the state_token from the latest game snapshot")
        payload = {"action": action, "state_token": state_token, "request_id": request_id,
            **{k: v for k, v in params.items() if v is not None}}
        async with self._action_lock:
            worker = asyncio.create_task(self.request("POST", "/action", payload))
            cancelled = False
            while True:
                try:
                    result = await asyncio.shield(worker)
                    break
                except asyncio.CancelledError:
                    cancelled = True
                    if worker.done():
                        if not worker.cancelled():
                            worker.exception()
                        raise
                except Exception:
                    if cancelled:
                        raise asyncio.CancelledError from None
                    raise
            if cancelled:
                raise asyncio.CancelledError
            return result

    async def result(self, request_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id):
            raise ToolError("Invalid request ID")
        return await self.request("GET", "/action-result/" + request_id)

    async def poll(self, request_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id):
            raise ToolError("Invalid request ID")
        return await self.request("GET", "/action-result/" + request_id, view="receipt")


def private_token(path: Path) -> str:
    token = path.read_text(encoding="utf-8").strip()
    if len(token) < 32 or any(c.isspace() for c in token):
        raise ValueError("Run the local installer to provision private authentication")
    return token
