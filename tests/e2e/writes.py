"""End-to-end test of tokens, reversible actions, drafts, sending and the MCP gate.

Runs on the invented Mail folder, so no real message or Mail.app is touched: the routes that
would ask Mail must refuse, and drafts stay in applemaild's own store.
"""
import argparse, json, os, shutil, sqlite3, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--port", default="0")
a = p.parse_args()

here = os.path.dirname(os.path.abspath(__file__))
fixtures = os.path.join(here, "..", "fixtures")
work = tempfile.mkdtemp(prefix="applemaild-writes-")
root = os.path.join(work, "mail")
subprocess.run([sys.executable, os.path.join(fixtures, "build.py"), "--out", root], check=True, capture_output=True)
data = os.path.join(work, "data")


def make_token(scope=None):
    cmd = [a.binary, "token", "--data", data]
    if scope is not None:
        cmd += ["--scope", scope]
    r = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return r.stdout.strip()


read_tok = make_token("read")
actions_tok = make_token("actions")
send_tok = make_token("send")

srv = Server(a.binary, a.port, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", data, "--no-index"])
c = Checks()


def request(tok, path, method="GET", body=None, headers=None):
    h = {"Authorization": f"Bearer {tok}", **(headers or {})}
    raw = json.dumps(body) if body is not None else None
    st, _, out = srv.raw(path, method=method, body=raw, headers=h)
    try:
        data = json.loads(out) if out else {}
    except ValueError:
        data = {}
    return st, data


def code(answer):
    """(status, error code) of an answer from request()."""
    return answer[0], answer[1].get("error", {}).get("code")


def get(tok, path):
    st, d = request(tok, path)
    if st != 200:
        raise SystemExit(f"GET {path}: {st} {d}")
    return d


def mcp(tok, method, params=None):
    st, d = request(tok, "/mcp", "POST", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    return st, d


def tool_names(tok):
    st, d = mcp(tok, "tools/list")
    return {t["name"] for t in d["result"]["tools"]}


def call_tool(tok, name, arguments):
    st, d = mcp(tok, "tools/call", {"name": name, "arguments": arguments})
    return st, d


try:
    # Token scopes line up: read is enough for reads, actions for drafts/actions, send for send.
    c.eq("read token reads health", request(read_tok, "/v1/health")[0], 200)
    c.eq("read token cannot list drafts", request(read_tok, "/v1/drafts")[0], 403)
    c.eq("read token cannot take an action", request(read_tok, "/v1/actions", "POST", {"id": "0", "action": "read"})[0], 403)
    c.eq("actions token reads health too", request(actions_tok, "/v1/health")[0], 200)
    c.eq("send token reads health too", request(send_tok, "/v1/health")[0], 200)
    c.eq("wrong bearer is refused", request("nope", "/v1/health")[0], 401)
    c.eq("tokens stay the same when asked again", make_token("read"), read_tok)
    c.eq("read token is the default", make_token(None), read_tok)
    bad = subprocess.run([a.binary, "token", "--data", data, "--scope", "nope"], capture_output=True)
    c.eq("an unknown scope is refused", bad.returncode, 1)
    modes = [os.stat(os.path.join(data, f)).st_mode & 0o077 for f in ("token", "token-actions", "token-send")]
    c.eq("token files are for this user only", modes, [0, 0, 0])
    c.eq("the three tokens differ", len({read_tok, actions_tok, send_tok}), 3)
    c.eq("a read token may ask about a job", code(request(read_tok, "/v1/jobs/1")), (404, "not_found"))
    c.eq("a stronger token does not pass the page check", request(send_tok, "/v1/drafts", headers={"Origin": "https://example.com"})[0], 403)

    # Drafts: CRUD, revision conflicts, and no Mail on a test folder.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"from": "a@example.com", "to": "b@example.com", "cc": " c@example.com , d@example.com ", "bcc": "", "subject": "Hello", "body": "line one\nline two"})
    c.eq("draft create: 201", st, 201)
    did = d["id"]
    c.eq("draft create: revision 1", d["revision"], 1)
    c.eq("draft create: state draft", d["state"], "draft")
    c.eq("draft create: keeps body", d["body"], "line one\nline two")
    c.eq("draft create: tidies the address list", d["cc"], "c@example.com,d@example.com")
    c.eq("draft get", get(actions_tok, f"/v1/drafts/{did}")["subject"], "Hello")
    st, d = request(actions_tok, f"/v1/drafts/{did}?rev=1", "PATCH", {"subject": "Changed"})
    c.eq("draft edit: 200 and revision 2", (st, d.get("revision")), (200, 2))
    c.eq("draft edit: changed subject", d["subject"], "Changed")
    c.eq("draft edit: the rest is kept", (d["to"], d["body"]), ("b@example.com", "line one\nline two"))
    c.eq("draft edit: stale revision refused", code(request(actions_tok, f"/v1/drafts/{did}?rev=1", "PATCH", {"subject": "No"})), (409, "stale"))
    c.eq("draft edit: bad header line refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"subject": "a\nb"})[0], 400)
    c.eq("draft edit: a name with the address refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"to": "Someone <b@example.com>"})[0], 400)
    c.eq("draft edit: two senders refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"from": "a@example.com,b@example.com"})[0], 400)
    c.eq("draft edit: not JSON refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", [1, 2])[0], 400)
    c.eq("draft edit: a refused change changed nothing", get(actions_tok, f"/v1/drafts/{did}")["revision"], 2)
    c.eq("draft create: a list that is no list refused", request(actions_tok, "/v1/drafts", "POST", {"to": "not an address"})[0], 400)
    drafts = get(actions_tok, "/v1/drafts")["drafts"]
    c.eq("draft list contains it", [x["id"] for x in drafts], [did])
    c.eq("draft delete", request(actions_tok, f"/v1/drafts/{did}", "DELETE")[0], 200)
    c.eq("draft gone", request(actions_tok, f"/v1/drafts/{did}")[0], 404)
    c.eq("draft delete twice", request(actions_tok, f"/v1/drafts/{did}", "DELETE")[0], 404)
    c.eq("draft edit of none", request(actions_tok, "/v1/drafts/99999", "PATCH", {"subject": "x"})[0], 404)
    c.eq("draft with a name that is no number", request(actions_tok, "/v1/drafts/abc")[0], 404)

    # Sending: every refusal comes before Mail, and the last one is that this is no real mailbox.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"subject": "Send me", "body": "text"})
    did = d["id"]
    c.eq("actions token cannot send", code(request(actions_tok, f"/v1/drafts/{did}/send?confirm=1", "POST", {})), (403, "token_scope"))
    c.eq("read token cannot send", code(request(read_tok, f"/v1/drafts/{did}/send?confirm=1", "POST", {})), (403, "token_scope"))
    c.eq("send needs a confirm", code(request(send_tok, f"/v1/drafts/{did}/send", "POST", {})), (400, "confirm_required"))
    c.eq("send with a stale confirm refuses", code(request(send_tok, f"/v1/drafts/{did}/send?confirm=99", "POST", {})), (409, "stale"))
    c.eq("send without a recipient refuses", code(request(send_tok, f"/v1/drafts/{did}/send?confirm=1", "POST", {})), (400, "bad_request"))
    request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"to": "b@example.com"})
    c.eq("send without a sender refuses", code(request(send_tok, f"/v1/drafts/{did}/send?confirm=2", "POST", {})), (400, "bad_request"))
    request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"from": "a@example.com"})
    c.eq("send on a test folder refuses", code(request(send_tok, f"/v1/drafts/{did}/send?confirm=3", "POST", {}, headers={"Idempotency-Key": "k1"})), (409, "not_real_mailbox"))
    kept = get(actions_tok, f"/v1/drafts/{did}")
    c.eq("a refused send leaves the draft a draft", (kept["state"], kept["revision"]), ("draft", 3))
    c.eq("send of no draft", request(send_tok, "/v1/drafts/99999/send?confirm=1", "POST", {})[0], 404)
    send_draft = did

    # Actions: what is wrong with a request is said first; then that this is no real mailbox,
    # before anything reaches Mail.
    boxes = get(read_tok, "/v1/mailboxes")["mailboxes"]
    msg = get(read_tok, "/v1/messages?limit=1")["messages"][0]
    own = [b for b in boxes if b["account"] == msg["account"]]
    other = [b for b in boxes if b["account"] != msg["account"]]
    elsewhere = [b for b in own if b["id"] != msg["mailbox"] and b["id"] not in msg.get("labels", [])]
    for action in ("read", "unread", "flag", "unflag"):
        c.eq(f"{action} on a test folder refuses", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": action})), (409, "not_real_mailbox"))
    c.eq("an action by row number is the same", code(request(actions_tok, "/v1/actions", "POST", {"id": str(msg["rowid"]), "action": "flag"})), (409, "not_real_mailbox"))
    for action in ("destroy", "delete", "", "FLAG"):
        c.eq(f"action {action!r} is 400", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": action})), (400, "bad_request"))
    c.eq("unknown message is 404", code(request(actions_tok, "/v1/actions", "POST", {"id": "0000000000000000", "action": "read"})), (404, "not_found"))
    c.eq("no message is 404", code(request(actions_tok, "/v1/actions", "POST", {"action": "read"})), (404, "not_found"))
    c.eq("an action that is not JSON is 400", code(request(actions_tok, "/v1/actions", "POST", "flag it")), (400, "bad_request"))
    c.eq("move without a mailbox is 400", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move"})), (400, "bad_request"))
    c.eq("move to no mailbox is 404", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move", "mailbox": "0000000000000000"})), (404, "not_found"))
    c.eq("move to where it is refuses", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move", "mailbox": msg["mailbox"]})), (409, "already_there"))
    c.ok("the invented mail has a second account and a second mailbox", bool(other) and bool(elsewhere))
    if other:
        c.eq("move to another account is 400", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move", "mailbox": other[0]["id"]})), (400, "cross_account"))
    if elsewhere:
        c.eq("a good move on a test folder refuses", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move", "mailbox": elsewhere[0]["id"]})), (409, "not_real_mailbox"))
        c.eq("a mailbox by row number is the same", code(request(actions_tok, "/v1/actions", "POST", {"id": msg["id"], "action": "move", "mailbox": str(elsewhere[0]["rowid"])})), (409, "not_real_mailbox"))
    trashed = get(read_tok, "/v1/messages?role=trash&limit=1")["messages"]
    if trashed:
        c.eq("trash of what is in Trash refuses", code(request(actions_tok, "/v1/actions", "POST", {"id": trashed[0]["id"], "action": "trash"})), (409, "already_there"))
    # Whatever the action, on whatever message: a test folder never gets as far as a job.
    answers = set()
    for m in get(read_tok, "/v1/messages?limit=40")["messages"]:
        for action in ("trash", "archive", "read"):
            st, d = request(actions_tok, "/v1/actions", "POST", {"id": m["id"], "action": action})
            answers.add((st, d.get("error", {}).get("code")))
    c.ok("no action on a test folder is ever queued", answers <= {(409, "not_real_mailbox"), (409, "already_there"), (404, "no_destination"), (409, "not_possible")}, str(answers))
    c.eq("and so there is no job", request(actions_tok, "/v1/jobs/1")[0], 404)
    c.eq("a route that changes takes no other method", request(actions_tok, "/v1/actions")[0] in (404, 405), True)

    # MCP follows the token: read sees reads only, actions adds drafts/actions, never send here.
    names = tool_names(read_tok)
    c.ok("MCP read token: no action tool", "mail_action" not in names and "mail_draft_new" not in names and "mail_send_draft" not in names, str(sorted(names)))
    c.ok("MCP read token: read tools are there", {"mail_search", "mail_read", "mail_list", "mail_folders"} <= names)
    st, d = call_tool(read_tok, "mail_draft_new", {"to": "b@example.com"})
    c.ok("MCP read token: draft tool is refused", "error" in d, str(d))
    names = tool_names(actions_tok)
    c.ok("MCP actions token: actions and drafts are listed", {"mail_action", "mail_draft_new", "mail_drafts", "mail_draft_edit", "mail_draft_delete"} <= names, str(sorted(names)))
    c.ok("MCP actions token: send is not listed", "mail_send_draft" not in names)
    st, d = call_tool(actions_tok, "mail_draft_new", {"to": "b@example.com", "subject": "From an agent", "body": "draft body"})
    c.eq("MCP actions token: draft created", (st, d["result"]["isError"]), (200, False))
    made = json.loads(d["result"]["content"][0]["text"])
    c.eq("MCP draft has the subject", made["subject"], "From an agent")
    st, d = call_tool(actions_tok, "mail_draft", {"id": str(made["id"])})
    c.eq("MCP draft read back", json.loads(d["result"]["content"][0]["text"])["body"], "draft body")
    st, d = call_tool(actions_tok, "mail_draft_edit", {"id": str(made["id"]), "subject": "Edited by an agent"})
    c.eq("MCP draft edit", (st, d["result"]["isError"], json.loads(d["result"]["content"][0]["text"])["revision"]), (200, False, 2))
    st, d = call_tool(actions_tok, "mail_drafts", {})
    c.ok("MCP draft list contains it", made["id"] in [x["id"] for x in json.loads(d["result"]["content"][0]["text"])["drafts"]])
    st, d = call_tool(actions_tok, "mail_job", {"id": "999"})
    c.eq("MCP unknown job is an error", d["result"]["isError"], True)
    st, d = call_tool(actions_tok, "mail_action", {"id": msg["id"], "action": "flag"})
    c.eq("MCP action on a test folder is an error", d["result"]["isError"], True)
    st, d = call_tool(actions_tok, "mail_draft_delete", {"id": str(made["id"])})
    c.eq("MCP draft delete", (st, d["result"]["isError"]), (200, False))
    st, d = call_tool(actions_tok, "mail_draft", {"id": str(made["id"])})
    c.eq("MCP deleted draft is gone", d["result"]["isError"], True)
    st, d = call_tool(actions_tok, "mail_send_draft", {"id": str(made["id"]), "confirm": 1})
    c.ok("MCP actions token: send call refused", "error" in d, str(d))
    names = tool_names(send_tok)
    c.ok("MCP send token on a normal server: still no send tool", "mail_send_draft" not in names, str(sorted(names)))

    st, d = mcp(read_tok, "initialize", {"protocolVersion": "2025-06-18"})
    said = d["result"]["instructions"]
    c.ok("MCP read instructions say read-only", "Read-only" in said and "Nothing here can send, move, delete or mark mail" in said, said)
    st, d = mcp(actions_tok, "initialize", {"protocolVersion": "2025-06-18"})
    said = d["result"]["instructions"]
    c.ok("MCP actions instructions do not say read-only", "Read-only" not in said and "Nothing here can" not in said and "mail_action" in said, said)
    c.ok("MCP actions instructions do not offer sending", "DANGER" not in said and "mail_send_draft" not in said, said)
    st, d = mcp(send_tok, "initialize", {"protocolVersion": "2025-06-18"})
    c.ok("MCP send token on a normal server: no word of sending", "mail_send_draft" not in d["result"]["instructions"])
    st, d = call_tool(send_tok, "mail_send_draft", {"id": str(send_draft), "confirm": 3})
    c.ok("MCP send token on a normal server: send call refused", "error" in d, str(d))
    st, d = call_tool(actions_tok, "mail_draft_new", {"to": "Someone <b@example.com>"})
    c.eq("MCP draft with a bad address is an error", d["result"]["isError"], True)
    st, d = call_tool(actions_tok, "mail_action", {"id": msg["id"], "action": "delete"})
    c.eq("MCP delete is no action", d["result"]["isError"], True)
finally:
    srv.stop()

# A send that was in flight when the server stopped: nobody knows whether Mail sent it. The store
# is applemaild's own, so the test may put a draft in that state by hand.
db = sqlite3.connect(os.path.join(data, "store.db"))
db.execute("UPDATE drafts SET state = 'sending', send_key = 'k-flight' WHERE id = ?", (send_draft,))
db.commit()
db.close()

# The dangerous flag turns on the send tool for a send token only.
srv = Server(a.binary, 0, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", data, "--no-index", "--dangerously-allow-mcp-send"])
try:
    d = get(actions_tok, f"/v1/drafts/{send_draft}")
    c.eq("drafts are kept over a restart", (d["subject"], d["to"], d["from"]), ("Send me", "b@example.com", "a@example.com"))
    c.eq("an interrupted send is unknown after a restart", d["state"], "unknown")
    c.ok("and says to look before sending again", "Sent" in d["error"], d["error"])
    c.eq("an unknown send cannot be changed", code(request(actions_tok, f"/v1/drafts/{send_draft}", "PATCH", {"subject": "x"})), (409, "not_editable"))
    c.eq("an unknown send cannot be deleted", code(request(actions_tok, f"/v1/drafts/{send_draft}", "DELETE")), (409, "not_deletable"))
    c.eq("an unknown send is not sent again", code(request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {}, headers={"Idempotency-Key": "another"})), (409, "not_sendable"))
    c.eq("nor without a key", code(request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {})), (409, "not_sendable"))
    st, d = request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {}, headers={"Idempotency-Key": "k-flight"})
    c.eq("the same key again says how it stands", (st, d.get("duplicate"), d.get("draft", {}).get("state")), (200, True, "unknown"))

    names = tool_names(read_tok)
    c.ok("MCP dangerous server: read token still has no send tool", "mail_send_draft" not in names and "mail_action" not in names)
    names = tool_names(actions_tok)
    c.ok("MCP dangerous server: actions token still has no send tool", "mail_send_draft" not in names and "mail_action" in names)
    names = tool_names(send_tok)
    c.ok("MCP dangerous server: send token sees send tool", "mail_send_draft" in names, str(sorted(names)))
    st, d = mcp(send_tok, "initialize", {"protocolVersion": "2025-06-18"})
    c.ok("MCP dangerous server: instructions warn DANGER", "DANGER" in d["result"]["instructions"])
    st, d = mcp(actions_tok, "initialize", {"protocolVersion": "2025-06-18"})
    c.ok("MCP dangerous server: actions token instructions do not", "DANGER" not in d["result"]["instructions"])
    st, d = mcp(read_tok, "initialize", {"protocolVersion": "2025-06-18"})
    c.ok("MCP dangerous server: read token instructions do not", "DANGER" not in d["result"]["instructions"])
    st, d = call_tool(actions_tok, "mail_send_draft", {"id": "1", "confirm": 1})
    c.ok("MCP dangerous server: actions token cannot call send", "error" in d, str(d))
    st, made = request(actions_tok, "/v1/drafts", "POST", {"from": "a@example.com", "to": "b@example.com", "subject": "By tool"})
    st, d = call_tool(send_tok, "mail_send_draft", {"id": str(made["id"]), "confirm": 1})
    said = json.loads(d["result"]["content"][0]["text"]) if "result" in d else {}
    c.eq("MCP dangerous server: send still refuses on a test folder", (d.get("result", {}).get("isError"), said.get("error", {}).get("code")), (True, "not_real_mailbox"))
    st, d = call_tool(send_tok, "mail_send_draft", {"id": str(made["id"]), "confirm": 7})
    said = json.loads(d["result"]["content"][0]["text"]) if "result" in d else {}
    c.eq("MCP dangerous server: a wrong confirm is stale", said.get("error", {}).get("code"), "stale")
    log = open(srv.log.name).read()
    c.ok("the dangerous flag is said aloud at the start", "WARNING" in log and "--dangerously-allow-mcp-send" in log)
finally:
    srv.stop()
    shutil.rmtree(work, ignore_errors=True)
c.done("writes")
