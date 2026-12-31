"""Changes and sending on the real Mail, in ONE account that is yours to test with.

    python3 tests/e2e/writes_live.py --account test@example.com      (or: just e2e-writes-live test@example.com)

This is the only test that lets applemaild ask Mail.app to change anything, so it is not part
of `just all`, and it does nothing without `--account`. It touches that account only: it marks,
flags and moves one message there (the oldest in its inbox) and puts it back, and it sends
three mails from that address to that same address: a new one with a file, a reply to it and a
forward of it. On a Gmail account it takes five to ten minutes: a message that was in Trash
must rest before it goes back into the inbox, and a mail it sent is only looked at once Gmail
has filed it. Every message is checked to be in the account before it is touched, and every
draft to go to that address and nowhere else before it is sent. Use an account whose mail does
not matter.

It starts a server of its own on a free port, with a folder of its own for tokens and drafts,
so the server you run is not disturbed. Prints ids, counts and timings only.
"""
import argparse, email, email.policy, json, os, shutil, subprocess, sys, tempfile, time, urllib.parse
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, EventStream

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--port", default="0")
p.add_argument("--account", default="", help="the address of the one account this test may change and send from")
p.add_argument("--no-send", action="store_true", help="leave out the mails it sends to itself")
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
    # A sender and a name that start like an option of osascript are given to the script as
    # they are: the job ends as for any sender Mail does not have. Were they read as options,
    # `-e` would add a line to the script (here a comment) and the job would end differently.
    plain_error = error
    st, d = request("/v1/drafts", "POST", {"from": "-e--@example.invalid", "to": f"-e-- <{a.account}>", "subject": "applemaild: must not be sent", "body": "x"})
    c.eq("a sender that starts with a dash is taken as a draft", st, 201)
    status, error, _ = job(request(f"/v1/drafts/{d['id']}/send?confirm=1", "POST", {}, scope="send"))
    c.eq("and is to Mail a sender it does not have, not a part of the script", (status, error), ("failed", plain_error))
    c.eq("that draft can be deleted", request(f"/v1/drafts/{d['id']}", "DELETE")[0], 200)

    if not a.no_send:
        # Whatever happens in here, the message that was moved is put back afterwards.
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            all_mail = lambda: request(f"/v1/messages?account={account}&limit=500")[1]["messages"]
            drafts_in_mail = lambda: sum(b["messages"] for b in request(f"/v1/mailboxes?account={account}")[1]["mailboxes"] if b["role"] == "drafts")
            drafts_before = drafts_in_mail()
            me_only = lambda v: v.lower().count("@") == 1 and a.account.lower() in v.lower()

            # A mail that went out and has settled: not the copy Mail may leave in Drafts, and on
            # Gmail filed under the inbox, which a mail to oneself is once Gmail has it.
            there = lambda m: m["role"] != "drafts" and (not gmail or by_role["inbox"]["id"] in m.get("labels", []))

            def arrived(subject, wait=300):
                """The mail with this subject, once it has settled. Mail shows a mail it has sent
                under one id first and under another when the server has filed it, and for a
                moment under both: the answer is what has been there, unchanged, for 15 s."""
                t0, last, since = time.time(), None, 0.0
                while time.time() - t0 < wait:
                    found = {m["id"]: m for m in all_mail() if m["id"] not in known and m["subject"] == subject and there(m)}
                    if sorted(found) != last:
                        last, since = sorted(found), time.time()
                    if found and time.time() - since >= 15:
                        return list(found.values())
                    time.sleep(1)
                return []

            def file_bytes(mid, part, wait=60):
                """A file of a message; Mail is asked to download it when it has not yet."""
                t0 = time.time()
                while True:
                    st, _, out = srv.raw(f"/v1/messages/{mid}/files/{part}", headers={"Authorization": f"Bearer {tok['read']}"})
                    if st != 202 or time.time() - t0 > wait:
                        return out if st == 200 else None
                    time.sleep(1)

            def plain_lines(mid):
                """The lines of the plain-text part as the mail went out, read from Mail's file."""
                st, _, out = srv.raw(f"/v1/messages/{mid}/raw", headers={"Authorization": f"Bearer {tok['read']}"})
                part = email.message_from_bytes(out, policy=email.policy.default).get_body(preferencelist=("plain",)) if st == 200 else None
                return [l.rstrip() for l in part.get_content().replace("\r\n", "\n").strip("\n").split("\n")] if part else None

            def send(did, revision):
                """Sends a draft that goes to the test account only; anything else stops the test."""
                d = request(f"/v1/drafts/{did}")[1]
                if not me_only(", ".join(x for x in (d["to"], d["cc"], d["bcc"]) if x)) or d["from"].lower() != a.account.lower():
                    raise SystemExit("writes-live: a draft was about to go somewhere else than the test account. Stopped.")
                return request(f"/v1/drafts/{did}/send?confirm={revision}", "POST", {}, scope="send")

            # A new mail, to a recipient with a name, with two files.
            events = EventStream(srv.port, tok["actions"])
            subject = f"applemaild live test {stamp}"
            lines = ["A test mail that applemaild sent to its own account.", "Second line, with letters beyond ASCII: árvíztűrő tükörfúrógép.", "Third line, with \"quotes\", a \\ and a comma."]
            st, d = request("/v1/drafts", "POST", {"from": a.account, "to": f"\"Test, Applemaild\" <{a.account}>", "subject": subject, "body": "first words"})
            did = d["id"]
            st, d = request(f"/v1/drafts/{did}?rev=1", "PATCH", {"body": "\n".join(lines) + "\n"})
            c.eq("the draft was changed", (st, d.get("revision")), (200, 2))
            blob = bytes(range(256)) * 8
            note = "a note that goes along\n".encode()
            put = lambda name, raw: srv.raw(f"/v1/drafts/{did}/files?name=" + urllib.parse.quote(name), method="POST", body=raw, headers={"Authorization": f"Bearer {tok['actions']}"})[0]
            c.eq("two files were added", (put("applemaild test.bin", blob), put("notes.txt", note)), (201, 201))
            d = request(f"/v1/drafts/{did}")[1]
            c.eq("the draft is at revision 4 with its files", (d["revision"], [(f["name"], f["size"]) for f in d["files"]]), (4, [("applemaild test.bin", len(blob)), ("notes.txt", len(note))]))
            c.eq("an actions token cannot send it", code(request(f"/v1/drafts/{did}/send?confirm=4", "POST", {})), (403, "token_scope"))
            c.eq("the revision before the files cannot send it", code(request(f"/v1/drafts/{did}/send?confirm=2", "POST", {}, scope="send")), (409, "stale"))
            t0 = time.time()
            sent = send(did, 4)
            again = request(f"/v1/drafts/{did}/send?confirm=4", "POST", {}, scope="send", headers={"Idempotency-Key": "another"})
            c.eq("send is queued", sent[0], 202)
            c.eq("it cannot be sent a second time", code(again), (409, "not_sendable"))
            status, error, s = job(sent)
            c.eq("send: Mail took it", (status, error), ("done", ""))
            told = [events.wait("job", {"id": sent[1].get("job"), "status": x}, 5) is not None for x in ("queued", "running", "done")]
            c.eq("the job was told on the event stream as queued, running and done", told, [True, True, True])
            c.ok("and the draft as sending and sent", events.wait("draft", {"id": did, "state": "sending"}) is not None and events.wait("draft", {"id": did, "state": "sent"}) is not None)
            d = request(f"/v1/drafts/{did}")[1]
            c.eq("the draft says sent, and still which files went", (d["state"], len(d["files"])), ("sent", 2))
            c.eq("the bytes of its files are not kept after sending", code(request(f"/v1/drafts/{did}/files/{d['files'][0]['id']}")), (404, "no_file"))
            c.eq("a sent draft cannot be changed", code(request(f"/v1/drafts/{did}", "PATCH", {"subject": "x"})), (409, "not_editable"))
            c.eq("a sent draft cannot be sent again", code(request(f"/v1/drafts/{did}/send?confirm=4", "POST", {}, scope="send")), (409, "not_sendable"))
            new = arrived(subject)
            c.eq("exactly one mail went out", len(new), 1)
            first_mail = None
            if len(new) == 1:
                first_mail = m = message(new[0]["id"])
                c.ok("it is from the test account", a.account.lower() == m["from"].get("address", "").lower())
                c.eq("it is to the test account under the name that was given, and to nobody else", [(x.get("name"), x.get("address", "").lower()) for x in m.get("to", [])] + m.get("cc", []), [("Test, Applemaild", a.account.lower())])
                c.ok("every line that was written arrived", all(line in m.get("text", "") for line in lines))
                went = plain_lines(m["id"]) or []
                c.eq("as written in the plain part too: each a line of its own, none turned into a quotation", ([l in went for l in lines], sum(l.startswith(">") for l in went)), ([True, True, True], 0))
                files = {f["name"]: f for f in m["files"] if not f["inline"]}
                c.eq("both files arrived under their names", sorted(files), ["applemaild test.bin", "notes.txt"])
                if "applemaild test.bin" in files:
                    c.ok("and byte for byte", file_bytes(m["id"], files["applemaild test.bin"]["part"]) == blob)
                print(f"  Mail took the mail in {s:.1f} s; Gmail had filed it {time.time() - t0:.0f} s after send was asked; the sender {'has' if m['from'].get('name') else 'has no'} name")

            # A reply to it: Mail's own, so the two are one conversation, and the first is answered.
            if first_mail:
                st, d = request("/v1/drafts", "POST", {"kind": "reply", "message": first_mail["id"], "body": "The answer."})
                c.eq("reply: the draft is made from the message", (st, d.get("kind"), d.get("from", "").lower(), d.get("subject")), (201, "reply", a.account.lower(), "Re: " + subject))
                c.ok("reply: to the test account, as the message was", me_only(d.get("to", "")) and d.get("cc") == "", "")
                c.ok("reply: with the message quoted under the answer", d["body"].startswith("The answer.\n\nOn ") and ("> " + lines[0]) in d["body"])
                rid = d["id"]
                reply_subject = f"Re: applemaild live reply {stamp}"
                st, d = request(f"/v1/drafts/{rid}", "PATCH", {"subject": reply_subject})
                reply_text = [l.rstrip() for l in d["body"].strip("\n").split("\n")]
                status, error, s = job(send(rid, d["revision"]))
                c.eq("reply: Mail took it", (status, error), ("done", ""))
                new = arrived(reply_subject)
                c.eq("reply: exactly one mail went out", len(new), 1)
                if len(new) == 1:
                    m = message(new[0]["id"])
                    c.eq("reply: it answers the first mail", (m.get("in_reply_to"), first_mail["message_id"] in m.get("references", [])), (first_mail["message_id"], True))
                    c.eq("reply: to the test account and nobody else", [x.get("address", "").lower() for x in m.get("to", []) + m.get("cc", [])], [a.account.lower()])
                    c.ok("reply: the answer arrived", "The answer." in m.get("text", ""))
                    c.ok("reply: the plain part is the draft's text line for line, quoted only where the draft quotes", plain_lines(m["id"]) == reply_text)
                    held, _, _ = until(lambda: message(first_mail["id"]), lambda x: x is not None and x["answered"], wait=30)
                    c.ok("reply: Mail marks the first mail as answered", held)
                    held, _, _ = until(lambda: (message(first_mail["id"]), message(m["id"])), lambda x: x[0] is not None and x[1] is not None and x[0]["conversation"] == x[1]["conversation"], wait=60)
                    c.ok("reply: the two are one conversation", held)

            # A forward of it: the files go along, and the first is marked as forwarded.
            if first_mail:
                st, d = request("/v1/drafts", "POST", {"kind": "forward", "message": first_mail["id"], "to": a.account, "body": "Passing this on."})
                forward_subject = f"Fwd: applemaild live forward {stamp}"
                c.eq("forward: the draft is made from the message", (st, d.get("kind"), d.get("subject")), (201, "forward", "Fwd: " + subject))
                c.eq("forward: with the files of the message", (sorted((f["name"], f["size"]) for f in d.get("files", [])), d.get("not_copied")), ([("applemaild test.bin", len(blob)), ("notes.txt", len(note))], None))
                c.ok("forward: and its text under mine", d["body"].startswith("Passing this on.\n\n---------- Forwarded message ----------\n") and lines[0] in d["body"])
                fid = d["id"]
                st, d = request(f"/v1/drafts/{fid}", "PATCH", {"subject": forward_subject})
                status, error, s = job(send(fid, d["revision"]))
                c.eq("forward: Mail took it", (status, error), ("done", ""))
                new = arrived(forward_subject)
                c.eq("forward: exactly one mail went out", len(new), 1)
                if len(new) == 1:
                    m = message(new[0]["id"])
                    files = {f["name"]: f for f in m["files"] if not f["inline"]}
                    c.eq("forward: the files arrived, each once", sorted((f["name"], f["size"]) for f in m["files"] if not f["inline"]), [("applemaild test.bin", len(blob)), ("notes.txt", len(note))])
                    if "applemaild test.bin" in files:
                        c.ok("forward: byte for byte", file_bytes(m["id"], files["applemaild test.bin"]["part"]) == blob)
                    c.ok("forward: it names the first mail as where it comes from", first_mail["message_id"] in m.get("references", []))
                    held, _, _ = until(lambda: message(first_mail["id"]), lambda x: x is not None and x["forwarded"], wait=30)
                    c.ok("forward: Mail marks the first mail as forwarded", held)
            events.close()
            held, _, left = until(drafts_in_mail, lambda n: n == drafts_before, wait=60)
            # Sent without a window, Mail saved about every second mail to Drafts afterwards
            # (docs/findings/sending.md); this is what tells if it does so again.
            c.ok("nothing is left in Mail's Drafts", held, f"{left} now, {drafts_before} before")
            went = {m["id"] for m in all_mail() if m["id"] not in known and there(m)}
            c.eq("only those mails went out", len(went), 3 if first_mail else 0)
        except Exception as e:
            c.ok("the sending part ran to its end", False, f"{type(e).__name__} at line {e.__traceback__.tb_lineno}")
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
