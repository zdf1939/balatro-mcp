"""Durable observation and receipt adapter; it never retries a POST."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any, Callable

from mcp.server.fastmcp.exceptions import ToolError

from .client import GameClient, REQUEST_DEADLINE
from .history import HistoryStore, active_account


class JournalClient:
    def __init__(self, client: GameClient, store: HistoryStore, project: Callable):
        self.client, self.store, self.project = client, store, project
        self._write_lock = asyncio.Lock()
        self._reconcile_after: dict[tuple, float] = {}

    async def binding(self, *, live: bool = False, context: dict | None = None) -> dict | None:
        if context is None:
            try:
                context = await self.client.request("GET", "/context")
            except ToolError:
                if live:
                    raise ToolError("A matching running Mod is required before dispatch; no action was sent.") from None
                try:
                    return self.store.offline(active_account())
                except (sqlite3.Error, OSError):
                    return None
        if not isinstance(context, dict) or not isinstance(context.get("instance_id"), str) or not context["instance_id"]:
            if live:
                raise ToolError("A valid running Mod context is required; no action was sent.")
            return None
        try:
            return self.store.bind(context)
        except (sqlite3.Error, OSError):
            return {"scope": None, "run_ref": None, "instance": context["instance_id"], "confidence": "unavailable"}

    def observed(self, binding: dict | None, state: dict) -> dict:
        if not binding or not binding.get("scope"):
            state["history"] = {"available": False, "reason": "account_profile_context_unavailable"}
            return state
        try:
            self.store.observe(binding, self.project(state))
            state["history"] = self.store.hint(binding)
        except (sqlite3.Error, OSError, ValueError):
            state["history"] = {"available": False, "persisted": False, "reason": "local_history_unavailable"}
        return state

    async def request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if method == "GET" and path == "/state":
            return await self.snapshot()
        return await self.client.request(method, path, payload)

    async def snapshot(self, detail: str = "compact", section: str = "all") -> dict:
        native = getattr(self.client, "snapshot", None)
        data = await native(detail, section) if native else await self.client.request("GET", "/state")
        # A section is not a complete handoff snapshot and must not replace one.
        if section != "all":
            return data
        try:
            binding = await self.binding(context=getattr(data, "context", None))
            if binding and data.get("instance_id") and binding["instance"] != data["instance_id"]:
                binding = None
            if binding and binding.get("scope"):
                pending_id = (data.get("pending_action") or {}).get("request_id")
                await self.reconcile(binding, limit=3, exclude=pending_id)
        except (sqlite3.Error, OSError, ValueError):
            binding = None
        return self.observed(binding, data)

    async def reconcile(self, binding: dict, *, limit: int = 10, exclude: str | None = None) -> None:
        deadline = asyncio.get_running_loop().time()+(.75 if limit <= 3 else 2.0)
        outer = REQUEST_DEADLINE.get()
        if outer is not None:
            deadline = min(deadline, outer)
        remaining = deadline-asyncio.get_running_loop().time()
        if remaining <= 0:
            return
        token = REQUEST_DEADLINE.set(deadline)
        try:
            async with asyncio.timeout(remaining):
                await self._reconcile(binding, limit=limit, exclude=exclude)
        except TimeoutError:
            pass
        finally:
            REQUEST_DEADLINE.reset(token)

    async def _reconcile(self, binding: dict, *, limit: int, exclude: str | None) -> None:
        # Only the original process can resolve a native receipt. Historical
        # unknowns never consume this budget or trigger a replacement POST.
        for pending in self.store.pending(binding, current_only=True, limit=limit):
            identity = pending["request_id"]
            key = (binding["scope"], binding["instance"], identity)
            now = asyncio.get_running_loop().time()
            if identity == exclude or now < self._reconcile_after.get(key, 0):
                continue
            self._reconcile_after[key] = now+1
            if len(self._reconcile_after) > 256:
                self._reconcile_after.pop(next(iter(self._reconcile_after)))
            try:
                native = getattr(self.client, "poll", self.client.result)
                reply = await native(identity)
                await self.attach(binding, identity, reply, progress=True)
                if reply.get("status") == "completed":
                    self._reconcile_after.pop(key, None)
                else:
                    self._reconcile_after[key] = now+1
            except ToolError as error:
                try:
                    detail = json.loads(str(error))
                except (ValueError, TypeError):
                    detail = {}
                if isinstance(detail, dict) and detail.get("code") == "unknown_request":
                    self.record(binding, identity, error={"code": "unknown_request"})
                self._reconcile_after[key] = now+5
                continue
        while len(self._reconcile_after) > 256:
            self._reconcile_after.pop(next(iter(self._reconcile_after)))

    async def aclose(self) -> None:
        close = getattr(self.client, "aclose", None)
        if close:
            await close()

    def record(self, binding: dict, identity: str, result: dict | None = None, error: dict | None = None) -> bool:
        try:
            return self.store.result(binding, identity, self.project(result) if result else None, error)
        except (sqlite3.Error, OSError, ValueError):
            return False

    async def attach(self, binding: dict, identity: str, result: dict, *, progress: bool = False, context: dict | None = None) -> dict:
        current = await self.binding(context=context or getattr(result, "context", None))
        if current and current["scope"] == binding["scope"]:
            old = self.store.previous(binding, identity)
            # Only the operation that creates/resumes a run may move its own
            # in-flight intent into that new segment. Reading an older receipt
            # must never reassign it to the player's latest run.
            if current["run_ref"] != binding["run_ref"] and old and old["action"] in ("start_run", "resume_run") and old["phase"] not in ("completed", "rejected") and current["instance"] == binding.get("instance"):
                self.store.db.execute("UPDATE requests SET run_ref=? WHERE scope=? AND id=?", (current["run_ref"], binding["scope"], identity))
            recorded = {key: value for key, value in result.items() if key != "state"} if progress else result
            result["journal_persisted"] = self.record(current, identity, recorded)
            if not progress and result.get("state"):
                self.observed(current, result["state"])
        else:
            self.record(binding, identity, error={"code": "outcome_unknown", "message": "Account/profile context changed; attribution is unconfirmed."})
            result["journal_persisted"] = False
        return result

    async def historical(self, binding: dict, old: dict) -> dict:
        if old.get("error") and old["phase"] == "rejected":
            raise ToolError(old["error"])
        if old["phase"] == "completed" and old.get("reply"):
            result = json.loads(old["reply"])
            result.pop("state", None)
            result.update({"replayed": True, "historical_receipt": True, "journal_persisted": True})
        else:
            if binding.get("instance") == old["instance"]:
                try:
                    result = await self.client.result(old["id"])
                    return await self.attach(binding, old["id"], result)
                except ToolError:
                    pass
            result = {"request_id": old["id"], "action": old["action"], "status": "outcome_unknown", "phase": "uncertain",
                "historical_receipt": True, "next_step": "The original result is unconfirmed. Do not resend it or create a new-ID retry.",
                "persistence": {"confirmed": False, "boundary": "journal_is_not_a_game_save_acknowledgment"}}
        try:
            result["state"] = await self.request("GET", "/state")
        except ToolError:
            result["current_state_required"] = True
        return result

    async def action(self, action: str, state_token: str, request_id: str, **params: Any) -> dict:
        async with self._write_lock:
            binding = await self.binding(live=True)
            assert binding is not None
            payload = {"action": action, "state_token": state_token, "request_id": request_id,
                **{key: value for key, value in params.items() if value is not None}}
            durable = True
            try:
                old = self.store.prepare(binding, request_id, payload)
                if old:
                    return await self.historical(binding, old)
                self.store.sent(binding, request_id)
            except ValueError as error:
                if str(error) == "request_id_conflict":
                    raise ToolError(json.dumps({"code": "request_id_conflict", "message": "Use one ID for one immutable request."})) from None
                durable = False
            except (sqlite3.Error, OSError):
                durable = False
            try:
                result = await self.client.action(action, state_token, request_id, **params)
            except ToolError as error:
                try:
                    detail = json.loads(str(error))
                except (ValueError, TypeError):
                    detail = {"code": "outcome_unknown", "message": "The original result is not confirmed."}
                if not isinstance(detail, dict):
                    detail = {"code": "outcome_unknown", "message": "The original result is not confirmed."}
                if durable:
                    self.record(binding, request_id, error=detail)
                raise
            except asyncio.CancelledError:
                if durable:
                    self.record(binding, request_id, error={"code": "outcome_unknown", "message": "Request cancelled; query the original ID."})
                raise
            if durable:
                try:
                    await self.attach(binding, request_id, result)
                    durable = result.get("journal_persisted", False)
                except (sqlite3.Error, OSError, ValueError):
                    durable = False
            if not durable and result.get("state"):
                result["state"]["history"] = {"available": False, "persisted": False, "reason": "local_history_unavailable"}
            result["journal_persisted"] = durable
            return result

    async def result(self, request_id: str) -> dict:
        binding = await self.binding()
        if binding and binding.get("scope"):
            old = self.store.previous(binding, request_id)
            if old:
                if binding.get("instance") == old["instance"] and old["phase"] != "rejected":
                    try:
                        result = await self.client.result(request_id)
                        # Archived native tombstones can omit previously captured
                        # feedback; retain it, always replacing historical state.
                        previous = json.loads(old["reply"]) if old.get("reply") else {}
                        previous.pop("state", None)
                        return await self.attach(binding, request_id, {**previous, **result}, context=getattr(result, "context", None))
                    except ToolError:
                        pass
                return await self.historical(binding, old)
        result = await self.client.result(request_id)
        if binding and result.get("state"):
            self.observed(binding, result["state"])
        return result

    async def poll(self, request_id: str) -> dict:
        binding = await self.binding()
        old = self.store.previous(binding, request_id) if binding and binding.get("scope") else None
        if old and old["phase"] == "rejected" and old.get("error"):
            raise ToolError(old["error"])
        if old and old["phase"] == "completed" and old.get("reply"):
            result = json.loads(old["reply"])
            result.pop("state", None)
            result.update(historical_receipt=True, replayed=True, journal_persisted=True, current_state_required=True)
            return result
        if old and binding.get("instance") != old["instance"]:
            return {"request_id": request_id, "action": old["action"], "status": "outcome_unknown", "phase": "uncertain",
                "historical_receipt": True, "current_state_required": True,
                "next_step": "The original game process is unavailable. Never resend this write."}
        native = getattr(self.client, "poll", self.client.result)
        result = await native(request_id)
        if old:
            await self.attach(binding, request_id, result, progress=True)
        return result

    async def history(self, **params) -> dict:
        binding = await self.binding()
        if not binding or not binding.get("scope"):
            return {"available": False, "reason": "account_profile_context_unavailable",
                "next_step": "Open the game in the intended account/profile; no other account history is returned."}
        # Reconcile unresolved receipts read-only, using only the same game
        # instance. A cold game cannot prove an old write was never executed.
        await self.reconcile(binding)
        try:
            state = await self.client.request("GET", "/state")
            self.observed(binding, state)
        except ToolError:
            pass
        try:
            return self.store.read(binding, **params)
        except ValueError as error:
            raise ToolError(str(error)) from None
