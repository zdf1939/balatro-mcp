# Balatro MCP

[简体中文](README.zh-CN.md) · [MIT](LICENSE) · Windows · Steam · v0.6.2

Play **Balatro** with an MCP client using the game's own actions. Inspect the hand, choose a blind, play or discard, visit the shop and review the score that the game actually displayed.

Try asking your agent:

> Look at the visible hand and the blind. Explain two legal options and wait for me to pick one. Treat face-down cards as unknown.

**Why this version?** Face-down cards stay opaque. The bridge records actual scoring events and remembers pending actions. If a connection drops during a purchase, the client can check the original receipt before deciding what to do next.

## Install

Use the Windows Steam version of Balatro and Python 3.13 or 3.14 on PATH. Launch the game once, quit it and back up your profile. Review the [installer](scripts/install-local.ps1) and [mod installation code](scripts/runtime.py) before continuing. Mods run code on your computer and actions can change real progress.

Open PowerShell in the repository root and choose **one** command.

**Fresh game without Lovely or Steamodded** — install the bridge and pinned game dependencies.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-local.ps1 -InstallMod -InstallGameDependencies
```

**Existing compatible Lovely and Steamodded installation** — install the bridge only.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-local.ps1 -InstallMod
```

If Steam library detection fails, append `-BalatroPath "D:\SteamLibrary\steamapps\common\Balatro"` with your actual directory. With neither switch the script prepares only Python and local credentials, which is useful for development. The installer bootstraps uv and uses [uv.lock](uv.lock).

## Start and connect

1. Run **[start-balatro-mcp.cmd](start-balatro-mcp.cmd)**. This starts the local service and opens Balatro. No tunnel or hosted account is required.
2. Dismiss first-run messages and close settings or pause menus in the game.
3. Configure your stdio client with the paths below, adjusted to your checkout. Ask for `status`, then `get_game_state`.

```json
{
  "mcpServers": {
    "balatro": {
      "command": "C:\\Games\\balatro-mcp\\.runtime\\venv\\Scripts\\python.exe",
      "args": ["-m", "balatro_mcp.server", "--stdio"],
      "env": {
        "PYTHONPATH": "C:\\Games\\balatro-mcp\\src"
      }
    }
  }
}
```

Alternatively, point your client at PowerShell with `-NoProfile -ExecutionPolicy Bypass -File` and the absolute path to [start-stdio.ps1](scripts/start-stdio.ps1). The mod uses loopback port 18081 and the authenticated HTTP server uses 18082. See [connection notes](CONNECTION.md) for optional remote access.

## Play one hand

| Step | Tools and expected result |
| --- | --- |
| Observe | `get_game_state` returns visible cards and a fresh `state_token`. Use `get_available_actions` to check what is legal. |
| Choose | In a hand, pass 1-based `card_indices` to `play_hand` or `discard`, with the current token and a unique `request_id`. |
| Check | Inspect `phase`, the updated state and `score_report`. A hand preview is not a score prediction. |
| Recover | If a reply is lost, use `get_action_result` with the same ID. Use `get_action_history` to inspect the journal across sessions. |

The service exposes 20 tools including run setup, blind selection, card sorting and reordering, shop and booster actions, and menu navigation. `status` reports the installed tool contract. The [Chinese reference](README.zh-CN.md) includes more examples.

A stale token requires a fresh observation. A request that is still pending or uncertain may already have changed the game. **Do not issue it again with a new ID.** Completion confirms an observed game state, not that Steam has synced the save.

## Stop, restore and test

Run [stop-balatro-mcp.cmd](stop-balatro-mcp.cmd) to stop this connector's background services. Quit Balatro before restoring mods. Keep the original checkout and its `.runtime` folder until restoration is complete.

```powershell
# Restore the previous mod installation, checking file digests first
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\restore-mod.ps1
```

To run the Python and Lua tests after installing the environment:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\test.ps1
```

The local journal can contain game observations and action history. Keep `.runtime`, mod backups, logs and the installed mod's `private-config.json` private. Share only redacted reproduction steps. Your model provider may receive the observations you choose to send.

## Credits

Derived in part from [Gdnaiteab/Balatro-MCP](https://github.com/Gdnaiteab/Balatro-MCP). See [NOTICE](NOTICE.md), [upstream manifest](upstream-manifest.json) and [MIT license](LICENSE). This is an independent connector. The game and its artwork are not included.
