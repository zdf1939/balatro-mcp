"""Windows lifecycle. Private state stays below this component's .runtime."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
API_PORT, MCP_PORT = 18081, 18082
LOVELY_URL = "https://github.com/ethangreen-dev/lovely-injector/releases/download/v0.10.0/lovely-x86_64-pc-windows-msvc.zip"
LOVELY_SHA = "7f481f984ab8ee633c90ce18220c88a2da8f93ca86b6c3e3ff70a725c05807ab"
SMODS_COMMIT = "af0fdb1eb2c9e191262c128bc88bbc4da991e12d"
SMODS_SHA = "15f514dce0d4c0920ec3bc159fd707d315aa0aa766f9dc213f4f5736f3c880bc"


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def digest(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(path: Path):
    return {str(p.relative_to(path)).replace("\\", "/"): digest(p) for p in sorted(path.rglob("*")) if p.is_file()}


def child(path: Path, parent: Path):
    result, boundary = path.resolve(), parent.resolve()
    if result == boundary or not result.is_relative_to(boundary):
        raise ValueError("Refusing an operation outside its exact managed directory")
    cursor = path.absolute()
    while cursor != parent.absolute() and cursor != cursor.parent:
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError("Refusing to replace a linked directory")
        cursor = cursor.parent
    return result


def private_runtime():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        user = "*" + subprocess.check_output(["powershell", "-NoProfile", "-Command", "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value"], encoding="ascii", creationflags=subprocess.CREATE_NO_WINDOW).strip()
        subprocess.run(["icacls", str(RUNTIME), "/inheritance:r", "/grant:r", user + ":(OI)(CI)F"], check=True, capture_output=True)


def tokens():
    private_runtime()
    for name in ("game-token", "mcp-token"):
        path = RUNTIME / name
        if not path.exists():
            with path.open("x", encoding="utf-8") as stream:
                stream.write(secrets.token_urlsafe(48))
        if len(path.read_text().strip()) < 32:
            raise ValueError("Existing private authentication is invalid; preserving it for inspection")


def game_path(explicit: str | None = None):
    if explicit:
        result = Path(explicit).resolve()
        if not (result / "Balatro.exe").is_file():
            raise ValueError("Balatro.exe is missing at the specified path")
        return result
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    libraries = [steam]
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    if vdf.exists():
        libraries += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8"))]
    for library in libraries:
        path = library / "steamapps" / "common" / "Balatro"
        if (path / "Balatro.exe").is_file():
            return path.resolve()
    raise ValueError("Balatro is not installed in the configured Steam libraries")


def mods_path():
    return Path(os.environ["APPDATA"]) / "Balatro" / "Mods"


def download(url: str, name: str, sha: str | None = None):
    destination = RUNTIME / "downloads" / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        with urllib.request.urlopen(url, timeout=45) as response:
            data = response.read()
        if sha and hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("Dependency archive checksum mismatch")
        destination.write_bytes(data)
    if sha and digest(destination) != sha:
        raise ValueError("Cached dependency archive checksum mismatch")
    return destination


def extract_zip(archive: Path, target: Path):
    target.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            if not (target / member.filename).resolve().is_relative_to(target.resolve()):
                raise ValueError("Unsafe archive member")
        bundle.extractall(target)


def process_details(pid: int):
    if os.name != "nt" or pid <= 0:
        return None
    command = f"Get-CimInstance Win32_Process -Filter 'ProcessId = {int(pid)}' | Select-Object ProcessId,ExecutablePath,CommandLine,CreationDate | ConvertTo-Json -Compress"
    output = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return json.loads(output.stdout) if output.stdout.strip() else None


def managed_process(name: str):
    path = RUNTIME / (name + ".json")
    if not path.exists():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    details = process_details(record.get("pid", 0))
    if not details or details.get("CreationDate") != record.get("created"):
        return None
    if str(ROOT).lower() not in details.get("CommandLine", "").lower():
        return None
    return details


def record_process(name: str, process):
    details = process_details(process.pid)
    if not details:
        raise RuntimeError("Could not verify the newly started process")
    write_json(RUNTIME / (name + ".json"), {"pid": process.pid, "created": details["CreationDate"]})


def any_game_running():
    if os.name != "nt":
        return False
    command = "@(Get-Process -Name Balatro -ErrorAction SilentlyContinue).Count"
    output = subprocess.check_output(["powershell", "-NoProfile", "-Command", command], text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return int(output.strip()) > 0


def install_mod(game: Path, mods: Path, *, dependencies: bool = False):
    if any_game_running():
        raise RuntimeError("Close Balatro before replacing its Mod")
    tokens()
    mods.mkdir(parents=True, exist_ok=True)
    target = child(mods / "BalatroMCP", mods)
    backup = RUNTIME / "backups" / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8])
    backup.mkdir(parents=True, exist_ok=False)
    profile = mods.parent
    if profile.exists():
        # Preserve game profiles/settings; large existing third-party Mods are backed up separately only if replaced.
        shutil.copytree(profile, backup / "profiles", ignore=shutil.ignore_patterns("Mods", "lovely"))
    original = None
    previous = None
    previous_file = RUNTIME / "mod-install.json"
    if previous_file.exists():
        candidate = json.loads(previous_file.read_text(encoding="utf-8"))
        if Path(candidate.get("target", "")).resolve() == target and target.exists() and tree_digest(target) == candidate.get("installed_tree"):
            previous = candidate
    if target.exists():
        original = backup / "BalatroMCP"
        shutil.copytree(target, original)
    if previous:
        original = Path(previous["backup"]) if previous["backup"] else None
    installed_dependencies = previous["dependencies"] if previous else []
    if dependencies:
        dll = game / "winmm.dll"
        smods = child(mods / "smods", mods)
        if dll.exists() or (game / "version.dll").exists() or smods.exists():
            raise RuntimeError("Existing Lovely/Steamodded detected; preserving them. Install the bridge without --dependencies after checking compatibility")
        archive = download(LOVELY_URL, "lovely-v0.10.0.zip", LOVELY_SHA)
        staging = RUNTIME / ("lovely-stage-" + uuid.uuid4().hex)
        extract_zip(archive, staging)
        candidates = list(staging.rglob("winmm.dll"))
        if len(candidates) != 1:
            raise RuntimeError("Verified Lovely archive has no unique winmm.dll")
        smods_zip = download("https://codeload.github.com/Steamodded/smods/zip/" + SMODS_COMMIT, "smods-" + SMODS_COMMIT + ".zip", SMODS_SHA)
        smods_stage = RUNTIME / ("smods-stage-" + uuid.uuid4().hex)
        extract_zip(smods_zip, smods_stage)
        roots = [p for p in smods_stage.iterdir() if p.is_dir()]
        if len(roots) != 1 or not (roots[0] / "manifest.json").exists():
            raise RuntimeError("Pinned Steamodded archive has an unexpected structure")
        shutil.copy2(candidates[0], dll)
        shutil.copytree(roots[0], smods)
        installed_dependencies = [{"path": str(dll), "sha256": digest(dll)}, {"path": str(smods), "tree": tree_digest(smods)}]
    staging = child(mods / ("BalatroMCP.install-" + uuid.uuid4().hex), mods)
    shutil.copytree(ROOT / "mods" / "BalatroMCP", staging)
    write_json(staging / "private-config.json", {"port": API_PORT, "token": (RUNTIME / "game-token").read_text().strip()})
    if os.name == "nt":
        user = "*" + subprocess.check_output(["powershell", "-NoProfile", "-Command", "[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value"], encoding="ascii", creationflags=subprocess.CREATE_NO_WINDOW).strip()
        subprocess.run(["icacls", str(staging / "private-config.json"), "/inheritance:r", "/grant:r", user + ":F"], check=True, capture_output=True)
    if target.exists():
        moved = child(backup / "replaced-original", RUNTIME)
        shutil.move(str(target), str(moved))
    os.replace(staging, target)
    write_json(RUNTIME / "mod-install.json", {"target": str(target), "game": str(game), "mods": str(mods),
        "backup": str(original) if original else None, "installed_tree": tree_digest(target), "dependencies": installed_dependencies})
    write_json(RUNTIME / "settings.json", {"game": str(game), "api_port": API_PORT, "mcp_port": MCP_PORT})
    return {"mod_installed": True, "original_profiles_preserved": True, "rollback_available": True,
        "dependencies_added": len(installed_dependencies) if dependencies else 0,
        "dependencies_managed": len(installed_dependencies)}


def restore_mod():
    if any_game_running():
        raise RuntimeError("Close Balatro before restoring the Mod")
    record = json.loads((RUNTIME / "mod-install.json").read_text())
    mods = mods_path().resolve()
    target = child(mods / "BalatroMCP", mods)
    if target != Path(record["target"]).resolve() or tree_digest(target) != record["installed_tree"]:
        raise RuntimeError("Installed Mod was changed; preserving it for manual inspection")
    game = game_path(record["game"])
    for entry in record["dependencies"]:
        raw_path = Path(entry["path"])
        if raw_path.is_symlink() or raw_path.is_junction():
            raise RuntimeError("A dependency became a link; preserving it")
        path = raw_path.resolve()
        if path not in (game / "winmm.dll", mods / "smods"):
            raise RuntimeError("Unexpected dependency restore target")
        if path.is_file() and digest(path) != entry.get("sha256") or path.is_dir() and tree_digest(path) != entry.get("tree"):
            raise RuntimeError("A dependency was modified; refusing to move it")
    destination = child(RUNTIME / "backups" / ("restore-" + uuid.uuid4().hex), RUNTIME)
    destination.mkdir(parents=True)
    shutil.move(str(target), str(destination / "BalatroMCP"))
    if record["backup"]:
        original = child(Path(record["backup"]), RUNTIME)
        shutil.copytree(original, target)
    for entry in record["dependencies"]:
        source = Path(entry["path"]).resolve()
        shutil.move(str(source), str(destination / source.name))
    return {"restored": True, "profiles_untouched": True, "installed_files_preserved_in_backup": True}


def probe():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{MCP_PORT}/health", timeout=2) as response:
            return json.load(response).get("service") == "balatro-mcp"
    except Exception:
        return False


def start(launch_game=False):
    tokens()
    if not managed_process("supervisor"):
        for port in (MCP_PORT,):
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", port))
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "supervise"], cwd=ROOT,
            stdout=(RUNTIME / "supervisor.out.log").open("a"), stderr=(RUNTIME / "supervisor.err.log").open("a"), creationflags=subprocess.CREATE_NO_WINDOW)
        record_process("supervisor", process)
        for _ in range(50):
            if probe(): break
            if process.poll() is not None: raise RuntimeError("Local supervisor exited; inspect its private log")
            time.sleep(0.1)
        else: raise RuntimeError("MCP health did not become ready")
    if launch_game and not any_game_running():
        record = json.loads((RUNTIME / "settings.json").read_text())
        game = game_path(record["game"])
        subprocess.Popen([str(game / "Balatro.exe")], cwd=game)
    return status()


def supervise():
    failures = []
    while True:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        process = subprocess.Popen([sys.executable, "-m", "balatro_mcp.server"], cwd=ROOT, env=env,
            stdout=(RUNTIME / "mcp.out.log").open("a"), stderr=(RUNTIME / "mcp.err.log").open("a"), creationflags=subprocess.CREATE_NO_WINDOW)
        record_process("server", process)
        process.wait()
        failures = [stamp for stamp in failures if time.monotonic() - stamp < 60] + [time.monotonic()]
        if len(failures) >= 3:
            raise RuntimeError("MCP recovery stopped after three failures in one minute")
        time.sleep(len(failures))


def stop():
    stopped = []
    for name in ("supervisor", "server"):
        details = managed_process(name)
        if details:
            subprocess.run(["taskkill", "/PID", str(details["ProcessId"]), "/F"], capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
            stopped.append(name)
    return {"stopped": stopped, "game_and_saves_preserved": True}


def status():
    return {"mcp_running": managed_process("server") is not None, "mcp_healthy": probe(),
        "supervisor_running": managed_process("supervisor") is not None, "game_running": any_game_running(),
        "mod_installed": (mods_path() / "BalatroMCP" / "BalatroMCP.lua").exists(),
        "tunnel_configured": (RUNTIME / "tunnel-identity").exists()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["preflight", "install-mod", "restore-mod", "start", "stop", "status", "supervise", "tokens"])
    parser.add_argument("--game-path")
    parser.add_argument("--dependencies", action="store_true")
    parser.add_argument("--launch-game", action="store_true")
    args = parser.parse_args()
    if args.command == "preflight":
        game, mods = game_path(args.game_path), mods_path()
        result = {"game_installed": True, "lovely_installed": (game / "winmm.dll").exists() or (game / "version.dll").exists(),
            "steamodded_installed": (mods / "smods").exists(), "mod_installed": (mods / "BalatroMCP").exists()}
    elif args.command == "install-mod": result = install_mod(game_path(args.game_path), mods_path(), dependencies=args.dependencies)
    elif args.command == "restore-mod": result = restore_mod()
    elif args.command == "start": result = start(args.launch_game)
    elif args.command == "stop": result = stop()
    elif args.command == "status": result = status()
    elif args.command == "tokens": tokens(); result = {"authentication_ready": True}
    else: supervise(); return
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
