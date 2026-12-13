"""Dedicated Tunnel lifecycle; no game calls, credentials in arguments or shared PIDs."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import runtime as local

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / ".runtime"
SCRIPT = Path(__file__).resolve()
PROFILE = PRIVATE / "tunnel-client-profiles"
CLIENT = PRIVATE / "tools" / "tunnel-client.exe"


def managed(name):
    record_path = PRIVATE / f"tunnel-{name}.json"
    try:
        if record_path.exists():
            record = json.loads(record_path.read_text(encoding="utf-8"))
        elif name == "client":  # Adopt a verified legacy client once.
            record = {"pid": int((PRIVATE / "tunnel-client.pid").read_text().strip())}
        else:
            return None
        details = local.process_details(record["pid"])
        if not details or record.get("created", details["CreationDate"]) != details["CreationDate"]:
            return None
        expected = CLIENT if name == "client" else Path(sys.executable)
        if Path(details.get("ExecutablePath") or "").resolve() != expected.resolve():
            return None
        command = details.get("CommandLine") or ""
        if name == "client":
            if str(PROFILE).casefold() not in command.casefold() or "--profile balatro" not in command:
                return None
        elif str(SCRIPT).casefold() not in command.casefold() or "supervise" not in command:
            return None
        return details
    except (OSError, ValueError, KeyError, TypeError):
        return None


def record(name, process):
    details = local.process_details(process.pid)
    if not details:
        raise RuntimeError("Could not verify dedicated Tunnel process")
    local.write_json(PRIVATE / f"tunnel-{name}.json", {"pid": process.pid, "created": details["CreationDate"]})
    if name == "client":
        (PRIVATE / "tunnel-client.pid").write_text(str(process.pid), encoding="ascii")


def ready():
    try:
        from urllib.parse import urlsplit
        url = (PRIVATE / "tunnel-health.url").read_text().strip().rstrip("/")
        parsed = urlsplit(url)
        if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            return False
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url + "/readyz", timeout=1) as response:
            data = response.read(4096).decode().strip()
        if data.lower() == "ready":
            return True
        value = json.loads(data)
        return isinstance(value, dict) and (value.get("ready") is True or value.get("ok") is True)
    except (OSError, ValueError):
        return False


def status():
    try:
        state = json.loads((PRIVATE / "tunnel-supervision.json").read_text())
    except (OSError, ValueError):
        state = {}
    return {"tunnel_running": managed("client") is not None, "tunnel_ready": ready(),
        "supervisor_running": managed("supervisor") is not None,
        "identity_configured": (PRIVATE / "tunnel-identity").is_file(),
        "recovery": {key: state[key] for key in ("phase", "restarts", "last_exit_code", "reason") if key in state}}


@contextmanager
def launch_lock():
    # Serialize explicit starts. A stale lock file is harmless; OS locks are
    # released even if a launcher exits abnormally.
    PRIVATE.mkdir(parents=True, exist_ok=True)
    with (PRIVATE / "tunnel-launch.lock").open("a+b") as stream:
        stream.seek(0, 2)
        if not stream.tell():
            stream.write(b"0"); stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def start():
    with launch_lock():
        (PRIVATE / "tunnel-stop").unlink(missing_ok=True)
        supervisor = managed("supervisor")
        if not supervisor:
            if not os.environ.get("CONTROL_PLANE_API_KEY"):
                raise RuntimeError("Tunnel runtime credential is unavailable")
            with (PRIVATE / "tunnel-supervisor.out.log").open("ab") as out, (PRIVATE / "tunnel-supervisor.err.log").open("ab") as err:
                process = subprocess.Popen([sys.executable, str(SCRIPT), "supervise"], cwd=ROOT,
                    stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
            record("supervisor", process)
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            if ready() and managed("client") and managed("supervisor"):
                return status()
            if not managed("supervisor"):
                raise RuntimeError("Tunnel supervisor stopped; inspect private recovery status")
            time.sleep(0.25)
        raise RuntimeError("Tunnel not ready yet; supervisor and private recovery status retained")


def terminate(name):
    details = managed(name)
    if details:
        subprocess.run(["taskkill", "/PID", str(details["ProcessId"]), "/F"], check=True,
            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def stop():
    # Publish intent first so neither a launch nor recovery can undo a stop.
    (PRIVATE / "tunnel-stop").write_text("stop", encoding="ascii")
    deadline = time.monotonic() + 5
    while managed("supervisor") and time.monotonic() < deadline:
        time.sleep(0.2)
    terminate("supervisor")
    terminate("client")
    (PRIVATE / "tunnel-client.pid").write_text("0", encoding="ascii")
    return {"tunnel_stopped": True, "game_and_saves_preserved": True}


def client_args():
    args = [str(CLIENT), "run", "--profile", "balatro", "--profile-dir", str(PROFILE),
        "--mcp.extra-headers", "Authorization:file:" + (PRIVATE / "local-auth.header").as_posix(),
        "--mcp.discovery-extra-headers", "Authorization:file:" + (PRIVATE / "local-auth.header").as_posix(),
        "--mcp.max-concurrent-requests", "1", "--mcp.connection-max-ttl", "336h", "--proxy.check-interval", "15s",
        "--health.url-file", str(PRIVATE / "tunnel-health.url"), "--pid.file", str(PRIVATE / "tunnel-client.pid")]
    proxy = os.environ.get("BALATRO_TUNNEL_PROXY")
    if proxy:
        from urllib.parse import urlsplit
        parsed = urlsplit(proxy)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("Unsupported control-plane proxy")
        args += ["--control-plane.http-proxy", proxy]
    return args


def recovery_loop(*, alive, launch, stopping, report, sleep=time.sleep, clock=time.monotonic):
    """Restart on process exit only; transient readiness failures are native reconnects."""
    attempts, restarts, stable_since = 0, 0, None
    while not stopping():
        if alive():
            if stable_since is None:
                stable_since = clock()
                report(phase="monitoring", restarts=restarts)
            if clock() - stable_since >= 60:
                attempts = 0
            sleep(1)
            continue
        stable_since = None
        if attempts >= 3:
            report(phase="failed", restarts=restarts, reason="three_consecutive_exits")
            return
        sleep(min(2 ** attempts, 4))
        if stopping():
            break
        attempts += 1
        restarts += 1
        report(phase="restarting", restarts=restarts)
        try:
            launch()
        except (OSError, RuntimeError, ValueError):
            report(phase="retry_wait", restarts=restarts, reason="launch_failed")
    report(phase="stopped", restarts=restarts, reason="manual_stop")


def supervise():
    own = None
    state = {}
    def report(**fields):
        state.update(fields)
        local.write_json(PRIVATE / "tunnel-supervision.json", {"updated": time.time(), **state})
    def alive():
        if own is not None:
            code = own.poll()
            if code is not None:
                report(phase="exited", last_exit_code=code)
                return False
            return True
        return managed("client") is not None
    def launch():
        nonlocal own
        if (PRIVATE / "tunnel-stop").exists():
            return
        (PRIVATE / "tunnel-health.url").write_text("", encoding="ascii")
        logs = PRIVATE / "tunnel-logs"
        logs.mkdir(exist_ok=True)
        stamp = str(time.time_ns())
        with (logs / (stamp + ".out.log")).open("xb") as out, (logs / (stamp + ".err.log")).open("xb") as err:
            own = subprocess.Popen(client_args(), cwd=ROOT, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
        record("client", own)
        # Respect a stop arriving during process creation, before publishing ready.
        if (PRIVATE / "tunnel-stop").exists() and own.poll() is None:
            own.terminate()
    try:
        adopted = managed("client")
        if adopted:
            local.write_json(PRIVATE / "tunnel-client.json", {"pid": adopted["ProcessId"], "created": adopted["CreationDate"]})
        report(phase="monitoring", restarts=0)
        recovery_loop(alive=alive, launch=launch, stopping=lambda: (PRIVATE / "tunnel-stop").exists(), report=report)
    finally:
        if (PRIVATE / "tunnel-stop").exists():
            if own is not None and own.poll() is None:
                own.terminate()
                own.wait(timeout=3)
            else:
                terminate("client")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["start", "stop", "status", "supervise"])
    command = parser.parse_args().command
    try:
        result = {"start": start, "stop": stop, "status": status, "supervise": supervise}[command]()
        if result is not None:
            print(json.dumps(result))
    except Exception:
        # Detailed stdout/stderr belong to private per-launch logs. Never echo
        # environment values, profile contents or a raw subprocess command.
        print('{"ok":false,"error":"Tunnel lifecycle failed; inspect private runtime status"}', file=sys.stderr)
        raise SystemExit(1)
