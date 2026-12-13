import importlib.util
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher")
@pytest.mark.parametrize("exit_code", [0, 23])
def test_desktop_launcher_starts_locally_and_preserves_failure(tmp_path, exit_code):
    # Execute the real CMD entry point against isolated fake services: never
    # launch a game, contact a tunnel, or read the user's runtime credentials.
    root = Path(__file__).resolve().parents[1]
    sandbox = tmp_path / "launcher with spaces"
    scripts = sandbox / "scripts"
    scripts.mkdir(parents=True)
    launcher = sandbox / "start-balatro-mcp.cmd"
    launcher.write_bytes((root / launcher.name).read_bytes())
    (scripts / "start-tunnel.ps1").write_text("throw 'Local launch must not start a tunnel'", encoding="utf-8")
    (scripts / "start-local.ps1").write_text(
        "param([switch]$LaunchGame)\n"
        "$LaunchGame.IsPresent | ConvertTo-Json | Set-Content -LiteralPath "
        "(Join-Path $PSScriptRoot 'called.json')\n"
        f"exit {exit_code}\n", encoding="utf-8")
    result = subprocess.run([os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(launcher), "--no-pause"],
        cwd=sandbox, capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == exit_code
    assert json.loads((scripts / "called.json").read_text(encoding="utf-8-sig")) is True


@pytest.fixture
def tunnel(tmp_path, monkeypatch):
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    spec = importlib.util.spec_from_file_location("balatro_tunnel_lifecycle", scripts / "tunnel_runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PRIVATE", tmp_path)
    monkeypatch.setattr(module, "CLIENT", tmp_path / "tools" / "tunnel-client.exe")
    monkeypatch.setattr(module, "PROFILE", tmp_path / "tunnel-client-profiles")
    return module


def test_dead_client_is_restarted_with_bounded_backoff(tunnel):
    attempts, delays, reports = [], [], []
    tunnel.recovery_loop(alive=lambda: False, launch=lambda: attempts.append(True),
        stopping=lambda: False, report=lambda **x: reports.append(x), sleep=delays.append)
    assert len(attempts) == 3 and delays == [1, 2, 4]
    assert reports[-1] == {"phase": "failed", "restarts": 3, "reason": "three_consecutive_exits"}


def test_adopted_client_exit_restarts_once_without_readiness_based_kills(tunnel):
    clock = [0]
    launches, reports = [], []
    def sleep(seconds):
        clock[0] += seconds
    tunnel.recovery_loop(alive=lambda: clock[0] < 2 or bool(launches), launch=lambda: launches.append(True),
        stopping=lambda: clock[0] >= 5, report=lambda **x: reports.append(x), sleep=sleep, clock=lambda: clock[0])
    assert launches == [True]
    assert any(x["phase"] == "monitoring" for x in reports)
    assert reports[-1]["reason"] == "manual_stop"


def test_stop_during_backoff_prevents_any_relaunch(tunnel):
    stopped = [False]
    launches, reports = [], []
    def sleep(_):
        stopped[0] = True
    tunnel.recovery_loop(alive=lambda: False, launch=lambda: launches.append(True),
        stopping=lambda: stopped[0], report=lambda **x: reports.append(x), sleep=sleep)
    assert not launches and reports[-1]["reason"] == "manual_stop"


def test_launch_errors_are_bounded_and_reported_without_raw_details(tunnel):
    reports = []
    def broken():
        raise OSError("private upstream credential must not be reported")
    tunnel.recovery_loop(alive=lambda: False, launch=broken, stopping=lambda: False,
        report=lambda **x: reports.append(x), sleep=lambda _: None)
    assert sum(x["phase"] == "retry_wait" for x in reports) == 3
    assert reports[-1]["phase"] == "failed" and "private upstream" not in json.dumps(reports)


def test_stable_client_resets_consecutive_failure_budget(tunnel):
    now, launches = [0], []
    def sleep(seconds):
        now[0] += seconds
    def alive():
        return len(launches) == 2 and now[0] < 70 or len(launches) >= 4
    tunnel.recovery_loop(alive=alive, launch=lambda: launches.append(now[0]), stopping=lambda: now[0] >= 75,
        report=lambda **_: None, sleep=sleep, clock=lambda: now[0])
    assert len(launches) == 4


def test_reused_pid_and_wrong_executable_are_never_adopted(tunnel, monkeypatch):
    (tunnel.PRIVATE / "tunnel-client.json").write_text(json.dumps({"pid": 123, "created": "original"}))
    details = {"ProcessId": 123, "CreationDate": "different", "ExecutablePath": str(tunnel.CLIENT),
        "CommandLine": f"{tunnel.CLIENT} run --profile balatro --profile-dir {tunnel.PROFILE}"}
    monkeypatch.setattr(tunnel.local, "process_details", lambda _: details)
    assert tunnel.managed("client") is None
    details.update(CreationDate="original", ExecutablePath=str(tunnel.PRIVATE / "other.exe"))
    assert tunnel.managed("client") is None


def test_foreign_profile_cannot_be_stopped(tunnel, monkeypatch):
    (tunnel.PRIVATE / "tunnel-client.pid").write_text("123")
    details = {"ProcessId": 123, "CreationDate": "original", "ExecutablePath": str(tunnel.CLIENT),
        "CommandLine": "tunnel-client run --profile other --profile-dir C:/other"}
    monkeypatch.setattr(tunnel.local, "process_details", lambda _: details)
    monkeypatch.setattr(tunnel.subprocess, "run", lambda *a, **k: pytest.fail("Must not kill a foreign process"))
    tunnel.terminate("client")


def test_legacy_own_pid_is_adopted_only_with_matching_client_and_profile(tunnel, monkeypatch):
    (tunnel.PRIVATE / "tunnel-client.pid").write_text("123")
    details = {"ProcessId": 123, "CreationDate": "original", "ExecutablePath": str(tunnel.CLIENT),
        "CommandLine": f"{tunnel.CLIENT} run --profile balatro --profile-dir {tunnel.PROFILE}"}
    monkeypatch.setattr(tunnel.local, "process_details", lambda _: details)
    assert tunnel.managed("client") == details


def test_manual_stop_publishes_intent_before_stopping_processes(tunnel, monkeypatch):
    killed = []
    monkeypatch.setattr(tunnel, "managed", lambda _: None)
    def terminate(name):
        assert (tunnel.PRIVATE / "tunnel-stop").exists()
        killed.append(name)
    monkeypatch.setattr(tunnel, "terminate", terminate)
    result = tunnel.stop()
    assert result["game_and_saves_preserved"] and killed == ["supervisor", "client"]


def test_repeated_start_keeps_existing_supervisor_and_client(tunnel, monkeypatch):
    monkeypatch.setattr(tunnel, "managed", lambda _: {"ProcessId": 123})
    monkeypatch.setattr(tunnel, "ready", lambda: True)
    monkeypatch.setattr(tunnel.subprocess, "Popen", lambda *a, **k: pytest.fail("Duplicate supervisor"))
    assert tunnel.start()["supervisor_running"]


def test_client_credentials_stay_out_of_process_arguments(tunnel, monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "private-control-key")
    monkeypatch.setenv("BALATRO_TUNNEL_PROXY", "http://127.0.0.1:12345")
    args = tunnel.client_args()
    assert "private-control-key" not in " ".join(args)
    assert "Authorization:file:" in " ".join(args)
    assert args[args.index("--profile") + 1] == "balatro"


def test_credential_bearing_proxy_and_nonloopback_health_are_rejected(tunnel, monkeypatch):
    monkeypatch.setenv("BALATRO_TUNNEL_PROXY", "http://user:secret@127.0.0.1:12345")
    with pytest.raises(ValueError):
        tunnel.client_args()
    (tunnel.PRIVATE / "tunnel-health.url").write_text("http://example.invalid:1234")
    monkeypatch.setattr(tunnel.urllib.request, "build_opener", lambda *_: pytest.fail("No external readiness call"))
    assert not tunnel.ready()


def test_supervisor_honors_stop_arriving_during_client_creation(tunnel, monkeypatch):
    terminated = []
    process = SimpleNamespace(pid=123, poll=lambda: None, terminate=lambda: terminated.append(True), wait=lambda **_: None)
    monkeypatch.setattr(tunnel, "managed", lambda _: None)
    monkeypatch.setattr(tunnel, "record", lambda *_: None)
    monkeypatch.setattr(tunnel, "recovery_loop", lambda **callbacks: callbacks["launch"]())
    monkeypatch.setattr(tunnel, "client_args", lambda: ["test-only-client"])
    def spawn(*a, **k):
        (tunnel.PRIVATE / "tunnel-stop").write_text("stop")
        return process
    monkeypatch.setattr(tunnel.subprocess, "Popen", spawn)
    tunnel.supervise()
    assert terminated
    assert len(list((tunnel.PRIVATE / "tunnel-logs").glob("*.out.log"))) == 1
