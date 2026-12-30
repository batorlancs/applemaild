"""Rules that must hold on the real mailbox.

Compares what applemaild answers with what Mail's own index says, read directly and read-only.
Prints counts and timings only: no subject, address or text from any message.
"""
import argparse, collections, json, os, sqlite3, sys, unicodedata
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, HttpError, all_pages

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--port", default="0")
p.add_argument("--mail", default=os.path.expanduser("~/Library/Mail/V10"))
p.add_argument("--data", default="", help="applemaild's folder; default is its own, which the server fills by itself")
a = p.parse_args()

index = os.path.join(a.mail, "MailData", "Envelope Index")
if not os.access(index, os.R_OK):
    print("e2e-real: Mail's index cannot be read (Full Disk Access?). Skipped.")
    sys.exit(0)
db = sqlite3.connect(f"file:{index}?mode=ro", uri=True)
one = lambda sql, *args: db.execute(sql, args).fetchone()[0]


def fold(s):
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not ("\u0300" <= c <= "\u036f"))
    return s.replace("ß", "s").replace("Ø", "o").replace("ø", "o").replace("Ł", "l").replace("ł", "l").replace("Đ", "d").replace("đ", "d").lower()


srv = Server(a.binary, a.port, mail_root=a.mail, extra=(["--data", a.data] if a.data else []) + ["--no-mail"])
c = Checks()
try:
    # Mail writes while we look, so a count may move between the two reads: take the server's
    # view first, then compare with a small tolerance and say so when it was used.
    health = srv.get("/v1/health")
    total = one("SELECT count(*) FROM messages WHERE deleted = 0")
    c.ok("message count matches Mail's index", abs(health["messages"] - total) <= 5, f"{health['messages']} vs {total}")
    c.eq("mailbox count", health["mailboxes"], one("SELECT count(*) FROM mailboxes"))
    print(f"  {health['messages']} messages, {health['mailboxes']} mailboxes, loaded in {health['load_us'] / 1000:.0f} ms")

    accounts = srv.get("/v1/accounts")["accounts"]
    c.eq("accounts add up to all messages", sum(x["messages"] for x in accounts), health["messages"])
    c.ok("every account that syncs has a name", all(x["name"] for x in accounts if x["kind"] != "local"))

    boxes = srv.get("/v1/mailboxes")["mailboxes"]
    c.eq("mailbox ids are unique", len({b["id"] for b in boxes}), len(boxes))
    roles = collections.Counter(b["role"] for b in boxes)
    synced = [x for x in accounts if x["kind"] != "local"]
    c.ok("every synced account has an inbox", roles["inbox"] >= len(synced), str(dict(roles)))
    wrong = 0
    for b in boxes:
        own = one("SELECT count(*) FROM messages WHERE mailbox = ? AND deleted = 0", b["rowid"])
        labelled = one("SELECT count(*) FROM labels l JOIN messages m ON m.ROWID = l.message_id WHERE l.mailbox_id = ? AND m.mailbox != ? AND m.deleted = 0", b["rowid"], b["rowid"])
        if abs(b["messages"] - (own + labelled)) > 3:
            wrong += 1
    c.eq("mailboxes whose message count differs from Mail's index", wrong, 0)

    # Every message is listed exactly once, newest first, across pages.
    everything = all_pages(srv, "/v1/messages", "messages", limit=500)
    ids = [m["id"] for m in everything]
    c.eq("paging returns every message", len(everything), health["messages"])
    c.eq("ids are unique", len(set(ids)), len(ids))
    c.ok("ids are 16 hex letters", all(len(i) == 16 and int(i, 16) >= 0 for i in ids[:2000]))
    c.ok("newest first", all(everything[i]["date"] >= everything[i + 1]["date"] for i in range(len(everything) - 1)))
    c.eq("row numbers are unique", len({m["rowid"] for m in everything}), len(everything))

    # A message is found by its key and by Mail's row number, and both give the same one.
    for m in everything[:: max(1, len(everything) // 200)]:
        by_key = srv.get(f"/v1/messages/{m['id']}")
        by_row = srv.get(f"/v1/messages/{m['rowid']}")
        if by_key["rowid"] != m["rowid"] or by_row["id"] != m["id"]:
            c.ok("lookup by key and by row agree", False, f"row {m['rowid']}")
            break
    else:
        c.ok("lookup by key and by row agree", True)
    c.eq("an unknown id is 404", srv.status("/v1/messages/0000000000000000"), 404)
    c.eq("an unknown route is 404", srv.status("/v1/nothing"), 404)
    c.eq("an unknown account is 404", srv.status("/v1/messages?account=nope"), 404)

    # Filters agree with Mail's index.
    unread = one("SELECT count(*) FROM messages WHERE deleted = 0 AND read = 0")
    got = len(all_pages(srv, "/v1/messages", "messages", limit=500, unread=1))
    c.ok("unread filter", abs(got - unread) <= 5, f"{got} vs {unread}")
    flagged = one("SELECT count(*) FROM messages WHERE deleted = 0 AND flagged = 1")
    got = len(all_pages(srv, "/v1/messages", "messages", limit=500, flagged=1))
    c.ok("flagged filter", abs(got - flagged) <= 2, f"{got} vs {flagged}")
    for acc in accounts:
        got = len(all_pages(srv, "/v1/messages", "messages", limit=500, account=acc["id"]))
        c.eq(f"account filter ({acc['kind']})", got, acc["messages"])
    inbox = [m for m in all_pages(srv, "/v1/messages", "messages", limit=500, role="inbox")]
    c.eq("role=inbox equals the inbox mailboxes together", len(inbox), sum(b["messages"] for b in boxes if b["role"] == "inbox"))

    # Subject search equals a plain scan of Mail's subjects, for words taken from the subjects
    # themselves (the words are not printed).
    subjects = db.execute("SELECT m.ROWID, coalesce(m.subject_prefix, '') || s.subject FROM messages m JOIN subjects s ON s.ROWID = m.subject WHERE m.deleted = 0").fetchall()
    folded = [(r, fold(s)) for r, s in subjects]
    words = collections.Counter(w for _, s in folded for w in set(s.split()) if len(w) >= 5 and w.isalpha())
    ranked = [w for w, _ in words.most_common(400)]
    probes = ranked[5:400:40] + [w for w, n in words.items() if n == 1][:3]
    bad = 0
    for w in probes:
        want = {r for r, s in folded if w in s}
        res = srv.get("/v1/search", q=w, **{"in": "subject"}, limit=500)
        got = {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q=w, **{"in": "subject"}, limit=500)}
        if got != want or res["total"] != len(want):
            bad += 1
            print(f"  search probe: {len(got)} found, {len(want)} in Mail's index, total says {res['total']}")
    c.eq(f"subject search differs from a plain scan ({len(probes)} probes)", bad, 0)
    c.eq("search without q is 400", srv.status("/v1/search"), 400)

    # Conversations: every message is in the conversation it names.
    convs = srv.get("/v1/conversations", limit=100)["conversations"]
    c.eq("conversations are unique in a page", len({x["id"] for x in convs}), len(convs))
    misses = 0
    for x in convs[:40]:
        full = srv.get(f"/v1/conversations/{x['id']}")
        want = one("SELECT count(*) FROM messages WHERE conversation_id = ? AND deleted = 0", x["id"])
        if full["count"] != want or len(full["messages"]) != want:
            misses += 1
    c.eq("conversations whose size differs from Mail's index", misses, 0)

    # One message: every sampled one opens, and what it says about its files is true.
    newest = srv.get("/v1/messages", limit=150)["messages"]
    spread = everything[::max(1, len(everything) // 250)]
    states, bodies, sources, opened, bad_files, fetched = collections.Counter(), collections.Counter(), collections.Counter(), 0, 0, 0
    for m in newest + spread:
        d = srv.get(f"/v1/messages/{m['id']}")
        opened += 1
        bodies[d["body"]] += 1
        sources[d["text_from"]] += 1
        if d["body"] != "missing" and srv.status(f"/v1/messages/{m['id']}/raw") != 200:
            bad_files += 1
        for f in d["files"]:
            states[f["state"]] += 1
            if f["state"] == "not_downloaded" or fetched >= 150:
                continue
            status, _, body = srv.raw(f"/v1/messages/{m['id']}/files/{f['part']}")
            fetched += 1
            if status != 200 or len(body) != f["size"]:
                bad_files += 1
    print(f"  opened {opened}: body {dict(bodies)}, text from {dict(sources)}, files {dict(states)}, {fetched} fetched")
    c.ok("a message with text gives text", sources["none"] <= opened // 10, str(dict(sources)))
    c.eq("files or raw messages that could not be fetched, or with a wrong size", bad_files, 0)

    # Body search: what it returns holds the words, and it never misses a subject match.
    health = srv.get("/v1/health")
    print(f"  indexed for body search: {health['indexed']} of {health['messages']}")
    if health["indexed"] > 0:
        wrong = missed = looked = 0
        for w in probes[:8]:
            res = srv.get("/v1/search", q=w, limit=15, **{"in": "body"})
            for m in res["messages"]:
                looked += 1
                text = fold(srv.get(f"/v1/messages/{m['id']}")["text"])
                if w not in text or not m.get("snippet"):
                    wrong += 1
            both = {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q=w, limit=500, **{"in": "all"})}
            missed += len({r for r, s in folded if w in s.split()} - both)
        c.eq(f"body search results without the word or a snippet ({looked} looked at)", wrong, 0)
        c.eq("subject matches missing from a search everywhere", missed, 0)
    else:
        print("  body search not checked: nothing is indexed yet")

    # MCP: the same answers through tools.
    status, _, body = srv.raw("/mcp", method="POST", body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "mail_list", "arguments": {"limit": 5}}}))
    listed = json.loads(json.loads(body)["result"]["content"][0]["text"])["messages"]
    c.eq("mcp: mail_list gives the newest", [m["id"] for m in listed], [m["id"] for m in newest[:5]])

    changes = srv.get("/v1/changes", since=health["revision"])
    c.eq("changes since now is not a reset", changes["reset"], False)

    # The ranked search finds what the exact one finds, for words that few messages have.
    import time
    end = time.time() + 30
    while time.time() < end and srv.get("/v1/health")["ranked"] == 0: time.sleep(0.2)
    c.ok("ranked: every message is in the index", abs(srv.get("/v1/health")["ranked"] - health["messages"]) <= 5)
    for w in probes:
        exact = srv.get("/v1/search", q=w, limit=1, **{"in": "body"})
        if 0 < exact["total"] <= 200:
            want = {m["rowid"] for m in srv.get("/v1/search", q=w, limit=500, **{"in": "body"})["messages"]}
            got = {m["rowid"] for m in srv.get("/v1/search", q=w, limit=500)["messages"]}
            # Best match is an order, not a complete list: a word that is there once in a very
            # long mail may come after 500 others. `in=all` is the complete list.
            c.ok("ranked: has nearly all that the exact search has", len(want & got) >= 0.8 * len(want), f"{len(want & got)} of {len(want)}")

    # Speed, on the real mailbox.
    budget = {"/v1/messages?limit=50": 2.0, "/v1/messages?limit=50&role=inbox&unread=1": 2.0, "/v1/conversations?limit=50&role=inbox": 3.0, "/v1/accounts": 3.0, f"/v1/search?q={probes[0]}&in=subject": 10.0, f"/v1/search?q={probes[0]}": 25.0, f"/v1/search?q={probes[0]}&in=body": 25.0, f"/v1/messages/{newest[0]['id']}": 5.0, f"/v1/search?q={probes[0]}+{probes[1]}&limit=20": 15.0}
    for i, (path, limit_ms) in enumerate(budget.items()):
        ms = srv.time(path)
        name = path.split("?")[0] + f" #{i}"
        print(f"  {name:28s} {ms:7.3f} ms (budget {limit_ms})")
        c.ok(f"{name} within {limit_ms} ms", ms <= limit_ms, f"{ms:.3f}")
    # Messages of hundreds of MB or more: the server may not read them whole.
    import subprocess
    found = subprocess.run(["find", a.mail, "-name", "*.emlx", "-size", "+256M"], capture_output=True, text=True).stdout.split("\n")
    huge = [int(os.path.basename(p).split(".")[0]) for p in found if p]
    print(f"  messages over 256 MB: {len(huge)}")
    memory = lambda: int(subprocess.run(["ps", "-o", "rss=", "-p", str(srv.proc.pid)], capture_output=True, text=True).stdout.strip() or 0) // 1024
    before = memory()
    for row in huge:
        if srv.status(f"/v1/messages/{row}") != 200:
            continue  # the file is there and the index row is gone
        d = srv.get(f"/v1/messages/{row}")
        c.ok("a huge message opens and says it is too large", d.get("too_large") is True and d["body"] in ("full", "partial"))
        c.ok("a huge message is not served raw", srv.status(f"/v1/messages/{row}/raw") == 413)
        grown = memory() - before
        print(f"  server memory: {before} MB, and {grown} MB more after a huge message")
        c.ok("a huge message does not fill the memory", grown < 300, f"{grown} MB")
    c.ok("the server is still running", srv.alive())
finally:
    srv.stop()
c.done("e2e-real")
