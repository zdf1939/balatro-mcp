-- Observe real native UI and destruction callbacks. No scoring callbacks are
-- invoked by this module, and no engine effect/ability tables are exported.
local Telemetry={}

local function scalar(value)
    if type(value)=="number" or type(value)=="string" then return value end
    if value~=nil and type(number_format)=="function" then
        local ok,text=pcall(number_format,value)
        if ok and type(text)=="string" then return text end
    end
end
Telemetry.scalar=scalar

local function source(mcp,card)
    if not card then return nil end
    for _,name in ipairs({"jokers","consumeables","play","hand"}) do
        local area=G[name]
        for index,item in ipairs(area and area.cards or {}) do
            if item==card then
                local result={area=name,index=index}
                if card.facing=="back" then result.hidden=true;return result end
                local details=mcp.util.tooltip_details(card)
                if details then result.name=details.name end
                if not mcp.util.identity_hidden(card,details) then
                    result.key=card.config and card.config.center and card.config.center.key
                    if name=="play" or name=="hand" then
                        result.rank=not mcp.util.rankless(card) and card.base and card.base.value or nil
                        result.suit=not mcp.util.suitless(card) and card.base and card.base.suit or nil
                    end
                end
                return result
            end
        end
    end
    local hud_fields={hand_UI_count="hands",discard_UI_count="discards",chip_UI_count="total_score",dollar_text_UI="money"}
    local field=card.config and hud_fields[card.config.id]
    if field then return {area="hud",field=field} end
    if card==(G.GAME and G.GAME.blind) or card==G.HUD_blind then return {area="blind"} end
end

local function append(mcp,event)
    local pending=mcp.pending
    local trace=pending and pending.action=="play_hand" and pending.score_trace
    if not trace then return end
    if #trace.events<64 then trace.events[#trace.events+1]=event else trace.omitted_events=trace.omitted_events+1 end
end

function Telemetry.begin(record)
    record.score_trace={events={},omitted_events=0,source="native_ui_and_animation_callbacks"}
end

function Telemetry.finish(mcp,record)
    local trace=record.score_trace
    if not trace then return end
    trace.request_id=record.request_id
    trace.total_score=scalar(G.GAME and G.GAME.chips)
    trace.status=trace.hand_score~=nil and "complete" or "score_display_not_observed"
    trace.coverage={exhaustive=false,scope="observed_native_ui_messages_hand_total_and_shatter_animation",
        absence_of_event_is_not_proof_of_no_trigger=true}
    record.score_report=trace
    record.score_trace=nil
    mcp.last_score_report=trace
end

function Telemetry.install(mcp)
    if update_hand_text then
        local native=update_hand_text
        function update_hand_text(config,values)
            local result=native(config,values)
            local trace=mcp.pending and mcp.pending.score_trace
            if trace and values then
                if type(values.handname)=="string" and values.handname~="" then trace.hand_name=values.handname end
                if values.chip_total~=nil then trace.hand_score=scalar(values.chip_total) end
                if config and config.modded then append(mcp,{kind="native_hand_modified",chips=scalar(values.chips),mult=scalar(values.mult)}) end
            end
            return result
        end
    end
    if attention_text then
        local native=attention_text
        function attention_text(config,...)
            local result=native(config,...)
            if mcp.pending and mcp.pending.score_trace and config and (type(config.text)=="string" or type(config.text)=="number") then
                append(mcp,{kind="native_message",text=tostring(config.text),card=source(mcp,config.major)})
            end
            return result
        end
    end
    if Card and Card.shatter then
        local native=Card.shatter
        function Card:shatter(...)
            local observed=mcp.pending and mcp.pending.score_trace and source(mcp,self) or nil
            local result=native(self,...)
            if result~=false then append(mcp,{kind="shatter",confirmation="native_animation_started",card=observed}) end
            return result
        end
    end
    local native_start=G.FUNCS.start_run
    if native_start then
        G.FUNCS.start_run=function(e,args,...)
            local result=native_start(e,args,...)
            mcp.run_epoch=(mcp.run_epoch or 0)+1
            mcp.run_origin=args and args.savetext and "resume_unverified" or "new_run"
            mcp.last_score_report=nil
            return result
        end
    end
end

function Telemetry.context(mcp)
    local account
    if G.STEAM and G.STEAM.user and type(G.STEAM.user.getSteamID)=="function" then
        local ok,value=pcall(G.STEAM.user.getSteamID)
        if ok and value~=nil and value~=false then account=tostring(value) end
    end
    -- Private authenticated loopback route only. Python hashes scope locally;
    -- this object must never be included in MCP state, history or tool output.
    return {account=account,profile=tostring(G.SETTINGS and G.SETTINGS.profile or "unknown"),
        instance_id=mcp.instance_id,run_epoch=mcp.run_epoch or 0,run_origin=mcp.run_origin or "unobserved"}
end

return Telemetry
