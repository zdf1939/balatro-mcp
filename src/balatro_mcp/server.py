from __future__ import annotations

import argparse
import asyncio
import hmac
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field
from starlette.responses import JSONResponse

from .client import GameClient, REQUEST_DEADLINE, private_token
from .history import HistoryStore
from .history_client import JournalClient
from .notifications import NotificationDelivery

ROOT = Path(__file__).resolve().parents[2]
STATE = Annotated[str, Field(min_length=1, max_length=160, description="state_token from the latest get_game_state; invalid after game changes")]
REQUEST = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,80}$", description="Unique ID per intended action. Reuse unchanged when checking an uncertain result; never invent a replacement ID for a retry.")]
INDEX = Annotated[int, Field(ge=1)]
COLLECTION = Literal["overview", "jokers", "consumables", "tarots", "planets", "spectrals", "vouchers", "boosters", "enhancements", "editions", "seals", "decks", "tags", "blinds"]
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)
CONTROL = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)
INSTRUCTIONS = """Use get_game_state or the latest completed receipt's state before deciding. Indices are 1-based and snapshot-specific. Every write needs that state_token and a unique request_id. Writes automatically wait up to fifteen seconds, including dispatch, for native completion using lightweight GET-only progress checks, then return one fresh state. status=accepted means the wait ended before completion; phase distinguishes accepted/executing/completed/uncertain. Only if still pending, use get_action_result with the SAME ID and optional wait_seconds (0-10). include_state=false omits the returned snapshot. current_state_required means read fresh state before the next action. Lost responses or outcome_unknown must never cause a new-ID retry. stale_state means reobserve and decide. Persistent request guards survive service/game restarts when local history is available. On first handoff read get_action_history(view=handoff), then fresh game state. History is scoped to the active account/profile, contains observed facts only, and old segments are not proof of the same saved timeline. pending_request_count refers to this game process only; historical_unconfirmed_count is separate, and handoff lists old records with their last_known_phase, never as current execution. Never use historical tokens or treat a missing receipt as nonexecution; check history.available/journal_persisted for recording failures. Completion confirms the observed action, not durable save persistence.
Default state is concise and scene-specific. blind.choices[].skip_reward contains the native rendered skip-tag name, resolved description and secondary tooltips, including native dynamic amounts/Orbital hand names, when blind selection or the run-info overlay shows that reward. No reward is simulated or granted by reading. Read section=deck, hand_levels, run_setup or economy when needed; detail=full returns all permitted observations. Full never exposes raw ability tables, stable card IDs, hidden identities or internal counters. Face-down cards stay opaque. Public deck pools, earlier observations and native sorting movements may be used to deduce identities, even uniquely; distinguish deductions from observations. Rankless/suitless cards do not reveal their internal base. Public deck statistics follow native View Deck; no draw order, separate inferred discard distribution, score forecast, copy target or strategy recommendation is supplied.
Action candidates contain tool, arguments and status=ready/needs_selection/blocked. needs_selection means choose valid indices (directly in play_hand/discard/manage_card, or use select_hand to inspect native feedback); it does not guarantee a usable target exists. Selection preview and warning come from the actual native UI, not a full scoring simulation. Completed play receipts include score_report from the actual hand-score display, total score, and observed native messages/shatter animations. Effect coverage is partial: an absent event never proves no trigger. Default last_score_report is a brief summary; full state or the receipt has captured events. A native unscored-hand warning does not forbid playing. sort_hand uses native value/suit sorting; reorder_cards applies a full permutation. Death depends on physical left/right positions, not the parameter order. Native forced selection, pinned and eternal rules apply.
manage_shop supports buy_and_use using the native immediate-use path. Native rules also allow selling owned cards while a pack is open and blind-selling face-down Jokers. manage_run opens native information pages and closes any overlay native Escape allows; forced no_esc menus remain blocked. Use operation=collection with a category, then collection_page with a page number to browse the real native collection. Read section=collection for its current page, or section=achievements for platform-confirmed/cached achievement statuses; unknown is not unearned. Hidden collection entries and achievements keep native masking. manage_run statistics/usage/challenge_progress opens native progress pages; usage accepts jokers/consumables/tarots/planets/spectrals/vouchers, progress_page changes challenge pages, and section=progress reads the current page. Notifications contain observed native alerts only. Ordinary responses return previously undelivered notices (up to three, or twenty in full state); completed delivery is shared by this account/profile and game instance. Internal polling and responses without notifications do not consume them. Explicit get_action_history retains archived notification events, including notices from a lost response; delivery is not proof of client acknowledgment. Check notification_delivery.persisted for ephemeral fallback. return_to_menu uses the native pause/result menu and can leave an active run. start_run creates a NEW run; resume_run loads the active profile save. Select unlocked deck/stake/challenge from run_setup. Incompatible saves are not silently replaced. advance_tutorial clicks the native Next button once. No arbitrary code, console, filesystem or network execution is exposed."""


