"""Private, observation-only journal. Game saves and credentials never enter it."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def account_identity(value: Any) -> str:
    text = str(value or "")
    # Steam's native binding may stringify uint64 as "...ULL". Keep all raw
    # account material inside this local module, never in rows or tool output.
    if text.endswith("ULL"):
        text = text[:-3]
    if text.isdigit():
        return str(int(text) & 0xFFFFFFFF) if int(text) else ""
    return text


def active_account() -> str | None:
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\ActiveProcess") as key:
            value = winreg.QueryValueEx(key, "ActiveUser")[0]
        return account_identity(value) if value else None
    except OSError:
        return None


class HistoryStore:
    def __init__(self, path: Path, *, key: bytes | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        if key is None:
            secret_path = path.with_name("history-key")
            try:
                with secret_path.open("xb") as stream:
                    stream.write(secrets.token_bytes(32))
                if os.name != "nt":
                    secret_path.chmod(0o600)
            except FileExistsError:
                pass
            key = secret_path.read_bytes()
        if len(key) < 32:
            raise ValueError("History namespace key is invalid")
        self.key, self.path = key, path
        self.db = sqlite3.connect(path, timeout=2, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            self.db.close()
            raise ValueError("Unsupported journal version; existing data preserved")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=2000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS scopes(scope TEXT PRIMARY KEY, account_hash TEXT, seen REAL);
            CREATE TABLE IF NOT EXISTS runs(
                ref TEXT PRIMARY KEY, scope TEXT NOT NULL, instance TEXT NOT NULL, epoch INTEGER NOT NULL,
                origin TEXT, previous_ref TEXT, started REAL, seen REAL, snapshot TEXT, fingerprint TEXT,
                UNIQUE(scope,instance,epoch));
            CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL, run_ref TEXT NOT NULL,
                created REAL NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_scope ON events(scope,seq);
            CREATE TABLE IF NOT EXISTS requests(
                scope TEXT NOT NULL, id TEXT NOT NULL, run_ref TEXT NOT NULL, instance TEXT NOT NULL,
                signature TEXT NOT NULL, action TEXT NOT NULL, phase TEXT NOT NULL,
                created REAL, updated REAL, intent TEXT, reply TEXT, error TEXT,
                PRIMARY KEY(scope,id));
            CREATE TABLE IF NOT EXISTS notification_inbox(
                scope TEXT NOT NULL, instance TEXT NOT NULL, number INTEGER NOT NULL,
                payload TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(scope,instance,number));
            CREATE INDEX IF NOT EXISTS requests_unfinished ON requests(scope,instance,created DESC)
                WHERE phase NOT IN ('completed','rejected');
            CREATE INDEX IF NOT EXISTS runs_scope_seen ON runs(scope,seen DESC);
            PRAGMA user_version=1;
        """)

    def digest(self, value: Any) -> str:
        return hmac.new(self.key, encode(value).encode(), hashlib.sha256).hexdigest()

    def bind(self, context: dict[str, Any]) -> dict[str, Any]:
        account = account_identity(context.get("account"))
        identified = bool(account)
        instance = str(context["instance_id"])
        if not account:
            # Unidentified sessions cannot accidentally join a known account.
            account = "unknown:" + instance
        account_hash = self.digest(["account", account])
        scope = self.digest(["profile", account, str(context.get("profile", "unknown"))])
        epoch = int(context.get("run_epoch", 0))
        now = time.time()
        self.db.execute("""INSERT INTO scopes VALUES(?,?,?) ON CONFLICT(scope) DO UPDATE SET seen=excluded.seen
            WHERE scopes.seen<excluded.seen-1 OR EXISTS(SELECT 1 FROM scopes AS later
                WHERE later.account_hash=excluded.account_hash AND later.seen>scopes.seen)""", (scope, account_hash, now))
        row = self.db.execute("SELECT ref FROM runs WHERE scope=? AND instance=? AND epoch=?", (scope, instance, epoch)).fetchone()
        if row:
            ref = row["ref"]
        else:
            previous = self.db.execute("SELECT ref FROM runs WHERE scope=? ORDER BY seen DESC LIMIT 1", (scope,)).fetchone()
            ref = uuid.uuid4().hex
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)", (
                ref, scope, instance, epoch, context.get("run_origin", "unobserved"),
                previous["ref"] if previous else None, now, now, None, None))
        return {"scope": scope, "run_ref": ref, "instance": instance,
            "confidence": "live_profile" if identified else "unidentified_session"}

    def offline(self, account: str | None) -> dict[str, Any] | None:
        if not account:
            return None
        row = self.db.execute("""SELECT r.scope,r.ref,r.instance FROM runs r JOIN scopes s ON s.scope=r.scope
            WHERE s.account_hash=? ORDER BY s.seen DESC,r.seen DESC LIMIT 1""", (self.digest(["account", account_identity(account)]),)).fetchone()
        return {"scope": row["scope"], "run_ref": row["ref"], "instance": None, "confidence": "last_observed_profile"} if row else None

    def observe(self, binding: dict, state: dict) -> None:
        snapshot = dict(state)
        # Old tokens must never appear as actionable tokens in stored snapshots.
        for key in ("state_token", "instance_id", "revision", "timestamp", "history"):
            snapshot.pop(key, None)
        serialized = encode(snapshot)
        fingerprint = hmac.new(self.key, serialized.encode(), hashlib.sha256).hexdigest()
        row = self.db.execute("""SELECT fingerprint,seen,
            (SELECT MAX(seen) FROM runs WHERE scope=?) AS latest_seen FROM runs WHERE ref=?""",
            (binding["scope"], binding["run_ref"])).fetchone()
        now = time.time()
        if row and row["fingerprint"] == fingerprint:
            if now-row["seen"]>=1 or row["seen"]<row["latest_seen"]:
                self.db.execute("UPDATE runs SET seen=? WHERE ref=?", (now, binding["run_ref"]))
            return
        self.db.execute("UPDATE runs SET seen=?,snapshot=?,fingerprint=? WHERE ref=?", (now, serialized, fingerprint, binding["run_ref"]))
        self.event(binding, "observation", {"screen": snapshot.get("screen"), "snapshot": snapshot})

    def event(self, binding: dict, kind: str, payload: dict) -> None:
        self.db.execute("INSERT INTO events(scope,run_ref,created,kind,payload) VALUES(?,?,?,?,?)", (
            binding["scope"], binding["run_ref"], time.time(), kind, encode(payload)))

    def notification_binding(self, run_ref: str | None) -> dict | None:
        row = self.db.execute("SELECT scope,ref,instance FROM runs WHERE ref=?", (run_ref,)).fetchone()
        return {"scope": row["scope"], "run_ref": row["ref"], "instance": row["instance"]} if row else None

    def deliver_notifications(self, binding: dict, entries: list[dict], limit: int) -> tuple[list[dict], int]:
        # Archive before suppressing subsequent delivery. Lost responses remain
        # recoverable through ordinary explicit history, without replaying writes.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for entry in entries:
                inserted = self.db.execute("INSERT OR IGNORE INTO notification_inbox(scope,instance,number,payload) VALUES(?,?,?,?)",
                    (binding["scope"], binding["instance"], entry["sequence"], encode(entry))).rowcount
                if inserted:
                    self.event(binding, "notification", {"notification": entry})
            rows = self.db.execute("SELECT number,payload FROM notification_inbox WHERE scope=? AND instance=? AND delivered=0 ORDER BY number LIMIT ?",
                (binding["scope"], binding["instance"], limit)).fetchall()
            for row in rows:
                self.db.execute("UPDATE notification_inbox SET delivered=1 WHERE scope=? AND instance=? AND number=?",
                    (binding["scope"], binding["instance"], row["number"]))
            pending = self.db.execute("SELECT COUNT(*) FROM notification_inbox WHERE scope=? AND instance=? AND delivered=0",
                (binding["scope"], binding["instance"])).fetchone()[0]
            self.db.execute("COMMIT")
            return [json.loads(row["payload"]) for row in rows], pending
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def previous(self, binding: dict, identity: str) -> dict | None:
        row = self.db.execute("SELECT * FROM requests WHERE scope=? AND id=?", (binding["scope"], identity)).fetchone()
        return dict(row) if row else None

    def prepare(self, binding: dict, identity: str, payload: dict) -> dict | None:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.previous(binding, identity)
            signature = self.digest(payload)
            if old:
                if old["signature"] != signature:
                    raise ValueError("request_id_conflict")
            else:
                now = time.time()
                # Commit BEFORE dispatch. A prepared/sent record after a crash
                # is unresolved, never evidence dispatch did not happen.
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (
                    binding["scope"], identity, binding["run_ref"], binding["instance"], signature,
                    payload["action"], "prepared", now, now, encode(payload), None, None))
                self.event(binding, "request", {"request_id": identity, "action": payload["action"], "phase": "prepared"})
            self.db.execute("COMMIT")
            return old
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def sent(self, binding: dict, identity: str) -> None:
        self.db.execute("UPDATE requests SET phase='sent',updated=? WHERE scope=? AND id=?", (time.time(), binding["scope"], identity))

    def result(self, binding: dict, identity: str, reply: dict | None = None, error: dict | None = None) -> bool:
        old = self.previous(binding, identity)
        if not old:
            return False
        phase = (reply or {}).get("phase") or (reply or {}).get("status") or "uncertain"
        if error:
            # A malformed/lost/500 reply can follow an already executed POST.
            # Only explicit validation refusals prove the write was rejected.
            rejected = error.get("request_rejected") is True or error.get("code") in {
                "stale_state", "request_id_conflict", "action_pending", "game_busy",
                "invalid_request", "invalid_request_id", "unknown_action", "unknown_parameter"}
            phase = "rejected" if rejected else "uncertain"
        if phase == "outcome_unknown":
            phase = "uncertain"
        serialized_reply = encode(reply) if reply else old["reply"]
        serialized_error = encode(error) if error else None
        if (old["phase"], old["reply"], old["error"]) == (phase, serialized_reply, serialized_error):
            return True
        self.db.execute("UPDATE requests SET phase=?,updated=?,reply=?,error=? WHERE scope=? AND id=?", (
            phase, time.time(), serialized_reply, serialized_error, binding["scope"], identity))
        if old["phase"] != phase:
            payload = {"request_id": identity, "action": old["action"], "phase": phase}
            if reply:
                payload.update({key: reply[key] for key in ("target", "changes", "score_report", "error") if key in reply})
                state = reply.get("state")
                if state:
                    snapshot = dict(state)
                    for key in ("state_token", "instance_id", "revision", "timestamp", "history"):
                        snapshot.pop(key, None)
                    payload["snapshot"] = snapshot
            if error:
                payload["error"] = error
            self.event({**binding, "run_ref": old["run_ref"]}, "result", payload)
        return True

    def pending(self, binding: dict, *, current_only: bool = False, limit: int = 50) -> list[dict]:
        instance = binding.get("instance")
        if current_only and not instance:
            return []
        condition = " AND instance=?" if current_only else ""
        params = (binding["scope"], instance) if current_only else (binding["scope"],)
        rows = self.db.execute("""SELECT id,run_ref,instance,action,phase,created FROM requests
            WHERE scope=? AND phase NOT IN ('completed','rejected')""" + condition +
            " ORDER BY (instance=?) DESC,created DESC LIMIT ?", (*params, instance or "", limit)).fetchall()
        return [{"request_id": row["id"], "run_ref": row["run_ref"], "action": row["action"],
            "phase": row["phase"] if instance and row["instance"] == instance else "uncertain",
            "last_known_phase": row["phase"], "created": row["created"],
            "classification": "current_instance_unconfirmed" if instance and row["instance"] == instance else "historical_unconfirmed",
            "receipt_query_available": bool(instance and row["instance"] == instance),
            "instruction": "Query the original ID; do not resend an uncertain write."} for row in rows]

    def hint(self, binding: dict) -> dict:
        row = self.db.execute("SELECT MAX(seq) AS seq FROM events WHERE scope=?", (binding["scope"],)).fetchone()
        pending = self.pending(binding, current_only=True, limit=5)
        counts = self.db.execute("""SELECT COUNT(*),COALESCE(SUM(instance=?),0) FROM requests
            WHERE scope=? AND phase NOT IN ('completed','rejected')""", (binding.get("instance"), binding["scope"])).fetchone()
        total,current = counts
        return {"available": True, "persisted": True, "run_ref": binding["run_ref"], "scope_confidence": binding["confidence"],
            "latest_sequence": row["seq"], "pending_request_count": current, "pending_requests": pending,
            "unconfirmed_request_count": total,
            "current_instance_unconfirmed_count": current, "historical_unconfirmed_count": total-current,
            "handoff_tool": {"tool": "get_action_history", "arguments": {"view": "handoff"}}}

    def read(self, binding: dict, *, view: str = "recent", run_ref: str | None = None,
             cursor: str | None = None, limit: int = 20, include_states: bool = False) -> dict:
        if run_ref and not self.db.execute("SELECT 1 FROM runs WHERE scope=? AND ref=?", (binding["scope"], run_ref)).fetchone():
            raise ValueError("unknown_run")
        result = self.hint(binding)
        if view == "handoff":
            row = self.db.execute("SELECT snapshot,origin,previous_ref,seen FROM runs WHERE ref=? AND scope=?", (run_ref or binding["run_ref"], binding["scope"])).fetchone()
            snapshot = json.loads(row["snapshot"]) if row and row["snapshot"] else None
            result.update({"historical_observation": snapshot, "observed_at": row["seen"] if row else None, "current_state_required": True,
                "run_origin": row["origin"] if row else None, "previous_segment": row["previous_ref"] if row else None,
                "continuity": "segments_are_not_proof_of_same_saved_timeline",
                "instruction": "Read current game state before acting. No stored token is valid. Old observations are not current facts."})
            result["recent_events"] = self.read(binding, run_ref=run_ref, limit=5)["history"]
            for event in result["recent_events"]:
                report = event.get("score_report")
                if report:
                    event["score_report"] = {key: report[key] for key in ("hand_score", "total_score", "hand_name", "status") if key in report}
                    event["score_report"]["event_count"] = len(report.get("events", []))
            result["pending_requests"] = self.pending(binding)
            result["pending_requests_truncated"] = result["unconfirmed_request_count"] > len(result["pending_requests"])
            result["recent_segments"] = self.read(binding, view="runs", limit=5)["runs"]
            return result
        if view == "runs":
            before = int(cursor) if cursor else 2**63 - 1
            if not 0 <= before <= 2**63 - 1:
                raise ValueError("invalid_cursor")
            rows = self.db.execute("SELECT rowid,ref,origin,previous_ref,started,seen FROM runs WHERE scope=? AND rowid<? ORDER BY rowid DESC LIMIT ?", (binding["scope"], before, limit+1)).fetchall()
            result["runs"] = [{"run_ref": row["ref"], **{key: row[key] for key in ("origin", "previous_ref", "started", "seen")}} for row in rows[:limit]]
            result["next_cursor"] = str(rows[limit-1]["rowid"]) if len(rows)>limit else None
            return result
        before = int(cursor) if cursor else 2**63 - 1
        if not 0 <= before <= 2**63 - 1:
            raise ValueError("invalid_cursor")
        query = "SELECT seq,run_ref,created,kind,payload FROM events WHERE scope=? AND seq<?"
        values: list[Any] = [binding["scope"], before]
        if run_ref:
            query += " AND run_ref=?"
            values.append(run_ref)
        rows = self.db.execute(query + " ORDER BY seq DESC LIMIT ?", (*values, limit + 1)).fetchall()
        history = []
        for row in rows[:limit]:
            payload = json.loads(row["payload"])
            if not include_states:
                payload.pop("snapshot", None)
            history.append({"sequence": row["seq"], "run_ref": row["run_ref"], "created": row["created"], "kind": row["kind"], **payload})
        result.update({"history": history, "next_cursor": str(rows[limit - 1]["seq"]) if len(rows) > limit else None,
            "historical": True, "observed_actions_only": True})
        return result

    def close(self) -> None:
        self.db.close()
