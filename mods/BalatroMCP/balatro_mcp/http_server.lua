local socket = require("socket")

local HttpServer = {}
HttpServer.__index = HttpServer

local DEFAULT_HOST = "127.0.0.1"
local DEFAULT_PORT = 8080
local MAX_CLIENTS_PER_TICK = 8
local MAX_READS_PER_TICK = 16
local MAX_BODY = 65536
local MAX_CLIENTS = 32
local SECTIONS={all=true,deck=true,hand_levels=true,run_setup=true,economy=true,collection=true,progress=true}

local function response_options(request)
    local view=request.headers["x-balatro-view"] or "full"
    local section=request.headers["x-balatro-section"] or "all"
    if not ({full=true,compact=true,receipt=true})[view] or not SECTIONS[section] then return nil end
    return {detail=view=="full" and "full" or "compact",section=section,receipt_only=view=="receipt"}
end

local STATUS_TEXT = {
    [200] = "OK",
    [401] = "Unauthorized",
    [403] = "Forbidden",
    [413] = "Payload Too Large",
    [400] = "Bad Request",
    [404] = "Not Found",
    [405] = "Method Not Allowed",
    [409] = "Conflict",
    [500] = "Internal Server Error",
    [503] = "Service Unavailable",
}

local function now()
    if love and love.timer and love.timer.getTime then
        return love.timer.getTime()
    end
    return os.time()
end

local function lower(value)
    return string.lower(value or "")
end

local function trim(value)
    return (value or ""):gsub("^%s+", ""):gsub("%s+$", "")
end

local function split_path(path)
    local clean = path or "/"
    local question = clean:find("?", 1, true)
    if question then
        clean = clean:sub(1, question - 1)
    end
    if clean == "" then
        clean = "/"
    end
    return clean
end

local function envelope_ok(data)
    return {
        ok = true,
        data = data or {},
    }
end

local function envelope_error(code, message, details, retryable)
    return {
        ok = false,
        error = {
            code = code or "internal_error",
            message = message or "Request failed.",
            details = details,
            retryable = retryable and true or false,
        },
    }
end

