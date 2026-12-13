"""Suppress repeated foreground notices; explicit history remains an archive."""
from __future__ import annotations

import copy
import sqlite3

from mcp.server.fastmcp.exceptions import ToolError

from .history_client import JournalClient


class NotificationDelivery:
    def __init__(self, client, store=None):
        self.client, self.store = client, store
        self.memory: dict[tuple, dict[int, dict]] = {}
        self.delivered: dict[tuple, set[int]] = {}

    async def present(self, source: dict, output: dict, limit: int = 3) -> dict:
        raw = source.get("state", source)
        shown = output.get("state", output)
        # Section-only reads and include_state=false do not display notices and
        # must not advance delivery. Historical queries never call this method.
        target = shown if "notifications" in shown else shown.get("achievements", {})
        if "notifications" not in target:
            return output
        entries = raw.get("notifications", raw.get("achievements", {}).get("notifications", []))
        entries = [{"sequence": entry["sequence"], "text": entry["text"], "source": "native_notification"}
            for entry in entries if isinstance(entry, dict) and type(entry.get("sequence")) is int
            and entry["sequence"] > 0 and isinstance(entry.get("text"), str)]
        binding = None
        persisted = False
        try:
            if self.store:
                binding = self.store.notification_binding(raw.get("history", {}).get("run_ref"))
            if not binding and isinstance(self.client, JournalClient) and entries:
                binding = await self.client.binding()
            instance = raw.get("instance_id")
            if binding and instance and binding["instance"] != instance:
                binding = None
            if binding and binding.get("scope") and binding.get("instance"):
                notices, pending = self.store.deliver_notifications(binding, entries, limit)
                persisted = True
            else:
                notices, pending = await self.ephemeral(raw, entries, binding, limit)
        except (OSError, sqlite3.Error, ValueError, ToolError):
            notices, pending = await self.ephemeral(raw, entries, binding, limit)
        result = copy.deepcopy(output)
        state = result.get("state", result)
        selected = state if "notifications" in state else state["achievements"]
        selected["notifications"] = notices
        if "notifications" in state and "achievements" in state:
            state["achievements"]["notifications"] = []
        if notices or pending:
            selected["notification_delivery"] = {"mode": "new_only", "persisted": persisted, "pending": pending,
                "history_tool": "get_action_history" if persisted else None}
        return result

    async def ephemeral(self, raw, entries, binding, limit):
        instance = raw.get("instance_id") or (binding or {}).get("instance")
        if not instance and entries:
            try:
                instance = (await self.client.request("GET", "/context")).get("instance_id")
            except ToolError:
                pass
        if not instance:
            # An unknown identity cannot safely share a deduplication cursor
            # with another game. Do not silently drop notices in this case.
            return entries[:limit], max(0, len(entries) - limit)
        key = ((binding or {}).get("scope"), instance)
        inbox, delivered = self.memory.setdefault(key, {}), self.delivered.setdefault(key, set())
        inbox.update({entry["sequence"]: entry for entry in entries})
        numbers = sorted(number for number in inbox if number not in delivered)
        chosen = numbers[:limit]
        delivered.update(chosen)
        return [inbox[number] for number in chosen], len(numbers) - len(chosen)
