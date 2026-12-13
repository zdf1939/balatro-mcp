local mod_path = SMODS.current_mod.path
local function module(path)
    local source = assert(SMODS.NFS.read(mod_path .. "balatro_mcp/" .. path .. ".lua"))
    return assert((loadstring or load)(source, "=[BalatroMCP/" .. path .. "]"))()
end

BalatroMCP = {version="0.6.2", frame=0}
local mcp = BalatroMCP
mcp.JSON = module("json")
local config_text = SMODS.NFS.read(mod_path .. "private-config.json")
if not config_text then
    if sendWarnMessage then sendWarnMessage("Bridge disabled: run the local installer to provision authentication.", "BalatroMCP") end
    return
end
local ok, config = pcall(mcp.JSON.decode, config_text)
if not ok or type(config) ~= "table" or type(config.token) ~= "string" or #config.token < 32 then
    if sendWarnMessage then sendWarnMessage("Bridge disabled: invalid private configuration.", "BalatroMCP") end
    return
end
mcp.util = module("util")
mcp.policy = module("policy")
mcp.observations = module("observations")
mcp.library = module("library")
mcp.telemetry = module("telemetry")
mcp.state = module("state")
mcp.actions = module("actions")
mcp.instance_id = tostring(os.time()) .. "-" .. tostring({}):gsub("[^A-Za-z0-9]", "")
mcp.telemetry.install(mcp)
mcp.server = module("http_server").new(mcp, {port=config.port or 18081,token=config.token})
local native_ease_dollars=ease_dollars
if native_ease_dollars then
    function ease_dollars(amount,instant)
        return mcp.actions.track_money(mcp,native_ease_dollars,amount,instant)
    end
end
-- Observe the same payout rows passed to the native UI. Never recalculate
-- Joker bonuses: calling those callbacks twice can change game state.
local evaluate_round = G.FUNCS.evaluate_round
if evaluate_round then
    G.FUNCS.evaluate_round = function(...)
        mcp.payout_rows = {}
        return evaluate_round(...)
    end
end
local round_eval_row = add_round_eval_row
if round_eval_row then
    function add_round_eval_row(config, ...)
        if mcp.payout_rows and type(config)=="table" then
            mcp.payout_rows[#mcp.payout_rows+1]={name=config.name,dollars=config.dollars,
                quantity=config.disp,bonus=config.bonus,text=config.text,saved=config.saved}
        end
        return round_eval_row(config, ...)
    end
end
local original = Game.update
function Game:update(dt)
    original(self, dt)
    mcp.frame = mcp.frame + 1
    mcp.library.observe_notification(mcp)
    mcp.actions.update(mcp)
    mcp.server:update(dt)
end
if sendInfoMessage then sendInfoMessage("Authenticated local bridge loaded", "BalatroMCP") end