def project_state(value: dict[str, Any], detail: str = "compact", section: str = "all") -> dict[str, Any]:
    """Project an already visibility-filtered Mod snapshot without changing its token."""
    def compact(item):
        if isinstance(item, list):
            return [compact(child) for child in item]
        if isinstance(item, dict):
            result = {key: compact(child) for key, child in item.items()
                if not (key == "description_template" and item.get("description_status") == "native_resolved")
                and not (key in ("name_parsed", "text_parsed", "unlock_parsed") and ("text" in item or "name" in item))
                and not (key in ("eternal", "perishable", "rental") and child is False)}
            if "index" in result and "set" in result and not result.get("hidden"):
                for key in ("blocked_operations", "tooltip_info", "badges", "stickers"):
                    if not result.get(key):
                        result.pop(key, None)
                if result.get("description_status") == "native_resolved":
                    result.pop("description_status")
                if result.get("effect_status") == "active":
                    result.pop("effect_status")
            return result
        return item
    result = compact(value)
    state = result.get("state", result)
    if "screen" in state:
        if state.get("state_version", 7) != 7:
            raise ToolError("Mod visibility contract is outdated; install the matching Mod and restart the game before reading or acting.")
        if detail == "full" and section == "all":
            return value
        if section != "all":
            selected = {key: state[key] for key in ("screen", "state_token", "state_version", "mod_version", "busy", "pending_action") if key in state}
            selected[section] = state.get(section)
            return selected
        screen = state["screen"]
        phase = {"MENU": {"start_run", "resume_run"},
            "SHOP": {"buy", "buy_use", "end_shop", "reroll_shop"},
            "SELECTING_HAND": {"play_hand", "discard", "select_cards", "sort_hand", "reorder_cards"},
            "BLIND_SELECT": {"select_blind", "skip_blind", "reroll_boss", "reorder_cards"},
            "ROUND_EVAL": {"cash_out"}}.get(screen, set())
        is_pack = screen.endswith("_PACK") or screen == "SMODS_BOOSTER_OPENED"
        if is_pack:
            phase |= {"skip_booster", "select_cards", "sort_hand", "reorder_cards"}
        actions = []
        for action in state.get("actions", []):
            name, args = action.get("name"), action.get("tool_arguments", {})
            area = args.get("area")
            relevant = action.get("enabled") or name in phase or (name == "return_to_menu" and screen != "MENU")
            if name in ("sell", "use"):
                relevant = screen != "MENU" and (area != "pack" or is_pack)
            if state.get("readiness", {}).get("overlay_menu"):
                relevant = name in ("close_overlay", "return_to_menu", "continue_endless", "open_collection", "collection_page", "open_statistics", "open_usage", "open_challenge_progress", "progress_page")
            if state.get("busy"):
                relevant = False
            if not relevant:
                continue
            needs_selection = action.get("selection_status") or (action.get("enabled") and action.get("current_selection_allowed") is False)
            item = {"tool": action.get("tool"), "arguments": args,
                "status": "needs_selection" if needs_selection else "ready" if action.get("enabled") else "blocked"}
            if item["status"] == "blocked" and action.get("reason"):
                item["reason"] = action["reason"]
            if (action.get("target_selection") or {}).get("required"):
                item["selection"] = action["target_selection"]
            actions.append(item)
        state["actions"] = actions
        if "last_score_report" in state:
            report = state["last_score_report"]
            state["last_score_report"] = {key: report[key] for key in ("request_id", "hand_score", "total_score", "hand_name", "status", "coverage", "omitted_events") if key in report}
            state["last_score_report"]["event_count"] = len(report.get("events", []))
        if "notifications" in state:
            state["notifications"] = state["notifications"][-3:]
        for key in ("available_actions", "timestamp", "revision", "instance_id", "stage", "hand_levels", "readiness"):
            state.pop(key, None)
        if "deck" in state:
            state["deck"] = {key: state["deck"][key] for key in ("remaining_count", "discard_count", "total_count") if key in state["deck"]}
        if screen != "SHOP":
            state.pop("shop", None)
        if not is_pack:
            state.pop("pack", None)
        if screen == "MENU":
            for key in ("run", "hand", "jokers", "consumeables", "blind", "deck", "economy", "vouchers", "tags"):
                state.pop(key, None)
            setup = state.get("run_setup")
            if setup:
                state["run_setup"] = {"decks": [{"key": deck["key"], "name": deck.get("name"), "unlocked": deck.get("unlocked"),
                    "unlocked_stakes": [stake["index"] for stake in deck.get("stakes", []) if stake.get("unlocked")]} for deck in setup.get("decks", [])],
                    "challenges": [{key: challenge[key] for key in ("id", "name", "unlocked") if key in challenge} for challenge in setup.get("challenges", [])]}
        state["detail"] = "compact"
    return result


