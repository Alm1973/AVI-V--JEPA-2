"""Connections AVI made for itself: any MCP server, by command or by URL.

Tokens he gives it stay in its own vault file here, in its home. The MCP protocol
is small enough to speak directly, so nothing needs to be installed to use it.
"""
import json
import os
import subprocess
import urllib.request

PROTOCOL = "2025-06-18"
INIT = {"protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "avi", "version": "1"}}


class ConnectorError(Exception):
    pass


def _result(reply):
    if "error" in reply:
        raise ConnectorError(str(reply["error"])[:500])
    return reply.get("result")


class Stdio:
    """A server that's a command AVI starts for the length of one call."""

    def __init__(self, command, env=None, timeout=60.0):
        self.command, self.env, self.timeout = command, env or {}, timeout

    def session(self, method, params):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": method, "params": params}]
        data = "".join(json.dumps(m) + "\n" for m in msgs)
        env = dict(os.environ, **self.env)
        try:
            p = subprocess.run(self.command, input=data, text=True, shell=True, env=env,
                               capture_output=True, timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise ConnectorError(f"no answer in {self.timeout:.0f} s")
        for line in p.stdout.splitlines():
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            if reply.get("id") == 2:
                return _result(reply)
        raise ConnectorError((p.stderr or "no answer from the server").strip()[-500:])


class Http:
    """A server at a URL, over MCP's plain HTTP transport."""

    def __init__(self, url, token=None, timeout=60.0, urlopen=None):
        self.url, self.token, self.timeout = url, token, timeout
        self.urlopen = urlopen or urllib.request.urlopen

    def _post(self, msg, session=None):
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if session:
            headers["Mcp-Session-Id"] = session
        req = urllib.request.Request(self.url, data=json.dumps(msg).encode(), headers=headers)
        with self.urlopen(req, timeout=self.timeout) as r:
            body = r.read().decode(errors="replace")
            sid = r.headers.get("Mcp-Session-Id") if r.headers else None
        if not body.strip():
            return None, sid
        for line in body.splitlines():
            if line.startswith("data:"):
                body = line[5:]
        return json.loads(body), sid

    def session(self, method, params):
        _, sid = self._post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                             "params": INIT})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
        reply, _ = self._post({"jsonrpc": "2.0", "id": 2, "method": method,
                               "params": params}, sid)
        return _result(reply or {})


class Connectors:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "connectors.json")
        self.vault = os.path.join(folder, "vault.json")

    def _read(self, path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _write(self, path, data):
        with open(path, "w") as f:
            json.dump(data, f, indent=1)

    def _server(self, spec):
        token = self._read(self.vault).get(spec.get("name"))
        if spec.get("url"):
            return Http(spec["url"], token=token)
        env = dict(spec.get("env") or {})
        if token and spec.get("token_env"):
            env[spec["token_env"]] = token
        return Stdio(spec["command"], env=env)

    def connect(self, name, command=None, url=None, token=None, token_env=None, env=None):
        """Add one and list its tools. Returns the tool names."""
        if not (command or url):
            raise ConnectorError("give a command or a url")
        spec = {"name": name, "command": command, "url": url,
                "token_env": token_env, "env": env}
        if token:
            vault = self._read(self.vault)
            vault[name] = token
            self._write(self.vault, vault)
        tools = (self._server(spec).session("tools/list", {}) or {}).get("tools", [])
        spec["tools"] = [{"name": t["name"], "description": str(t.get("description"))[:200],
                          "args": list((t.get("inputSchema") or {}).get("properties", {}))}
                         for t in tools]
        all_specs = self._read(self.path)
        all_specs[name] = spec
        self._write(self.path, all_specs)
        return [t["name"] for t in spec["tools"]]

    def call(self, name, tool, args=None):
        spec = self._read(self.path).get(name)
        if spec is None:
            raise ConnectorError(f"no connector called {name}")
        result = self._server(spec).session("tools/call",
                                            {"name": tool, "arguments": args or {}}) or {}
        parts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        return "\n".join(parts) or json.dumps(result)[:2000]

    def drop(self, name):
        specs = self._read(self.path)
        vault = self._read(self.vault)
        gone = specs.pop(name, None) is not None
        vault.pop(name, None)
        self._write(self.path, specs)
        self._write(self.vault, vault)
        return gone

    def words(self):
        out = []
        for name, spec in self._read(self.path).items():
            tools = ", ".join(t["name"] for t in spec.get("tools", [])[:12])
            out.append(f"{name}: {tools or 'no tools listed'}")
        return out
