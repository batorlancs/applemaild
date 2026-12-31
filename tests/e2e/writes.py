"""End-to-end test of tokens, reversible actions, drafts, sending and the MCP gate.

Runs on the invented Mail folder, so no real message or Mail.app is touched: the routes that
would ask Mail must refuse, and drafts stay in applemaild's own store.
"""
import argparse, json, os, shutil, socket, sqlite3, subprocess, sys, tempfile, time, urllib.parse
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, EventStream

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


def send_bytes(tok, path, raw, method="POST"):
    st, _, out = srv.raw(path, method=method, body=raw, headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/octet-stream"})
    try:
        return st, json.loads(out) if out else {}
    except ValueError:
        return st, {}


def get_bytes(tok, path):
    st, _, out = srv.raw(path, headers={"Authorization": f"Bearer {tok}"})
    return st, out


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
    c.eq("draft create: tidies the address list", d["cc"], "c@example.com, d@example.com")
    c.eq("draft create: a new message with no files", (d["kind"], d.get("message"), d["files"]), ("new", None, []))
    c.eq("draft get", get(actions_tok, f"/v1/drafts/{did}")["subject"], "Hello")
    st, d = request(actions_tok, f"/v1/drafts/{did}?rev=1", "PATCH", {"subject": "Changed"})
    c.eq("draft edit: 200 and revision 2", (st, d.get("revision")), (200, 2))
    c.eq("draft edit: changed subject", d["subject"], "Changed")
    c.eq("draft edit: the rest is kept", (d["to"], d["body"]), ("b@example.com", "line one\nline two"))
    c.eq("draft edit: stale revision refused", code(request(actions_tok, f"/v1/drafts/{did}?rev=1", "PATCH", {"subject": "No"})), (409, "stale"))
    c.eq("draft edit: bad header line refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"subject": "a\nb"})[0], 400)
    c.eq("draft edit: two addresses for one name refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"to": "Someone <b@example.com> <x@example.com>"})[0], 400)
    c.eq("draft edit: a name that breaks out of its quotes refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"to": "\"Some\"one, x@example.com\" <b@example.com>"})[0], 400)
    c.eq("draft edit: what a draft is cannot be changed", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"kind": "reply", "message": "1"})[0], 400)
    c.eq("draft edit: two senders refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", {"from": "a@example.com,b@example.com"})[0], 400)
    c.eq("draft edit: not JSON refused", request(actions_tok, f"/v1/drafts/{did}", "PATCH", [1, 2])[0], 400)
    c.eq("draft edit: a refused change changed nothing", get(actions_tok, f"/v1/drafts/{did}")["revision"], 2)
    c.eq("draft create: a list that is no list refused", request(actions_tok, "/v1/drafts", "POST", {"to": "not an address"})[0], 400)
    drafts = get(actions_tok, "/v1/drafts")["drafts"]
    c.eq("draft list contains it", [x["id"] for x in drafts], [did])
    c.eq("draft delete", request(actions_tok, f"/v1/drafts/{did}", "DELETE")[0], 200)
    c.eq("draft gone", request(actions_tok, f"/v1/drafts/{did}")[0], 404)
    c.eq("draft delete twice", request(actions_tok, f"/v1/drafts/{did}", "DELETE")[0], 404)
    # What a request holds and the server does not take is refused by name, and changes nothing. A
    # recipient that is dropped without a word means a mail to the wrong people.
    strict = {"to": "keep@example.com", "cc": "also@example.com", "subject": "Strict"}
    st, d = request(actions_tok, "/v1/drafts", "POST", strict); sid = d["id"]
    before = len(get(actions_tok, "/v1/drafts")["drafts"])
    for field, value in (("to", ["new@example.com"]), ("cc", ["new@example.com"]), ("bcc", {"a": 1}), ("from", 5), ("subject", True), ("body", ["text"]), ("cc", None), ("too", "new@example.com"), ("To", "new@example.com"), ("files", [])):
        for what, path, method in (("edit", f"/v1/drafts/{sid}", "PATCH"), ("create", "/v1/drafts", "POST")):
            st, d = request(actions_tok, path, method, {field: value})
            c.ok(f"draft {what}: {field}={value!r} is refused by name", st == 400 and f"'{field}'" in d["error"]["message"], f"{st} {d}")
        st, d = call_tool(actions_tok, "mail_draft_edit", {"id": str(sid), field: value})
        c.ok(f"MCP draft edit: {field}={value!r} is refused", d.get("result", {}).get("isError") is True, str(d))
    c.eq("draft: a field given twice is refused", send_bytes(actions_tok, f"/v1/drafts/{sid}", b'{"to":"a@example.com","to":"b@example.com"}', "PATCH")[0], 400)
    after = get(actions_tok, f"/v1/drafts/{sid}")
    c.eq("a refused edit changes nothing", (after["to"], after["cc"], after["subject"], after["revision"]), (*strict.values(), 1))
    c.eq("a refused draft is not made", len(get(actions_tok, "/v1/drafts")["drafts"]), before)
    for bad in ({"id": 5, "action": "read"}, {"id": "5", "action": ["read"]}, {"id": "5", "action": "read", "mailbox": 1}, {"id": "5", "action": "read", "folder": "x"}):
        c.eq(f"an action with {bad} is refused", code(request(actions_tok, "/v1/actions", "POST", bad)), (400, "bad_request"))
    st, d = call_tool(read_tok, "mail_list", {"role": ["inbox"]})
    c.ok("MCP: a filter that is a list is refused, not left out", d.get("result", {}).get("isError") is True, str(d)[:200])
    # A misspelled `rev` would skip the check that nobody changed the draft meanwhile.
    for q, name in (("revision=1", "revision"), ("rev=", "rev"), ("rev=one", "rev"), ("rev=1&rev=2", "rev")):
        st, d = request(actions_tok, f"/v1/drafts/{sid}?{q}", "PATCH", {"subject": "No"})
        c.ok(f"draft edit: ?{q} is refused by name", st == 400 and f"'{name}'" in d["error"]["message"], f"{st} {d}")
        c.eq(f"draft file: ?{q} is refused", send_bytes(actions_tok, f"/v1/drafts/{sid}/files?name=a.txt&{q}", b"x")[0], 400)
    c.eq("draft delete: takes no rev, and says so", request(actions_tok, f"/v1/drafts/{sid}?rev=9", "DELETE")[0], 400)
    c.eq("draft send: a misspelled confirm is refused", request(send_tok, f"/v1/drafts/{sid}/send?confirm=1&confrim=1", "POST", {})[0], 400)
    st, d = call_tool(actions_tok, "mail_draft_delete", {"id": str(sid), "rev": 9})
    c.ok("MCP draft delete: an argument it does not take is refused", d.get("result", {}).get("isError") is True, str(d))
    c.eq("none of these changed the draft", get(actions_tok, f"/v1/drafts/{sid}"), after)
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
    st, d = call_tool(actions_tok, "mail_draft_new", {"to": "Someone <b@example.com> <x@example.com>"})
    c.eq("MCP draft with a bad address is an error", d["result"]["isError"], True)
    st, d = call_tool(actions_tok, "mail_action", {"id": msg["id"], "action": "delete"})
    c.eq("MCP delete is no action", d["result"]["isError"], True)

    # Recipients with names.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"to": "Ann Lee <b@example.com>,  \"Lee, Bo\" <c@example.com> , d@example.com", "cc": "<e@example.com>"})
    c.eq("names: kept with their addresses", (st, d.get("to"), d.get("cc")), (201, 'Ann Lee <b@example.com>, "Lee, Bo" <c@example.com>, d@example.com', "e@example.com"))
    st, again = request(actions_tok, f"/v1/drafts/{d['id']}", "PATCH", {"to": d["to"]})
    c.eq("names: what a draft shows can be given back as it is", again.get("to"), d["to"])
    request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    # Replies and forwards: what a draft is, and what the server fills in from the message.
    accounts = {x["id"]: x for x in get(read_tok, "/v1/accounts")["accounts"]}
    listed = get(read_tok, "/v1/messages?limit=500")["messages"]

    def detail(m):
        return get(read_tok, f"/v1/messages/{m['id']}")

    def people(d, k):
        return [x.get("address", "") for x in d.get(k, [])]

    for bad, want in (({"kind": "reply"}, 400), ({"message": msg["id"]}, 400), ({"kind": "answer", "message": msg["id"]}, 400), ({"kind": "reply", "message": "0000000000000000"}, 404), ({"kind": "forward", "message": ""}, 400)):
        c.eq(f"a draft made with {sorted(bad)} and no sense is refused", request(actions_tok, "/v1/drafts", "POST", bad)[0], want)

    plain = lambda v: v.isascii() and "@" in v and not any(ch in v for ch in ' ,;<>()"\\')
    theirs = [m for m in listed if accounts[m["account"]]["address"] and plain(m["from"].get("address", "")) and m["from"]["address"].lower() != accounts[m["account"]]["address"].lower() and m["subject"] and "\n" not in m["subject"]]
    answered = None
    for m in theirs:
        full = detail(m)
        if full["body"] == "full" and full.get("text", "").strip() and not full.get("reply_to") and len(people(full, "to")) + len(people(full, "cc")) >= 2:
            answered = full
            break
    c.ok("the invented mail has a message from someone else to several people", answered is not None)
    if answered:
        own = accounts[answered["account"]]["address"]
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "reply", "message": answered["id"], "body": "My answer."})
        c.eq("reply: made", (st, d.get("kind"), d.get("message")), (201, "reply", answered["id"]))
        c.eq("reply: from the account the message is in", d["from"], own)
        c.ok("reply: to the sender and nobody else", answered["from"]["address"] in d["to"] and d["to"].count("@") == 1 and d["cc"] == "", d["to"].count("@"))
        low = answered["subject"].strip().lower()
        c.eq("reply: the subject", d["subject"], answered["subject"].strip() if low.startswith("re:") else "Re: " + answered["subject"].strip())
        lines = d["body"].split("\n")
        c.ok("reply: my text first, then who wrote, then the message quoted", lines[0] == "My answer." and any(l.startswith("On ") and l.endswith(" wrote:") for l in lines) and sum(1 for l in lines if l.startswith(">")) >= 1)
        first_words = answered["text"].strip().split("\n")[0].rstrip()
        c.ok("reply: the quoted text is the message's", ("> " + first_words) in lines if first_words else True)
        c.eq("reply: no files", d["files"], [])
        reply_draft = d
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "reply", "message": str(answered["rowid"]), "body": "Short.", "quote": False, "to": "x@example.com", "subject": "Mine"})
        c.eq("reply: what is given is kept, and no quote when not wanted", (d["body"], d["to"], d["subject"], d["message"]), ("Short.", "x@example.com", "Mine", answered["id"]))
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")
        for bad in ({"cc": ["b@example.com"]}, {"quote": "no"}, {"quote": None}):
            c.eq(f"a reply to all with {bad} is refused, not filled in", request(actions_tok, "/v1/drafts", "POST", {"kind": "reply_all", "message": answered["id"], **bad})[0], 400)
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "reply_all", "message": answered["id"]})
        others = {x.lower() for x in people(answered, "to") + people(answered, "cc") if plain(x)} - {own.lower(), answered["from"]["address"].lower()}
        got = {x.strip().split("<")[-1].rstrip(">").lower() for x in d["cc"].split(",") if x.strip()}
        c.eq("reply all: everyone else is in cc, without me and without the sender", got, others)
        c.ok("reply all: the sender is in to", answered["from"]["address"] in d["to"])
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")
        st, d = request(actions_tok, f"/v1/drafts/{reply_draft['id']}", "PATCH", {"body": "Changed."})
        c.eq("reply: stays a reply to that message when changed", (d["kind"], d["message"], d["body"]), ("reply", answered["id"], "Changed."))
        c.eq("reply: sending refuses on a test folder like any draft", code(request(send_tok, f"/v1/drafts/{d['id']}/send?confirm={d['revision']}", "POST", {})), (409, "not_real_mailbox"))
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    asked = [m for m in listed if m.get("role") != "sent"]
    with_reply_to = None
    for m in asked[:120]:
        full = detail(m)
        if full.get("reply_to") and plain(full["reply_to"][0].get("address", "")):
            with_reply_to = full
            break
    if with_reply_to:
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "reply", "message": with_reply_to["id"], "quote": False})
        c.ok("reply: goes where the sender asks for replies", with_reply_to["reply_to"][0]["address"] in d["to"], "")
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    mine = [m for m in listed if accounts[m["account"]]["address"] and m["from"].get("address", "").lower() == accounts[m["account"]]["address"].lower() and any(plain(x) for x in people(m, "to"))]
    if mine:
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "reply", "message": mine[0]["id"], "quote": False})
        c.ok("reply to my own message: goes to the people it went to", all(x in d["to"] for x in people(mine[0], "to") if plain(x)) and d["to"] != "", "")
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    def own_files(full):
        return [f for f in full.get("files", []) if not f["inline"] and not f.get("inside")]

    carried = None
    half = None
    for m in [m for m in listed if m["attachments"] >= 1]:
        full = detail(m)
        files = own_files(full)
        if not files or full["body"] == "missing" or full.get("too_large"):
            continue
        here = [f for f in files if f["state"] != "not_downloaded" and f["size"] > 0]
        if len(here) == len(files) and len(files) >= 2 and carried is None:
            carried = full
        if len(here) < len(files) and half is None:
            half = full
    c.ok("the invented mail has a message with files and one with a file that is not downloaded", carried is not None and half is not None)
    if carried:
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "forward", "message": carried["id"], "to": "Ann Lee <b@example.com>", "body": "See below."})
        c.eq("forward: made", (st, d.get("kind"), d.get("message"), d.get("to")), (201, "forward", carried["id"], "Ann Lee <b@example.com>"))
        low = carried["subject"].strip().lower()
        c.eq("forward: the subject", d["subject"], carried["subject"].strip() if low.startswith(("fwd:", "fw:")) else "Fwd: " + carried["subject"].strip())
        c.ok("forward: my text, then the message with its own lines of who and what", d["body"].startswith("See below.\n\n---------- Forwarded message ----------\nFrom: ") and "\nSubject: " in d["body"])
        want = [(f["name"] or f"part-{f['part']}").replace("/", "_").replace(":", "_") for f in own_files(carried)]
        c.eq("forward: takes the message's files along, and not what its text shows", sorted(f["name"] for f in d["files"]), sorted(want))
        c.ok("forward: nothing was left behind", "not_copied" not in d, str(d.get("not_copied")))
        same = True
        for f, src in zip(d["files"], own_files(carried)):
            a_st, a_bytes = get_bytes(actions_tok, f"/v1/drafts/{d['id']}/files/{f['id']}")
            b_st, b_bytes = get_bytes(read_tok, f"/v1/messages/{carried['id']}/files/{src['part']}")
            same = same and a_st == 200 and b_st == 200 and a_bytes == b_bytes and len(a_bytes) == f["size"]
        c.ok("forward: each file is the message's, byte for byte", same)
        forward_draft = d
    if half:
        st, d = request(actions_tok, "/v1/drafts", "POST", {"kind": "forward", "message": half["id"], "quote": False})
        missing = [f["name"] for f in own_files(half) if f["state"] == "not_downloaded"]
        c.eq("forward: says which files are not on this Mac and do not go along", sorted(d.get("not_copied", [])), sorted(missing))
        c.eq("forward: and takes the others", len(d["files"]), len(own_files(half)) - len(missing))
        request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    # Files of a draft: kept in applemaild's own folder, part of what a revision stands for.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"from": "a@example.com", "to": "b@example.com", "subject": "With files", "body": "see attached"})
    fid = d["id"]
    one = bytes(range(256)) * 40
    st, d = send_bytes(actions_tok, f"/v1/drafts/{fid}/files?name=" + urllib.parse.quote("report 2026.pdf"), one)
    c.eq("file: added, and the draft is one revision on", (st, d.get("revision"), [(f["name"], f["size"]) for f in d.get("files", [])]), (201, 2, [("report 2026.pdf", len(one))]))
    first_file = d["files"][0]["id"]
    c.eq("file: its bytes come back as they went in", get_bytes(actions_tok, f"/v1/drafts/{fid}/files/{first_file}"), (200, one))
    kept_at = os.path.join(data, "drafts", str(fid), str(first_file), "report 2026.pdf")
    c.ok("file: kept in applemaild's own folder, which is for this user only", os.path.exists(kept_at) and os.stat(data).st_mode & 0o077 == 0)
    c.eq("file: a send confirmed for the revision before the file is stale", code(request(send_tok, f"/v1/drafts/{fid}/send?confirm=1", "POST", {})), (409, "stale"))
    st, d = send_bytes(actions_tok, f"/v1/drafts/{fid}/files?rev=2&name=" + urllib.parse.quote("../../etc/pass:wd"), b"x")
    c.eq("file: a name cannot leave the folder", (st, d["files"][-1]["name"]), (201, "file.._.._etc_pass_wd"))
    c.ok("file: and is inside it on disk", os.path.exists(os.path.join(data, "drafts", str(fid), str(d["files"][-1]["id"]), "file.._.._etc_pass_wd")))
    st, d = send_bytes(actions_tok, f"/v1/drafts/{fid}/files?name=" + urllib.parse.quote("report 2026.pdf"), b"second")
    c.eq("file: two files may have one name", (st, len(d["files"]), d["revision"]), (201, 3, 4))
    for name, raw, want in (("", b"x", 400), ("a%0Ab.txt", b"x", 400), ("x" * 201, b"x", 400), ("empty.txt", b"", 400)):
        c.eq(f"file: name {name[:12]!r} with {len(raw)} bytes is refused", send_bytes(actions_tok, f"/v1/drafts/{fid}/files?name={name}", raw)[0], want)
    c.eq("file: no name at all is refused", send_bytes(actions_tok, f"/v1/drafts/{fid}/files", b"x")[0], 400)
    c.eq("file: a stale revision is refused", code(send_bytes(actions_tok, f"/v1/drafts/{fid}/files?rev=1&name=a.txt", b"x")), (409, "stale"))
    c.eq("file: a read token cannot add one", send_bytes(read_tok, f"/v1/drafts/{fid}/files?name=a.txt", b"x")[0], 403)
    c.eq("file: nor read one", get_bytes(read_tok, f"/v1/drafts/{fid}/files/{first_file}")[0], 403)
    c.eq("file: of no draft", send_bytes(actions_tok, "/v1/drafts/99999/files?name=a.txt", b"x")[0], 404)
    c.eq("file: no such file", get_bytes(actions_tok, f"/v1/drafts/{fid}/files/99999")[0], 404)
    c.eq("file: a file of another draft is not this draft's", get_bytes(actions_tok, f"/v1/drafts/{send_draft}/files/{first_file}")[0], 404)
    big = b"\0" * (13 * 1024 * 1024)
    st, d = send_bytes(actions_tok, f"/v1/drafts/{fid}/files?name=big-1.bin", big)
    c.eq("file: 13 MB is taken", st, 201)
    c.eq("file: more than 25 MB together is refused", code(send_bytes(actions_tok, f"/v1/drafts/{fid}/files?name=big-2.bin", big)), (413, "too_large"))
    c.eq("file: a request that is no file may not be that long", request(actions_tok, f"/v1/drafts/{fid}", "PATCH", {"body": "x" * (3 * 1024 * 1024)})[0], 413)
    now = get(actions_tok, f"/v1/drafts/{fid}")
    c.eq("file: what was refused changed nothing", (now["revision"], len(now["files"])), (5, 4))
    st, d = request(actions_tok, f"/v1/drafts/{fid}/files/{first_file}?rev=4", "DELETE")
    c.eq("file: taking one off with a stale revision is refused", (st, d.get("error", {}).get("code")), (409, "stale"))
    st, d = request(actions_tok, f"/v1/drafts/{fid}/files/{first_file}", "DELETE")
    c.eq("file: taken off, and the draft is one revision on", (st, d.get("revision"), len(d.get("files", []))), (200, 6, 3))
    c.ok("file: its bytes are gone", not os.path.exists(kept_at) and get_bytes(actions_tok, f"/v1/drafts/{fid}/files/{first_file}")[0] == 404)
    c.eq("file: taking it off twice", request(actions_tok, f"/v1/drafts/{fid}/files/{first_file}", "DELETE")[0], 404)
    listed_draft = [x for x in get(actions_tok, "/v1/drafts")["drafts"] if x["id"] == fid][0]
    c.eq("file: the list of drafts shows each draft its own files", len(listed_draft["files"]), 3)
    c.eq("file: a draft with files refuses to send on a test folder like any other", code(request(send_tok, f"/v1/drafts/{fid}/send?confirm=6", "POST", {})), (409, "not_real_mailbox"))
    c.eq("file: the draft is deleted", request(actions_tok, f"/v1/drafts/{fid}", "DELETE")[0], 200)
    c.ok("file: and its files with it", not os.path.exists(os.path.join(data, "drafts", str(fid))))
    if carried:
        request(actions_tok, f"/v1/drafts/{forward_draft['id']}", "DELETE")
        c.ok("forward: its copies go with the draft", not os.path.exists(os.path.join(data, "drafts", str(forward_draft["id"]))))

    # A request is turned away before its body is read: by its head alone, with the body never
    # sent, the server answers at once. Nobody without the right token can make it hold a body.
    def head_only(tok, path, length, method="POST"):
        """Sends a request's head that promises `length` bytes, and none of them. The status,
        or None when the server waits for the body."""
        sock = socket.create_connection(("127.0.0.1", srv.port), timeout=3)
        auth = f"Authorization: Bearer {tok}\r\n" if tok else ""
        sock.sendall(f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{srv.port}\r\n{auth}Content-Length: {length}\r\n\r\n".encode())
        try:
            got = sock.recv(4096)
            return int(got.split()[1]) if got else None
        except (TimeoutError, socket.timeout):
            return None
        finally:
            sock.close()

    st, d = request(actions_tok, "/v1/drafts", "POST", {"subject": "Door"})
    door = d["id"]
    twenty = 20 * 1024 * 1024
    c.eq("door: no token and a body of 20 MB to come: refused by the head alone", head_only(None, f"/v1/drafts/{door}/files?name=a.bin", twenty), 401)
    c.eq("door: a wrong token the same", head_only("nope", f"/v1/drafts/{door}/files?name=a.bin", twenty), 401)
    c.eq("door: a read token the same, for a route above it", head_only(read_tok, f"/v1/drafts/{door}/files?name=a.bin", twenty), 403)
    c.eq("door: an actions token for send the same", head_only(actions_tok, f"/v1/drafts/{door}/send?confirm=1", 1000), 403)
    c.eq("door: a request that is no file and too long is refused by its head", head_only(actions_tok, f"/v1/drafts/{door}", 3 * 1024 * 1024, "PATCH"), 413)
    c.eq("door: a file longer than a draft may hold is refused by its head", head_only(actions_tok, f"/v1/drafts/{door}/files?name=a.bin", 40 * 1024 * 1024), 413)
    c.eq("door: a request that may come in is waited for", head_only(actions_tok, f"/v1/drafts/{door}/files?name=a.bin", twenty), None)
    c.eq("door: none of that changed the draft", (get(actions_tok, f"/v1/drafts/{door}")["revision"], request(actions_tok, f"/v1/drafts/{door}", "DELETE")[0]), (1, 200))

    # The text of a draft has to fit in what Mail can be given: 512 KiB.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"body": "x" * (512 * 1024)})
    c.eq("body: 512 KiB is taken", st, 201)
    c.eq("body: one byte more is refused", code(request(actions_tok, f"/v1/drafts/{d['id']}", "PATCH", {"body": "x" * (512 * 1024 + 1)})), (400, "bad_request"))
    c.eq("body: and so is a new draft with it", code(request(actions_tok, "/v1/drafts", "POST", {"body": "x" * (512 * 1024 + 1)})), (400, "bad_request"))
    request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")
    # A sender or a name that starts with a dash is a draft like any other: what keeps it
    # from being an option of osascript is in the unit tests and in the live test.
    st, d = request(actions_tok, "/v1/drafts", "POST", {"from": "-e--@example.org", "to": "-e-- <a@example.com>"})
    c.eq("dash: taken as it is", (st, d.get("from"), d.get("to")), (201, "-e--@example.org", "-e-- <a@example.com>"))
    request(actions_tok, f"/v1/drafts/{d['id']}", "DELETE")

    # A draft that Mail is being asked to send is left alone until that has ended. No send can
    # start on invented mail, so the state is written into the store by hand.
    def put_state(did, state):
        db = sqlite3.connect(os.path.join(data, "store.db"))
        db.execute("UPDATE drafts SET state = ? WHERE id = ?", (state, did))
        db.commit()
        db.close()

    st, d = request(actions_tok, "/v1/drafts", "POST", {"to": "a@example.com", "subject": "In flight"})
    flight = d["id"]
    st, d = send_bytes(actions_tok, f"/v1/drafts/{flight}/files?name=a.txt", b"abc")
    kept = d["files"][0]["id"]
    put_state(flight, "sending")
    c.eq("in flight: cannot be deleted", code(request(actions_tok, f"/v1/drafts/{flight}", "DELETE")), (409, "not_deletable"))
    c.eq("in flight: cannot be changed", code(request(actions_tok, f"/v1/drafts/{flight}", "PATCH", {"subject": "x"})), (409, "not_editable"))
    c.eq("in flight: takes no file", code(send_bytes(actions_tok, f"/v1/drafts/{flight}/files?name=b.txt", b"abc")), (409, "not_editable"))
    c.eq("in flight: loses no file", code(request(actions_tok, f"/v1/drafts/{flight}/files/{kept}", "DELETE")), (409, "not_editable"))
    c.eq("in flight: cannot be sent again", code(request(send_tok, f"/v1/drafts/{flight}/send?confirm=2", "POST", {})), (409, "not_sendable"))
    put_state(flight, "sent")
    c.eq("sent: cannot be changed", code(request(actions_tok, f"/v1/drafts/{flight}", "PATCH", {"subject": "x"})), (409, "not_editable"))
    c.eq("sent: takes no file", code(send_bytes(actions_tok, f"/v1/drafts/{flight}/files?name=b.txt", b"abc")), (409, "not_editable"))
    c.eq("sent: cannot be sent again", code(request(send_tok, f"/v1/drafts/{flight}/send?confirm=2", "POST", {})), (409, "not_sendable"))
    c.eq("sent: can be deleted, it is only a record", request(actions_tok, f"/v1/drafts/{flight}", "DELETE")[0], 200)
    c.ok("sent and deleted: its files are gone from the folder", not os.path.exists(os.path.join(data, "drafts", str(flight))))

    # Events: who may read drafts hears of them as they change; a read token hears of mail only.
    strong, weak = EventStream(srv.port, actions_tok), EventStream(srv.port, read_tok)
    c.eq("events: both streams open", (strong.status, weak.status), (200, 200))
    st, d = request(actions_tok, "/v1/drafts", "POST", {"subject": "Told"})
    eid = d["id"]
    c.ok("events: a draft's number is not one a deleted draft had", eid > max(fid, send_draft), str(eid))
    c.eq("events: a new draft is told", strong.wait("draft", {"id": eid}), {"id": eid, "revision": 1, "state": "draft"})
    request(actions_tok, f"/v1/drafts/{eid}", "PATCH", {"subject": "Told twice"})
    c.ok("events: a changed draft is told with its revision", strong.wait("draft", {"id": eid, "revision": 2}) is not None)
    send_bytes(actions_tok, f"/v1/drafts/{eid}/files?name=a.txt", b"abc")
    c.ok("events: a file is a change of the draft", strong.wait("draft", {"id": eid, "revision": 3}) is not None)
    call_tool(actions_tok, "mail_draft_edit", {"id": str(eid), "body": "by an agent"})
    c.ok("events: a change by an agent is told like any other", strong.wait("draft", {"id": eid, "revision": 4}) is not None)
    request(actions_tok, f"/v1/drafts/{eid}", "DELETE")
    c.eq("events: a deleted draft is told", strong.wait("draft", {"id": eid, "state": "deleted"}), {"id": eid, "revision": 4, "state": "deleted"})
    weak.read(1.0)
    c.eq("events: a read token is told nothing of drafts", [e for e, _, _ in weak.seen if e != "changes"], [])
    c.ok("events: and still gets the changes of mail", [e for e, _, _ in weak.seen] == ["changes"] and [e for e, _, _ in strong.seen][0] == "changes")
    c.ok("events: every event carries the revision of the mail as its id", len({i for _, i, _ in strong.seen}) == 1)
    strong.close()
    weak.close()

    # MCP: a reply by an agent is the same draft.
    if answered:
        st, d = call_tool(actions_tok, "mail_draft_new", {"kind": "reply", "message": answered["id"], "body": "From an agent."})
        made = json.loads(d["result"]["content"][0]["text"])
        c.eq("MCP reply: made like over REST", (d["result"]["isError"], made.get("kind"), made.get("message"), made.get("from")), (False, "reply", answered["id"], accounts[answered["account"]]["address"]))
        c.ok("MCP reply: with the message quoted under the agent's text", made["body"].startswith("From an agent.\n\nOn "))
        st, d = call_tool(actions_tok, "mail_draft_edit", {"id": str(made["id"]), "kind": "forward"})
        c.eq("MCP reply: cannot be turned into something else", d["result"]["isError"], True)
        call_tool(actions_tok, "mail_draft_delete", {"id": str(made["id"])})
    st, d = call_tool(actions_tok, "mail_draft_new", {"to": "Ann Lee <b@example.com>", "subject": "Named"})
    made = json.loads(d["result"]["content"][0]["text"])
    c.eq("MCP draft: a recipient with a name", made.get("to"), "Ann Lee <b@example.com>")
    call_tool(actions_tok, "mail_draft_delete", {"id": str(made["id"])})
finally:
    srv.stop()

# A send that was in flight when the server stopped: nobody knows whether Mail sent it. The store
# is applemaild's own, so the test may put a draft in that state by hand.
db = sqlite3.connect(os.path.join(data, "store.db"))
db.execute("UPDATE drafts SET state = 'sending', send_key = 'k-flight' WHERE id = ?", (send_draft,))
db.commit()
db.close()

# A store from before replies and files keeps its drafts: each is a new message under its number.
old_data = os.path.join(work, "old-data")
os.makedirs(old_data, mode=0o700)
db = sqlite3.connect(os.path.join(old_data, "store.db"))
db.execute("CREATE TABLE drafts (id INTEGER PRIMARY KEY, sender TEXT NOT NULL DEFAULT '', to_addr TEXT NOT NULL DEFAULT '', cc TEXT NOT NULL DEFAULT '', bcc TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, state TEXT NOT NULL DEFAULT 'draft', error TEXT NOT NULL DEFAULT '', send_key TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0)")
db.execute("INSERT INTO drafts (id, sender, to_addr, subject, body, revision, state, created, updated) VALUES (7, 'a@example.com', 'b@example.com,c@example.com', 'From before', 'old body', 4, 'failed', 10, 20)")
db.commit()
db.close()
old_tok = subprocess.run([a.binary, "token", "--data", old_data, "--scope", "actions"], capture_output=True, text=True, check=True).stdout.strip()
subprocess.run([a.binary, "token", "--data", old_data], capture_output=True, check=True)
srv = Server(a.binary, 0, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", old_data, "--no-index"])
try:
    d = get(old_tok, "/v1/drafts/7")
    c.eq("a draft from an older store is kept as it was", (d["subject"], d["body"], d["to"], d["revision"], d["state"], d["kind"], d["files"]), ("From before", "old body", "b@example.com,c@example.com", 4, "failed", "new", []))
    st, d = request(old_tok, "/v1/drafts/7", "PATCH", {"subject": "Still here"})
    c.eq("and can be changed", (st, d.get("revision"), d.get("to")), (200, 5, "b@example.com, c@example.com"))
    request(old_tok, "/v1/drafts/7", "DELETE")
    st, d = request(old_tok, "/v1/drafts", "POST", {"subject": "After"})
    c.eq("and the next draft does not take its number", d.get("id"), 8)
    c.eq("the health of a store that has only drafts is ok", get(old_tok, "/v1/health")["status"], "ok")
finally:
    srv.stop()

# The dangerous flag turns on the send tool for a send token only.
srv = Server(a.binary, 0, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", data, "--no-index", "--dangerously-allow-mcp-send"])
try:
    d = get(actions_tok, f"/v1/drafts/{send_draft}")
    c.eq("drafts are kept over a restart", (d["subject"], d["to"], d["from"]), ("Send me", "b@example.com", "a@example.com"))
    c.eq("an interrupted send is unknown after a restart", d["state"], "unknown")
    c.ok("and says to look before sending again", "Sent" in d["error"], d["error"])
    c.eq("an unknown send cannot be changed", code(request(actions_tok, f"/v1/drafts/{send_draft}", "PATCH", {"subject": "x"})), (409, "not_editable"))
    c.eq("an unknown send is not sent again", code(request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {}, headers={"Idempotency-Key": "another"})), (409, "not_sendable"))
    c.eq("nor without a key", code(request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {})), (409, "not_sendable"))
    st, d = request(send_tok, f"/v1/drafts/{send_draft}/send?confirm=3", "POST", {}, headers={"Idempotency-Key": "k-flight"})
    c.eq("the same key again says how it stands", (st, d.get("duplicate"), d.get("draft", {}).get("state")), (200, True, "unknown"))
    c.eq("an unknown send can be deleted: that sends nothing, and it has to leave the list some day", request(actions_tok, f"/v1/drafts/{send_draft}", "DELETE")[0], 200)
    c.eq("and is gone", request(actions_tok, f"/v1/drafts/{send_draft}")[0], 404)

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

    # Tokens are read again while the server runs: a removed one stops working, a new one works.
    def until(check, limit=6.0):
        end = time.time() + limit
        while time.time() < end:
            if check():
                return True
            time.sleep(0.2)
        return False

    os.remove(os.path.join(data, "token-send"))
    c.ok("a send token whose file is removed stops working within seconds", until(lambda: request(send_tok, "/v1/health")[0] == 401))
    c.eq("the other tokens go on working", (request(read_tok, "/v1/health")[0], request(actions_tok, "/v1/drafts")[0]), (200, 200))
    new_send = make_token("send")
    c.ok("a new send token is another one", new_send != send_tok)
    c.ok("and works without a restart", until(lambda: request(new_send, "/v1/drafts")[0] == 200))
    c.eq("the old one stays dead", request(send_tok, "/v1/health")[0], 401)
finally:
    srv.stop()
    shutil.rmtree(work, ignore_errors=True)
c.done("writes")
