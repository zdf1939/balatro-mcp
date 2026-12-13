# Connection options

[Quick start](README.md) · [简体中文](README.zh-CN.md)

Start with **stdio**. A local MCP client can launch its own process using the example in the README. The game must be running with the mod enabled. Only connect clients you trust. Choose one client to control the game at a time.

The local HTTP service is authenticated. Keep the listener on loopback. Do not put local tokens, service logs or tunnel profiles in client examples, issue reports or screenshots.

## Optional remote access

Remote access allows another client to view game information and perform actions on the active game. If you use a [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels), create a dedicated tunnel in your own account and supply `CONTROL_PLANE_API_KEY` privately to the launcher. Keep it out of the repository. No shared tunnel is provided.

After local installation, use PowerShell from the repository root. Set up the tunnel once, then start it explicitly when needed. The desktop launcher remains local.

```powershell
.\scripts\install-tunnel.ps1
.\scripts\configure-tunnel.ps1 -TunnelId (Read-Host 'Dedicated tunnel ID')
.\scripts\start-tunnel.ps1
.\scripts\status-tunnel.ps1
.\scripts\stop-tunnel.ps1
```

Confirm tool discovery from your client. The connector can be online while the game is still loading. Stop the service when you finish and remove remote access from your provider if you no longer intend to use it.

## 中文说明

优先按首页示例配置本地 stdio。远程访问会让接入方看到游戏信息并操作当前游戏。需要远程访问时，使用自己的独立隧道并在本机提供运行凭据。上面的命令依次用于配置、启动、检查和停止服务。请逐步运行，检查客户端已发现工具并确认当前游戏已就绪。请勿共享运行目录或凭据。