def create_server(client: GameClient, port: int = 18082, *, settle_seconds: float = 15.0, history: HistoryStore | None = None) -> FastMCP:
    if history is not None:
        client = JournalClient(client, history, project_state)
    notifications = NotificationDelivery(client, history)
    @asynccontextmanager
    async def lifespan(_):
        try:
            yield {}
        finally:
            close = getattr(client, "aclose", None)
            if close:
                await close()
    mcp = FastMCP("Balatro MCP", instructions=INSTRUCTIONS, host="127.0.0.1", port=port,
        stateless_http=True, json_response=True, lifespan=lifespan,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=[f"127.0.0.1:{port}", f"localhost:{port}"],
            allowed_origins=[f"http://127.0.0.1:{port}", f"http://localhost:{port}"]))

    async def snapshot(detail="compact", section="all"):
        native = getattr(client, "snapshot", None)
        return await native(detail, section) if native else await client.request("GET", "/state")

    async def wait_result(result, request_id, deadline, *, hydrate=True):
        attempts = 0
        while result.get("status") == "accepted" and asyncio.get_running_loop().time() < deadline:
            remaining = deadline-asyncio.get_running_loop().time()
            await asyncio.sleep(min(0.12 if attempts < 3 else 0.3, remaining))
            if asyncio.get_running_loop().time() >= deadline:
                break
            try:
                async with asyncio.timeout(deadline-asyncio.get_running_loop().time()):
                    result = await getattr(client, "poll", client.result)(request_id)
                attempts += 1
            except ToolError:
                result["next_step"] = "Receipt polling failed; query this same request_id. Never resend the write."
                break
            except TimeoutError:
                break
        # Progress replies do not build state. Obtain a fresh decision snapshot
        # once, within the same deadline, never reuse an earlier accepted state.
        if hydrate and "state" not in result and asyncio.get_running_loop().time() < deadline:
            try:
                async with asyncio.timeout(deadline-asyncio.get_running_loop().time()):
                    result = await client.result(request_id)
            except (ToolError, TimeoutError):
                result["current_state_required"] = True
        if result.get("status") == "completed" and "state" not in result:
            result["current_state_required"] = True
        if result.get("status") == "accepted":
            result["wait_timed_out"] = asyncio.get_running_loop().time() >= deadline
            result.setdefault("next_step", "Query get_action_result with this SAME request_id; never resend the write.")
        return result

    async def act(action: str, state_token: str, request_id: str, **params: Any) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + max(0, settle_seconds)
        token = REQUEST_DEADLINE.set(deadline if settle_seconds > 0 else None)
        try:
            result = await client.action(action, state_token, request_id, **params)
            if settle_seconds > 0:
                result = await wait_result(result, request_id, deadline)
            return await notifications.present(result, project_state(result))
        finally:
            REQUEST_DEADLINE.reset(token)

    @mcp.tool(annotations=READ)
    async def status() -> dict[str, Any]:
        """Check the authenticated local Mod connection; unavailable means unknown game state."""
        contract = {"version": "0.6.2", "state_version": 7, "tools": sorted(mcp._tool_manager._tools),
            "automatic_wait_seconds": settle_seconds,
            "host_sync_check": "Compare with the tools and schemas callable in your host; connection health alone is insufficient."}
        try:
            return {"connected": True, "game": await client.request("GET", "/health"), "tool_contract": contract}
        except Exception:
            return {"connected": False, "game_state": "unknown", "tool_contract": contract,
                "next_step": "Start Balatro with the installed Mod; inspect local status if it stays unavailable."}

    @mcp.tool(annotations=READ)
    async def get_game_state(detail: Literal["compact", "full"] = "compact",
        section: Literal["all", "deck", "hand_levels", "run_setup", "economy", "collection", "achievements", "progress"] = "all") -> dict[str, Any]:
        """Read visible game state and local-history handoff hints. Notifications show only newly delivered native alerts; explicit action history retains past alerts. Sections read native deck/hand_levels/run_setup/economy information, the open collection/progress page, or achievements with confirmed/cached/unknown status. Completed hand feedback is in last_score_report (compact summary; full includes captured events). Reads never unlock items or expose hidden identities."""
        if section == "achievements":
            result = await client.request("GET", "/achievements")
            if result.get("state_version") != 7:
                raise ToolError("Install the matching Mod and restart the game before querying achievements.")
            return await notifications.present(result, result, 20 if detail == "full" else 3)
        raw = await snapshot(detail, section)
        return await notifications.present(raw, project_state(raw, detail, section), 20 if detail == "full" else 3)

    @mcp.tool(annotations=READ)
    async def get_available_actions() -> dict[str, Any]:
        """Read concrete action candidates and disabled reasons for the current selection."""
        state = project_state(await snapshot())
        return {key: state[key] for key in ("state_token", "actions", "pending_action", "busy", "history") if key in state}

    @mcp.tool(annotations=WRITE)
    async def start_run(state_token: STATE, request_id: REQUEST, seed: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9]{1,16}$")] = None,
        deck_key: str | None = None, stake: Annotated[int, Field(ge=1, le=8)] = 1, challenge_id: str | None = None) -> dict[str, Any]:
        """Start a NEW run from MENU using an unlocked deck/stake from run_setup. Optional challenge_id uses its own deck, White Stake and no seed. Replaces this profile's current run; does not resume."""
        return await act("start_run", state_token, request_id, stake=stake, seed=seed, deck_key=deck_key, challenge_id=challenge_id)

    @mcp.tool(annotations=WRITE)
    async def resume_run(state_token: STATE, request_id: REQUEST) -> dict[str, Any]:
        """Resume the active profile's saved run from MENU through the native save check/load path, including a cold save cache. A failed save check never starts a replacement run."""
        return await act("resume_run", state_token, request_id)

    @mcp.tool(annotations=CONTROL)
    async def advance_tutorial(state_token: STATE, request_id: REQUEST) -> dict[str, Any]:
        """Press the visible native tutorial Next button once. Does not skip the tutorial or change completion flags."""
        return await act("tutorial_next", state_token, request_id)

    @mcp.tool(annotations=CONTROL)
    async def select_hand(state_token: STATE, request_id: REQUEST,
        card_indices: Annotated[list[INDEX], Field(max_length=5)]) -> dict[str, Any]:
        """Select exactly these hand cards without playing or using anything; [] clears selection. Available during hands and packs with a hand. Returns native preview and target usability; previews involving hidden selected cards stay opaque."""
        return await act("select_cards", state_token, request_id, card_indices=card_indices)

    @mcp.tool(annotations=WRITE)
    async def manage_run(state_token: STATE, request_id: REQUEST,
        operation: Literal["reroll_boss", "continue_endless", "run_info", "deck_info", "hand_levels", "collection", "collection_page", "statistics", "usage", "challenge_progress", "progress_page", "close_overlay"],
        category: COLLECTION | None = None, page: INDEX | None = None) -> dict[str, Any]:
        """Use native Boss reroll/Endless/info pages. collection/category and collection_page/page browse the collection. statistics opens native records/completion, usage/category opens a card-usage tab, challenge_progress and progress_page/page browse completion. Read section=progress for that page. close_overlay follows Escape. Browsing keeps native viewed indicators; it never unlocks items or switches profiles."""
        if category is not None and operation not in ("collection", "usage"):
            raise ToolError("category applies only to collection or usage")
        if (page is not None) != (operation in ("collection_page", "progress_page")):
            raise ToolError("Page operations require page; other operations do not accept it")
        action = {"run_info": "open_run_info", "deck_info": "open_deck_info", "hand_levels": "open_hand_levels", "collection": "open_collection", "statistics": "open_statistics", "usage": "open_usage", "challenge_progress": "open_challenge_progress"}.get(operation, operation)
        params = {"category": category or ("overview" if operation == "collection" else "jokers")} if operation in ("collection", "usage") else {"page": page} if operation in ("collection_page", "progress_page") else {}
        return await act(action, state_token, request_id, **params)

    @mcp.tool(annotations=WRITE)
    async def choose_blind(state_token: STATE, request_id: REQUEST, choice: Literal["select", "skip"] = "select") -> dict[str, Any]:
        """Select or skip the CURRENT blind using its native UI. Boss blinds cannot be skipped."""
        return await act("select_blind" if choice == "select" else "skip_blind", state_token, request_id)

    @mcp.tool(annotations=WRITE)
    async def play_hand(state_token: STATE, request_id: REQUEST, card_indices: Annotated[list[INDEX], Field(min_length=1, max_length=5)]) -> dict[str, Any]:
        """Select and play one to five unique current hand indices."""
        return await act("play_hand", state_token, request_id, card_indices=card_indices)

    @mcp.tool(annotations=WRITE)
    async def discard(state_token: STATE, request_id: REQUEST, card_indices: Annotated[list[INDEX], Field(min_length=1, max_length=5)]) -> dict[str, Any]:
        """Discard one to five unique current hand indices when native rules allow it."""
        return await act("discard", state_token, request_id, card_indices=card_indices)

    @mcp.tool(annotations=WRITE)
    async def cash_out(state_token: STATE, request_id: REQUEST) -> dict[str, Any]:
        """Collect the resolved round reward using the current native cash-out button. Completed means SHOP is ready."""
        return await act("cash_out", state_token, request_id)

    @mcp.tool(annotations=WRITE)
    async def manage_shop(state_token: STATE, request_id: REQUEST, operation: Literal["buy", "buy_and_use", "reroll", "leave"],
        area: Literal["shop_jokers", "shop_vouchers", "shop_booster"] = "shop_jokers", index: INDEX | None = None) -> dict[str, Any]:
        """Buy an exact shop item, buy_and_use a consumable immediately even with a full inventory when native rules permit, reroll, or leave. A booster buy completes when pack choices are ready; then use manage_card in area pack or skip_booster."""
        if operation in ("buy", "buy_and_use"):
            return await act("buy_use" if operation == "buy_and_use" else "buy", state_token, request_id, area=area, index=index)
        return await act("reroll_shop" if operation == "reroll" else "end_shop", state_token, request_id)

    @mcp.tool(annotations=WRITE)
    async def manage_card(state_token: STATE, request_id: REQUEST, operation: Literal["use", "sell"],
        area: Literal["consumeables", "jokers", "pack"], index: INDEX,
        card_indices: Annotated[list[INDEX] | None, Field(max_length=5)] = None) -> dict[str, Any]:
        """Use a consumable or pack choice, or sell an owned card. Native eligibility and capacity checks apply."""
        return await act(operation, state_token, request_id, area=area, index=index, card_indices=card_indices)

    @mcp.tool(annotations=CONTROL)
    async def sort_hand(state_token: STATE, request_id: REQUEST, mode: Literal["value", "suit"]) -> dict[str, Any]:
        """Press native Sort by Rank (value) or Suit. Face-down cards remain opaque; card_moves reports observable old/new positions, allowing normal relative-order inference."""
        return await act("sort_hand", state_token, request_id, mode=mode)

    @mcp.tool(annotations=CONTROL)
    async def reorder_cards(state_token: STATE, request_id: REQUEST, area: Literal["hand", "jokers"],
        order: Annotated[list[INDEX], Field(min_length=1, max_length=100)]) -> dict[str, Any]:
        """Reorder every card in the current area with a full permutation of its 1-based indices."""
        return await act("reorder_cards", state_token, request_id, area=area, order=order)

    @mcp.tool(annotations=WRITE)
    async def skip_booster(state_token: STATE, request_id: REQUEST) -> dict[str, Any]:
        """Skip the currently open booster pack when its native rule permits it."""
        return await act("skip_booster", state_token, request_id)

    @mcp.tool(annotations=WRITE)
    async def return_to_menu(state_token: STATE, request_id: REQUEST) -> dict[str, Any]:
        """Return to MENU using the native pause/result menu, including during a run. Native save checkpoint semantics apply."""
        return await act("return_to_menu", state_token, request_id)

    @mcp.tool(annotations=READ)
    async def get_action_result(request_id: REQUEST, include_state: bool = True,
        wait_seconds: Annotated[float, Field(ge=0, le=10)] = 0) -> dict[str, Any]:
        """Read an original receipt without replaying a write. wait_seconds waits up to ten seconds for native completion using GET only. Persisted receipts use fresh current state; unknown IDs after restart are not evidence of nonexecution."""
        deadline = asyncio.get_running_loop().time() + wait_seconds
        token = REQUEST_DEADLINE.set(deadline if wait_seconds > 0 else None)
        try:
            reader = getattr(client, "poll", client.result) if wait_seconds > 0 or not include_state else client.result
            raw = await reader(request_id)
            if wait_seconds > 0:
                raw = await wait_result(raw, request_id, deadline, hydrate=include_state)
            result = project_state(raw)
            if not include_state:
                state = result.pop("state", {})
                result["observation"] = {key: state[key] for key in ("state_token", "screen", "busy", "pending_action") if key in state} if state else result.get("observation", {})
                if not state:
                    result["current_state_required"] = True
                return result
            return await notifications.present(raw, result)
        finally:
            REQUEST_DEADLINE.reset(token)

    @mcp.tool(annotations=READ)
    async def get_action_history(view: Literal["recent", "handoff", "runs"] = "recent",
        run_ref: Annotated[str | None, Field(pattern=r"^[a-f0-9]{32}$")] = None,
        cursor: Annotated[str | None, Field(pattern=r"^[0-9]{1,19}$")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 20, include_states: bool = False) -> dict[str, Any]:
        """Read persistent observed history for this account/profile. handoff returns last observation and unresolved original IDs; always read fresh game state before acting. runs lists separate segments, not proof of the same save timeline. recent is cursor-paginated; include_states adds historical snapshots without usable tokens."""
        if isinstance(client, JournalClient):
            return await client.history(view=view, run_ref=run_ref, cursor=cursor, limit=limit, include_states=include_states)
        return {**await client.request("GET", "/history"), "persisted": False, "reason": "durable_history_unavailable"}

    for tool in mcp._tool_manager._tools.values():
        argument_model = tool.fn_metadata.arg_model
        argument_model.model_config["extra"] = "forbid"
        argument_model.model_rebuild(force=True)
        tool.parameters = argument_model.model_json_schema()
    return mcp


class LocalAuth:
    def __init__(self, app, token: str, port: int):
        if len(token) < 32 or any(c.isspace() for c in token):
            raise ValueError("A private MCP token is required")
        self.app, self.token, self.port = app, token, port

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        host = headers.get(b"host", b"").decode("latin1")
        origin = headers.get(b"origin")
        if host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}") or (
            origin and origin.decode("latin1") not in (f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")):
            return await JSONResponse({"error": "Forbidden"}, status_code=403)(scope, receive, send)
        if scope["path"] == "/health" and scope["method"] == "GET":
            return await JSONResponse({"ok": True, "service": "balatro-mcp", "authentication": "required"})(scope, receive, send)
        expected = ("Bearer " + self.token).encode()
        if not hmac.compare_digest(headers.get(b"authorization", b""), expected):
            return await JSONResponse({"error": "Unauthorized"}, status_code=401,
                headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
        if scope["path"] != "/mcp":
            return await JSONResponse({"error": "Not found"}, status_code=404)(scope, receive, send)
        if scope["method"] == "POST":
            messages, total = [], 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                total += len(message.get("body", b""))
                if total > 256 * 1024:
                    return await JSONResponse({"error": "Request too large"}, status_code=413)(scope, receive, send)
                messages.append(message)
                if not message.get("more_body", False):
                    break
            original_receive = receive
            async def buffered_receive():
                return messages.pop(0) if messages else await original_receive()
            receive = buffered_receive
        return await self.app(scope, receive, send)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18082)
    parser.add_argument("--api-port", type=int, default=18081)
    parser.add_argument("--stdio", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 1 <= args.api_port <= 65535:
        parser.error("Invalid port")
    runtime = Path(os.getenv("BALATRO_MCP_RUNTIME", str(ROOT / ".runtime")))
    client = GameClient(f"http://127.0.0.1:{args.api_port}", private_token(runtime / "game-token"))
    try:
        history = HistoryStore(runtime / "play-history.sqlite3")
    except (OSError, ValueError, sqlite3.Error):
        history = None
    server = create_server(client, args.port, history=history)
    if args.stdio:
        server.run(transport="stdio")
    else:
        app = LocalAuth(server.streamable_http_app(), private_token(runtime / "mcp-token"), args.port)
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
