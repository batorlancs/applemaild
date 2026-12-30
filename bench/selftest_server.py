#!/usr/bin/env python3
"""A stand-in server with invented mail, for selftest.py. It speaks MCP on stdio
(`selftest_server.py mcp`) or applemaild's HTTP routes (`selftest_server.py http PORT`).
"""

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOPICS = ["meeting", "invoice", "holiday", "update"]
MAIL = [
    {
        "id": 1000 + n,
        "subject": f"Invented {TOPICS[n % 4]} number {n}",
        "sender": f"person{n % 7}@example.invalid",
        "body": f"Invented body {n}. " + ("The meeting moved. " if n % 3 == 0 else "Nothing here. "),
    }
    for n in range(120)
]
ACCOUNTS = [{"id": "a1", "name": "Invented One"}, {"id": "a2", "name": "Invented Two"}]


def listing(limit):
    return [{k: m[k] for k in ("id", "subject", "sender")} for m in MAIL[-limit:][::-1]]


def search(word, field, limit):
    found = [m for m in MAIL if word.lower() in m[field].lower()]
    return [{k: m[k] for k in ("id", "subject", "sender")} for m in found[:limit]], len(found)


def tool(name, description=""):
    properties = {
        "list_accounts": {},
        "get_emails": {"limit": {"type": "integer"}},
        "get_email": {"message_id": {"type": "integer"}},
        "search": {"query": {}, "scope": {}, "limit": {}},
        "slow": {},
        "broken": {},
        "send_email": {},
    }[name]
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties}}


def call(name, args):
    if name == "list_accounts":
        return ACCOUNTS
    if name == "get_emails":
        return listing(args.get("limit", 50))
    if name == "get_email":
        return next(m for m in MAIL if m["id"] == args["message_id"])
    if name == "search":
        field = "subject" if args.get("scope") == "subject" else "body"
        return search(args["query"], field, args.get("limit", 20))[0]
    if name == "slow":
        time.sleep(5)
        return []
    if name == "broken":
        return {"success": False, "error": "invented failure"}
    raise KeyError(name)


def mcp():
    for line in sys.stdin:
        message = json.loads(line)
        if "id" not in message:
            continue
        method, params = message["method"], message.get("params", {})
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "selftest", "version": "0.0.1"}}
        elif method == "tools/list":
            names = ["list_accounts", "get_emails", "get_email", "search", "slow", "broken",
                     "send_email"]
            result = {"tools": [tool(n) for n in names]}
        elif method == "tools/call":
            payload = call(params["name"], params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        else:
            result = {}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n")
        sys.stdout.flush()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        status, payload = 200, None
        if url.path == "/v1/accounts":
            payload = {"accounts": ACCOUNTS}
        elif url.path == "/v1/messages":
            payload = {"messages": listing(int(query.get("limit", 50)))}
        elif url.path.startswith("/v1/messages/"):
            found = [m for m in MAIL if str(m["id"]) == url.path.rsplit("/", 1)[1]]
            status, payload = (200, found[0]) if found else (404, {"error": "no such message"})
        elif url.path == "/v1/search":
            field = "subject" if query.get("in") == "subject" else "body"
            results, total = search(query.get("q", ""), field, int(query.get("limit", 50)))
            payload = {"results": results, "total": total}
        else:
            status, payload = 404, {"error": "no such route"}
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if sys.argv[1] == "mcp":
        mcp()
    else:
        ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()