local function parse_request(raw)
    local header_end = raw:find("\r\n\r\n", 1, true)
    if not header_end then
        return nil
    end

    local header_text = raw:sub(1, header_end - 1)
    local body_start = header_end + 4
    local lines = {}
    for line in (header_text .. "\r\n"):gmatch("(.-)\r\n") do
        lines[#lines + 1] = line
    end

    local method, path = (lines[1] or ""):match("^(%S+)%s+(%S+)%s+HTTP/%d%.%d$")
    if not method or not path then
        return nil, "invalid_request"
    end

    local headers = {}
    for i = 2, #lines do
        local key, value = lines[i]:match("^([^:]+):%s*(.*)$")
        if key then
            headers[lower(trim(key))] = trim(value)
        end
    end

    if headers["transfer-encoding"] then return nil, "unsupported_transfer_encoding" end
    local content_length = tonumber(headers["content-length"] or "0")
    if not content_length or content_length < 0 or content_length % 1 ~= 0 or content_length > MAX_BODY then return nil, "invalid_content_length" end
    local available = #raw - body_start + 1
    if available < content_length then
        return nil
    end

    local body = raw:sub(body_start, body_start + content_length - 1)
    return {
        method = method,
        path = split_path(path),
        headers = headers,
        body = body,
        consumed = body_start + content_length - 1,
    }
end

function HttpServer.new(mcp, options)
    options = options or {}
    local self = setmetatable({
        mcp = mcp,
        host = DEFAULT_HOST,
        token = assert(options.token, "Private API token is required"),
        port = options.port or DEFAULT_PORT,
        clients = {},
        started_at = now(),
        last_error = nil,
        timing = {count=0,total_ms=0,max_ms=0},
    }, HttpServer)

    local server, err = socket.bind(self.host, self.port)
    if not server then
        self.last_error = err or "socket_bind_failed"
        return self
    end

    server:settimeout(0)
    self.server = server
    return self
end

function HttpServer:close_client(client_state)
    if client_state and client_state.socket then
        pcall(function()
            client_state.socket:close()
        end)
    end
end

function HttpServer:write_response(client_state, status, payload)
    local ok, body = pcall(self.mcp.JSON.encode, payload)
    if not ok or type(body) ~= "string" then
        self.last_error = "response_encoding_failed"
        status = 500
        -- Keep this fallback independent of the encoder that just failed.
        -- The native action/receipt is retained; clients must query its ID.
        body = '{"ok":false,"error":{"code":"response_encoding_failed","message":"Bridge response could not be encoded; query the original action receipt before any retry.","retryable":false}}'
    end
    client_state.keep_alive=client_state.keep_alive and status==200
    local response = table.concat({
        "HTTP/1.1 " .. tostring(status) .. " " .. (STATUS_TEXT[status] or "OK"),
        "Content-Type: application/json; charset=utf-8",
        "Content-Length: " .. tostring(#body),
        "Connection: " .. (client_state.keep_alive and "keep-alive" or "close"),
        "Cache-Control: no-store",
        "",
        body,
    }, "\r\n")
    client_state.output = response
    client_state.sent = 0
    client_state.responding = true
end

function HttpServer:health_payload()
    return {
        service = "balatro-mcp",
        version = self.mcp.version or "0.0.0",
        host = self.host,
        port = self.port,
        uptime_seconds = math.max(0, now() - self.started_at),
        state_available = self.mcp.state ~= nil,
        actions_available = self.mcp.actions ~= nil,
        last_error = self.last_error and "bridge_error" or nil,
        capabilities = {receipt_progress=true,state_views=true},
        performance = {request_count=self.timing.count,request_total_ms=self.timing.total_ms,request_max_ms=self.timing.max_ms},
    }
end

function HttpServer:state_payload(options)
    if self.mcp.state and self.mcp.state.build_state then
        return self.mcp.state.build_state(self.mcp,options)
    end

    return {
        state_version = 1,
        screen = "UNKNOWN",
        available_actions = {},
        actions = {},
        message = "State module is not loaded yet.",
    }
end

function HttpServer:available_actions_payload()
    local state = self:state_payload()
    return {
        actions = state.actions or {},
        available_actions = state.available_actions or {},
        state_token = state.state_token,
        pending_action = state.pending_action,
        tutorial = state.tutorial,
        readiness = state.readiness,
    }
end

function HttpServer:action_payload(request)
    if not self.mcp.actions or not self.mcp.actions.execute then
        return 503, envelope_error("actions_unavailable", "Action module is not loaded yet.", nil, true)
    end

    local body = {}
    if request.body and request.body ~= "" then
        local ok_decode, decoded = pcall(self.mcp.JSON.decode, request.body)
        if not ok_decode or type(decoded) ~= "table" then return 400, envelope_error("invalid_json", "Expected a JSON object") end
        body = decoded
    end

    local result, action_error = self.mcp.actions.execute(self.mcp, body or {},response_options(request))
    if not result and action_error then
        return action_error.status or 409, envelope_error(
            action_error.code,
            action_error.message,
            action_error.details,
            action_error.retryable
        )
    end

    return 200, envelope_ok(result)
end

function HttpServer:handle_request(request)
    local host = lower(request.headers["host"])
    if host ~= "127.0.0.1:" .. tostring(self.port) and host ~= "localhost:" .. tostring(self.port) then
        return 403, envelope_error("forbidden", "Invalid local host")
    end
    if request.headers["origin"] and request.headers["origin"] ~= "http://127.0.0.1:" .. tostring(self.port) then
        return 403, envelope_error("forbidden", "Invalid origin")
    end
    if request.headers["authorization"] ~= "Bearer " .. self.token then return 401, envelope_error("unauthorized", "Authentication required") end
    local options=response_options(request)
    if not options then return 400,envelope_error("invalid_view","Unknown response view or section") end
    if request.method == "POST" and not lower(request.headers["content-type"]):match("^application/json") then return 400, envelope_error("invalid_content_type", "Expected JSON") end
    local id = request.path:match("^/action%-result/([A-Za-z0-9_-]+)$")
    if request.method == "GET" and id then
        local result, err = self.mcp.actions.result(self.mcp, id,options)
        if not result then return err.status, envelope_error(err.code, err.message, err.details, false) end
        return 200, envelope_ok(result)
    end
    if request.method == "GET" and request.path == "/history" then return 200, envelope_ok(self.mcp.actions.history(self.mcp)) end
    local route = request.method .. " " .. request.path

    -- GET /health
    if route == "GET /health" then
        return 200, envelope_ok(self:health_payload())
    end

    -- GET /state
    if route == "GET /state" then
        if options.receipt_only then return 400,envelope_error("invalid_view","Receipt view requires an action receipt") end
        return 200, envelope_ok(self:state_payload(options))
    end

    if route == "GET /context" then return 200,envelope_ok(self.mcp.telemetry.context(self.mcp)) end

    if route == "GET /achievements" then
        local state=self:state_payload({detail="compact"})
        return 200,envelope_ok({state_token=state.state_token,state_version=state.state_version,mod_version=self.mcp.version,
            achievements=self.mcp.library.achievements(self.mcp)})
    end

    -- GET /actions/available
    if route == "GET /actions/available" then
        return 200, envelope_ok(self:available_actions_payload())
    end

    -- POST /action
    if route == "POST /action" then
        return self:action_payload(request)
    end

    if request.path == "/health" or request.path == "/state" or request.path == "/achievements" or request.path == "/context" or
        request.path == "/actions/available" or request.path == "/action" then
        return 405, envelope_error("method_not_allowed", "HTTP method is not allowed for this route.")
    end

    return 404, envelope_error("not_found", "Unknown route.")
end

function HttpServer:handle_client(client_state)
    local request, parse_error = parse_request(client_state.buffer)
    if parse_error then
        self:write_response(client_state, 400, envelope_error(parse_error, "Malformed HTTP request."))
        return true
    end
    if not request then
        return false
    end

    client_state.buffer=client_state.buffer:sub(request.consumed+1)
    client_state.keep_alive=lower(request.headers["connection"])=="keep-alive"
    local started=now()
    local ok, status, payload = pcall(function()
        local response_status, response_payload = self:handle_request(request)
        return response_status, response_payload
    end)
    if ok then
        -- Authenticated loopback metadata only. The Python transport removes
        -- this field before any MCP response, projection, or journal storage.
        if status==200 and payload.data and self.mcp.telemetry and request.headers["x-balatro-context"]=="bundled" and request.path~="/health" and request.path~="/context" then
            local ok_context,context=pcall(self.mcp.telemetry.context,self.mcp)
            if ok_context and type(context)=="table" then payload.data._context=context end
        end
        self:write_response(client_state, status, payload)
    else
        self.last_error = tostring(status)
        self:write_response(client_state, 500, envelope_error("internal_error", "Local bridge failed; query the action receipt before any retry.", nil, false))
    end
    local elapsed=math.max(0,(now()-started)*1000)
    self.timing.count=self.timing.count+1
    self.timing.total_ms=self.timing.total_ms+elapsed
    self.timing.max_ms=math.max(self.timing.max_ms,elapsed)

    return true
end

function HttpServer:accept_clients()
    if not self.server then
        return
    end

    for _ = 1, MAX_CLIENTS_PER_TICK do
        local client = self.server:accept()
        if not client then
            return
        end

        client:settimeout(0)
        if #self.clients >= MAX_CLIENTS then client:close(); return end
        self.clients[#self.clients + 1] = {
            socket = client,
            buffer = "",
            accepted_at = now(),
        }
    end
end

function HttpServer:read_clients()
    for index = #self.clients, 1, -1 do
        local client_state = self.clients[index]
        if client_state.responding then
            local sent, err, partial = client_state.socket:send(client_state.output, client_state.sent + 1)
            client_state.sent = sent or partial or client_state.sent
            local expired=now()-client_state.accepted_at>5
            if client_state.sent >= #client_state.output and client_state.keep_alive and not err and not expired then
                client_state.output,client_state.sent,client_state.responding=nil,0,false
                client_state.accepted_at=now()
            elseif client_state.sent >= #client_state.output or (err and err ~= "timeout") or expired then
                self:close_client(client_state)
                table.remove(self.clients, index)
            end
        else
        for _ = 1, MAX_READS_PER_TICK do
            local data, err, partial = client_state.socket:receive("*a")
            local chunk = data or partial
            if chunk and chunk ~= "" then
                client_state.buffer = client_state.buffer .. chunk
                if #client_state.buffer > MAX_BODY + 8192 then self:close_client(client_state); client_state.oversized = true; break end
            end
            if err == "timeout" then
                break
            end
            if err == "closed" then
                client_state.peer_closed=true
                break
            end
            if not err then
                break
            end
        end

        local done = false
        if client_state.oversized then
            self:close_client(client_state)
            table.remove(self.clients, index)
        else
        if client_state.buffer ~= "" then
            done = self:handle_client(client_state)
        end

        if (not client_state.responding and (done or client_state.peer_closed)) or now() - client_state.accepted_at > 5 then
            self:close_client(client_state)
            table.remove(self.clients, index)
        end
        end
        end
    end
end

function HttpServer:update()
    self:accept_clients()
    self:read_clients()
end

return HttpServer
