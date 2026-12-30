"""Changes and sending on the real Mail, in ONE account that is yours to test with.

    python3 tests/e2e/writes_live.py --account test@example.com      (or: just e2e-writes-live test@example.com)

This is the only test that lets applemaild ask Mail.app to change anything, so it is not part
of `just all`, and it does nothing without `--account`. It touches that account only: it marks,
flags and moves one message there (the oldest in its inbox) and puts it back, and it sends one
mail from that address to that same address. On a Gmail account it takes a little over three
minutes, because a message that was in Trash must rest before it goes back into the inbox. Every message is checked to be in the account
before it is touched. Use an account whose mail does not matter.

It starts a server of its own on a free port, with a folder of its own for tokens and drafts,
so the server you run is not disturbed. Prints ids, counts and timings only.
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--port", default="0")
p.add_argument("--account", default="", help="the address of the one account this test may change and send from")
p.add_argument("--no-send", action="store_true", help="leave out the mail it sends to itself")
p.add_argument("--settle", type=int, default=0, help="seconds to wait at the end before looking once more: Mail corrects a move that Gmail did not take minutes later (240 shows it)")
a = p.parse_args()
if "@" not in a.account:
    print("writes-live: needs --account ADDRESS, the one account it may change and send from. Nothing was done.")
    sys.exit(2)
if not os.access(os.path.expanduser("~/Library/Mail/V10/MailData/Envelope Index"), os.R_OK):
    print("writes-live: Mail's index cannot be read (Full Disk Access?). Skipped.")
    sys.exit(0)

work = tempfile.mkdtemp(prefix="applemaild-writes-live-")
data = os.path.join(work, "data")
tok = {}
for scope in ("read", "actions", "send"):
    tok[scope] = subprocess.run([a.binary, "token", "--data", data, "--scope", scope], capture_output=True, text=True, check=True).stdout.strip()
# No checks for new mail by the clock and no indexer: only what this test asks for reaches Mail.
srv = Server(a.binary, a.port, extra=["--data", data, "--no-index", "--check-every", "0", "--check-locked", "0"])
c = Checks()


def request(path, method="GET", body=None, scope="actions", headers=None):
    h = {"Authorization": f"Bearer {tok[scope]}", **(headers or {})}
    st, _, out = srv.raw(path, method=method, body=json.dumps(body) if body is not None else None, headers=h)
    try:
        return st, (json.loads(out) if out else {})
    except ValueError:
        return st, {}


def code(answer):
    return answer[0], answer[1].get("error", {}).get("code")


def job(answer, wait=45):
    """The end of a queued job: (status, error, seconds)."""
    st, d = answer
    if st != 202:
        return f"refused {st} {d.get('error', {}).get('code')}", "", 0.0
    t0 = time.time()
    while True:
        j = request(f"/v1/jobs/{d['job']}")[1]
        if j.get("status") not in ("queued", "running") or time.time() - t0 > wait:
            return j.get("status"), j.get("error"), time.time() - t0
        time.sleep(0.05)


def until(what, test, wait=20):
    """Asks until `test(what())` holds; (held, seconds, last answer)."""
    t0 = time.time()
    while True:
        got = what()
        if test(got) or time.time() - t0 > wait:
            return test(got), time.time() - t0, got
        time.sleep(0.2)


try:
    accounts = [x for x in request("/v1/accounts")[1]["accounts"] if x.get("address", "").lower() == a.account.lower()]
    if len(accounts) != 1:
        print(f"writes-live: {len(accounts)} accounts in Mail have that address; needs exactly one. Nothing was done.")
        sys.exit(2)
    account = accounts[0]["id"]
    boxes = request(f"/v1/mailboxes?account={account}")[1]["mailboxes"]
    role = {b["id"]: b["role"] for b in boxes}
    by_role = {b["role"]: b for b in boxes}

    def message(mid):
        """One message of the test account, or the test stops: nothing else may be touched."""
        st, m = request(f"/v1/messages/{mid}")
        if st == 200 and m.get("account") != account:
            raise SystemExit("writes-live: a message outside the test account was about to be touched. Stopped.")
        return m if st == 200 else None

    def act(mid, action, mailbox=None):
        message(mid)
        body = {"id": mid, "action": action}
        if mailbox:
            body["mailbox"] = mailbox
        return job(request("/v1/actions", "POST", body))

    def where(m):
        return m["role"], sorted(role.get(l, "?") for l in m.get("labels", []))

    inbox = request(f"/v1/messages?account={account}&role=inbox&limit=500")[1]["messages"]
    c.ok("the test account has a message in its inbox to work on", len(inbox) > 0)
    if not inbox:
        raise SystemExit("writes-live: put one message in the account's inbox first.")
    mid = inbox[-1]["id"]
    first = message(mid)
    print(f"  account {account}, {accounts[0]['messages']} messages, working on {mid}")

    # Marks. Each is asked, done by Mail, and then seen in the API; the first state comes back.
    took = []
    for action, field, want in (("flag", "flagged", True), ("unflag", "flagged", False), ("read", "read", True), ("unread", "read", False)):
        status, error, s = act(mid, action)
        c.eq(f"{action}: Mail did it", (status, error), ("done", ""))
        held, shown, m = until(lambda: message(mid), lambda m: m is not None and m[field] == want)
        c.ok(f"{action}: the API shows it", held)
        took.append(s + shown)
    for action, field in (("flag", "flagged"), ("read", "read")):
        if first[field]:
            act(mid, action)
    held, _, m = until(lambda: message(mid), lambda m: m is not None and (m["read"], m["flagged"]) == (first["read"], first["flagged"]))
    c.ok("marks are back as they were", held)
    print(f"  a mark is in the API {1000 * sum(took) / len(took):.0f} ms after it was asked (mean of {len(took)})")

    # Several changes asked at once reach Mail in the order they were asked.
    asked = [request("/v1/actions", "POST", {"id": mid, "action": x}) for x in ("flag", "read", "unflag", "unread" if not first["read"] else "read")]
    ends = [job(x)[0] for x in asked]
    c.eq("four changes asked at once are all done", ends, ["done"] * 4)
    held, _, m = until(lambda: message(mid), lambda m: m is not None and (m["read"], m["flagged"]) == (first["read"], False))
    c.ok("and the last word on each mark is the last one asked", held)
    if first["flagged"]:
        act(mid, "flag")

    # What must be refused before Mail is asked.
    c.eq("delete is no action", code(request("/v1/actions", "POST", {"id": mid, "action": "delete"})), (400, "bad_request"))
    c.eq("a read token changes nothing", code(request("/v1/actions", "POST", {"id": mid, "action": "flag"}, scope="read")), (403, "token_scope"))
    c.eq("move to where it is refuses", code(request("/v1/actions", "POST", {"id": mid, "action": "move", "mailbox": first["mailbox"]})), (409, "already_there"))

    # Trash is a move: the message is in Trash, whole, and comes back.
    gmail = "all" in by_role
    restored_at = 0
    was_in_inbox = first["role"] == "inbox" or "inbox" in where(first)[1]
    if "trash" in by_role:
        before = accounts[0]["messages"]
        status, error, s = act(mid, "trash")
        c.eq("trash: Mail did it", (status, error), ("done", ""))
        held, shown, m = until(lambda: message(mid), lambda m: m is not None and m["role"] == "trash")
        c.ok("trash: the message is in Trash, under the same id", held, str(m and where(m)))
        print(f"  in Trash {1000 * (s + shown):.0f} ms after it was asked")
        c.eq("trash again refuses", code(request("/v1/actions", "POST", {"id": mid, "action": "trash"})), (409, "already_there"))
        # A change right behind a move: Mail gave the message a new row, and the job finds it.
        status, error, _ = act(mid, "unflag" if first["flagged"] else "flag")
        c.eq("a mark right after the move finds the message again", (status, error), ("done", ""))
        status, error, _ = act(mid, "flag" if first["flagged"] else "unflag")
        c.eq("and so does the one that takes it back", (status, error), ("done", ""))
        if gmail:
            # Gmail, as measured: out of Trash to All Mail, and from there into the inbox.
            c.eq("Gmail: straight from Trash into the inbox refuses", code(request("/v1/actions", "POST", {"id": mid, "action": "move", "mailbox": by_role["inbox"]["id"]})), (409, "not_possible"))
            status, error, s = act(mid, "move", by_role["all"]["id"])
            c.eq("out of Trash: Mail did it", (status, error), ("done", ""))
            held, shown, m = until(lambda: message(mid), lambda m: m is not None and m["role"] == "all")
            c.ok("out of Trash: the message is in All Mail", held, str(m and where(m)))
            restored_at = time.time()
            # Filed in a mailbox right behind the restore, Gmail drops the label again a minute
            # later, after Mail said done. The server knows and makes the client wait.
            c.eq("Gmail: a move right behind the restore is refused", code(request("/v1/actions", "POST", {"id": mid, "action": "move", "mailbox": by_role["inbox"]["id"]})), (409, "too_soon"))
            c.eq("Gmail: archive refuses, because Mail cannot do it", code(request("/v1/actions", "POST", {"id": mid, "action": "archive"})), (409, "not_possible"))
        else:
            status, error, s = act(mid, "move", first["mailbox"])
            c.eq("out of Trash: Mail did it", (status, error), ("done", ""))
            held, shown, m = until(lambda: message(mid), lambda m: m is not None and m["mailbox"] == first["mailbox"])
            c.ok("out of Trash: the message is where it was", held, str(m and where(m)))
            if "archive" in by_role and first["role"] != "archive":
                status, error, _ = act(mid, "archive")
                c.eq("archive: Mail did it", (status, error), ("done", ""))
                held, _, m = until(lambda: message(mid), lambda m: m is not None and m["role"] == "archive")
                c.ok("archive: the message is in the archive", held, str(m and where(m)))
                status, error, _ = act(mid, "move", first["mailbox"])
                held, _, m = until(lambda: message(mid), lambda m: m is not None and m["mailbox"] == first["mailbox"])
                c.ok("and back where it was", status == "done" and held, str(m and where(m)))
        now = [x for x in request("/v1/accounts")[1]["accounts"] if x["id"] == account][0]["messages"]
        c.eq("no message was lost or doubled", now, before)

    # Sending. First what must never go out: a sender that is no account of Mail's.
    listed = lambda: {m["id"] for m in request(f"/v1/messages?account={account}&limit=500")[1]["messages"]}
    known = listed()
    st, d = request("/v1/drafts", "POST", {"from": "nobody@example.invalid", "to": a.account, "subject": "applemaild: must not be sent", "body": "x"})
    status, error, _ = job(request(f"/v1/drafts/{d['id']}/send?confirm=1", "POST", {}, scope="send"))
    c.eq("a sender Mail does not have: the job fails", status, "failed")
    c.eq("and the draft says failed", request(f"/v1/drafts/{d['id']}")[1]["state"], "failed")
    c.eq("a failed draft can be deleted", request(f"/v1/drafts/{d['id']}", "DELETE")[0], 200)

    if not a.no_send:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        subject = f"applemaild live test {stamp}"
        lines = ["A test mail that applemaild sent to its own account.", "Second line, with letters beyond ASCII: árvíztűrő tükörfúrógép.", "Third line, with \"quotes\", a \\ and a comma."]
        st, d = request("/v1/drafts", "POST", {"from": a.account, "to": a.account, "subject": subject, "body": "first words"})
        did = d["id"]
        st, d = request(f"/v1/drafts/{did}?rev=1", "PATCH", {"body": "\n".join(lines) + "\n"})
        c.eq("the draft was changed", (st, d.get("revision")), (200, 2))
        c.eq("an actions token cannot send it", code(request(f"/v1/drafts/{did}/send?confirm=2", "POST", {})), (403, "token_scope"))
        c.eq("the revision before the change cannot send it", code(request(f"/v1/drafts/{did}/send?confirm=1", "POST", {}, scope="send")), (409, "stale"))
        t0 = time.time()
        sent = request(f"/v1/drafts/{did}/send?confirm=2", "POST", {}, scope="send", headers={"Idempotency-Key": stamp})
        again = request(f"/v1/drafts/{did}/send?confirm=2", "POST", {}, scope="send", headers={"Idempotency-Key": stamp})
        other = request(f"/v1/drafts/{did}/send?confirm=2", "POST", {}, scope="send", headers={"Idempotency-Key": "another"})
        c.eq("send is queued", sent[0], 202)
        c.eq("the same key again sends nothing new", (again[0], again[1].get("duplicate")), (200, True))
        c.eq("another key cannot send it twice", code(other), (409, "not_sendable"))
        status, error, s = job(sent)
        c.eq("send: Mail took it", (status, error), ("done", ""))
        c.eq("the draft says sent", request(f"/v1/drafts/{did}")[1]["state"], "sent")
        c.eq("a sent draft cannot be changed", code(request(f"/v1/drafts/{did}", "PATCH", {"subject": "x"})), (409, "not_editable"))
        c.eq("a sent draft cannot be sent again", code(request(f"/v1/drafts/{did}/send?confirm=2", "POST", {}, scope="send")), (409, "not_sendable"))
        held, shown, new = until(lambda: [m for m in request(f"/v1/messages?account={account}&limit=500")[1]["messages"] if m["id"] not in known and m["subject"] == subject], lambda x: len(x) > 0, wait=90)
        c.ok("the mail is in the account", held)
        if held:
            c.eq("exactly one mail went out", len(new), 1)
            m = message(new[0]["id"])
            c.ok("it is from the test account", a.account.lower() in json.dumps(m["from"]).lower())
            c.ok("it is to the test account, and to nobody else", a.account.lower() in json.dumps(m["to"]).lower() and json.dumps(m["to"]).count("@") == 1, str(json.dumps(m["to"]).count("@")))
            text = m.get("text", "")
            c.ok("every line that was written arrived", all(line in text for line in lines))
            print(f"  Mail took the mail in {s:.1f} s; it was in the account {time.time() - t0:.0f} s after send was asked")
        c.eq("only that one mail is new", len(listed() - known), 1 if held else 0)
    if restored_at and was_in_inbox:
        rest = max(0, 185 - (time.time() - restored_at))
        print(f"  waiting {rest:.0f} s: a message out of Gmail's Trash rests 3 minutes before it is filed again")
        time.sleep(rest)
        status, error, _ = act(mid, "move", by_role["inbox"]["id"])
        c.eq("back into the inbox: Mail did it", (status, error), ("done", ""))
        held, _, m = until(lambda: message(mid), lambda m: m is not None and "inbox" in where(m)[1])
        c.ok("back into the inbox: the API shows it", held, str(m and where(m)))
    if a.settle:
        # Mail shows a move at once and corrects it when the mail server answers, minutes later.
        time.sleep(a.settle)
        m = message(mid)
        c.ok(f"after {a.settle} s the message is still where it was at the start", m is not None and where(m) == where(first), str(m and where(m)))
        c.ok("and marked as at the start", m is not None and (m["read"], m["flagged"]) == (first["read"], first["flagged"]))
finally:
    srv.stop()
    shutil.rmtree(work, ignore_errors=True)
c.done("writes-live")
