"""End-to-end test: applemaild against the invented Mail folder.

Builds the search store, starts the server, and compares every answer with
tests/fixtures/out/expected.json. All data here is invented, so failures print what differs.
"""
import argparse, collections, fcntl, hashlib, http.client, json, os, shutil, sqlite3, subprocess, sys, tempfile, unicodedata, urllib.parse
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, HttpError, all_pages

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--fixtures", default="tests/fixtures/out")
p.add_argument("--port", default="0")
p.add_argument("-k", default="", help="run only checks whose name contains this")
a = p.parse_args()

exp = json.load(open(os.path.join(a.fixtures, "expected.json")))
root = os.path.join(a.fixtures, "V10")
accounts_db = os.path.join(a.fixtures, "Accounts4.sqlite")
data = tempfile.mkdtemp(prefix="applemaild-e2e-")
common = ["--mail", root, "--accounts", accounts_db, "--data", data]

M64 = (1 << 64) - 1


def key_hash(seed, data):
    """The server's `hash`, so the test knows what id a message must have."""
    h = seed ^ 14695981039346656037
    for b in data:
        h = ((h ^ b) * 1099511628211) & M64
    h = ((h ^ (h >> 33)) * 18397679294719823053) & M64
    h = ((h ^ (h >> 33)) * 14181476777654086739) & M64
    return h ^ (h >> 33)


def fold(s):
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if not ("\u0300" <= ch <= "\u036f")).lower()


def people(xs):
    return [(x.get("name") or "", x.get("address") or "") for x in xs or []]


def emlx_message(path):
    raw = open(path, "rb").read()
    nl = raw.index(b"\n")
    return raw[nl + 1: nl + 1 + int(raw[:nl].strip())]


def own_files(m):
    """What a list calls a message's attachments: its files, without the pictures its HTML
    shows and without what is inside a forwarded message."""
    return sum(1 for f in m["attachments"] if not f["inline"] and not f["inside"])


c = Checks()
alive = [m for m in exp["messages"] if not m["deleted"]]
by_row = {m["rowid"]: m for m in alive}

# The indexer first, so body search has something to answer from.
r = subprocess.run([a.binary, "index", "--quiet"] + common, capture_output=True, text=True)
c.eq("index exits 0", r.returncode, 0)
r2 = subprocess.run([a.binary, "index", "--quiet"] + common, capture_output=True, text=True)
c.ok("a second index run reads nothing", " 0 read" in r2.stderr, r2.stderr.strip())
# Another indexer at work is no failure. Not being able to start one is.
lock = os.path.join(data, "index.lock")
index_exit = lambda: subprocess.run([a.binary, "index", "--quiet"] + common, capture_output=True, text=True)
with open(lock) as held:
    fcntl.flock(held, fcntl.LOCK_EX)
    c.eq("index beside another one exits 0", index_exit().returncode, 0)
os.remove(lock); os.mkdir(lock); r3 = index_exit(); os.rmdir(lock)
c.eq("index that cannot take its lock exits 1", r3.returncode, 1)
c.ok("index that cannot take its lock says so", "index.lock" in r3.stderr, r3.stderr.strip())

srv = Server(a.binary, a.port, mail_root=root, accounts=accounts_db, extra=["--data", data, "--no-index"])
try:
    health = srv.get("/v1/health")
    c.eq("health: messages", health["messages"], len(alive))
    c.eq("health: mailboxes", health["mailboxes"], len(exp["mailboxes"]))
    with_file = [m for m in alive if not m["file_missing"]]
    c.eq("health: indexed", health["indexed"], len(with_file))

    # Accounts and mailboxes.
    kinds = {"gmail": "imap", "imap": "imap", "exchange": "ews", "ews": "ews", "local": "local"}
    got = {x["id"]: x for x in srv.get("/v1/accounts")["accounts"]}
    for acc in exp["accounts"]:
        g = got.get(acc["uuid"])
        if c.ok(f"account {acc['name']} is listed", g is not None) or g is None:
            if g is None:
                continue
        c.eq(f"account {acc['name']}: name", g["name"], acc["name"])
        c.eq(f"account {acc['name']}: address", g["address"], acc["user"] or "")
        c.eq(f"account {acc['name']}: kind", g["kind"], kinds.get(acc["type"], acc["scheme"]))
        c.eq(f"account {acc['name']}: messages", g["messages"], sum(1 for m in alive if m["account"] == acc["uuid"]))
    boxes = srv.get("/v1/mailboxes")["mailboxes"]
    box_by_row = {b["rowid"]: b for b in boxes}
    for b in exp["mailboxes"]:
        g = box_by_row.get(b["id"])
        if g is None:
            c.ok(f"mailbox {b['path']} is listed", False)
            continue
        c.eq(f"mailbox {b['account'][:4]} {b['path']}: path", unicodedata.normalize("NFC", g["path"]), unicodedata.normalize("NFC", b["path"]))
        if b["role"]:
            c.eq(f"mailbox {b['account'][:4]} {b['path']}: role", g["role"], b["role"])
        inside = [m for m in alive if m["mailbox_id"] == b["id"] or b["path"] in m["labels"] and m["account"] == b["account"]]
        c.eq(f"mailbox {b['account'][:4]} {b['path']}: messages", g["messages"], len(inside))
        c.eq(f"mailbox {b['account'][:4]} {b['path']}: unread", g["unread"], sum(1 for m in inside if not m["read"]))
    c.eq("mailbox filter by account", len(srv.get("/v1/mailboxes", account=exp["accounts"][1]["uuid"])["mailboxes"]), sum(1 for b in exp["mailboxes"] if b["account"] == exp["accounts"][1]["uuid"]))

    # Lists.
    everything = all_pages(srv, "/v1/messages", "messages", limit=37)
    c.eq("list: every message once", sorted(m["rowid"] for m in everything), sorted(by_row))
    c.ok("list: newest first", all(everything[i]["date"] >= everything[i + 1]["date"] for i in range(len(everything) - 1)))
    c.eq("list: ids unique", len({m["id"] for m in everything}), len(everything))
    c.eq("list: unread", sorted(m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", unread=1, limit=500)), sorted(r for r, m in by_row.items() if not m["read"]))
    c.eq("list: flagged", sorted(m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", flagged=1, limit=500)), sorted(r for r, m in by_row.items() if m["flagged"]))
    for role in ("inbox", "sent", "drafts", "trash", "junk", "archive", "all"):
        want = sorted(r for r, m in by_row.items() if role in m["roles"])
        c.eq(f"list: role={role}", sorted(m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", role=role, limit=500)), want)
    for acc in exp["accounts"]:
        c.eq(f"list: account {acc['name']}", sorted(m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", account=acc["uuid"], limit=500)), sorted(r for r, m in by_row.items() if m["account"] == acc["uuid"]))
    dates = sorted(m["date"] for m in alive)
    mid = dates[len(dates) // 2]
    c.eq("list: since", len(all_pages(srv, "/v1/messages", "messages", since=mid, limit=500)), sum(1 for d in dates if d >= mid))
    c.eq("list: until", len(all_pages(srv, "/v1/messages", "messages", until=mid, limit=500)), sum(1 for d in dates if d <= mid))
    known = {r for r, m in by_row.items() if not m["file_missing"] and not m["broken"]}
    c.eq("list: attachments", sorted({m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", attachments=1, limit=500)} & known), sorted(r for r in known if own_files(by_row[r]) > 0))
    brief = srv.get("/v1/messages", brief=1, limit=3)["messages"][0]
    c.ok("list: brief has few fields", set(brief) <= {"id", "date", "from", "subject", "in", "unread", "flagged", "files"} and "id" in brief, str(sorted(brief)))
    for m in exp["messages"]:
        if m["deleted"]:
            c.eq(f"deleted message {m['rowid']} is 404", srv.status(f"/v1/messages/{m['rowid']}"), 404)

    # Ids: made from the account and the Message-ID header, so they can be predicted.
    db = sqlite3.connect(f"file:{exp['paths']['index'] if os.path.isabs(exp['paths']['index']) else os.path.join(a.fixtures, exp['paths']['index'])}?mode=ro", uri=True)
    headers = dict(db.execute("SELECT m.ROWID, g.message_id_header FROM messages m LEFT JOIN message_global_data g ON g.ROWID = m.global_message_id"))
    listed = {m["rowid"]: m for m in everything}
    dupes = {r for rows in exp["duplicates"].values() for r in rows}
    wrong = 0
    for r, m in by_row.items():
        if r in dupes or not headers.get(r):
            continue
        want = "%016x" % key_hash(key_hash(0, m["account"].encode()), headers[r].encode())
        if listed[r]["id"] != want:
            wrong += 1
    c.eq("ids are the hash of account and Message-ID", wrong, 0)
    for mid_header, rows in exp["duplicates"].items():
        ids = {listed[r]["id"] for r in rows if r in listed}
        c.eq(f"copies of one message have ids of their own ({len(rows)} copies)", len(ids), len([r for r in rows if r in listed]))

    # Every message, field by field.
    for r, m in sorted(by_row.items()):
        if a.k and a.k not in m["case"]:
            continue
        name = f"{m['case']} {r}"
        d = srv.get(f"/v1/messages/{r}", html=1)
        c.eq(f"{name}: id lookup", srv.get(f"/v1/messages/{d['id']}")["rowid"], r)
        c.eq(f"{name}: subject", d["subject"], m["subject"])
        c.eq(f"{name}: from", people([d["from"]]) if d["from"] else [], people([m["from"]]) if m["from"] and (m["from"].get("address") or m["from"].get("name")) else [])
        c.eq(f"{name}: to", people(d.get("to")), people(m["to"]))
        c.eq(f"{name}: cc", people(d.get("cc")), people(m["cc"]))
        c.eq(f"{name}: date", d["date"], m["date"])
        c.eq(f"{name}: sent", d["sent"], m["date_sent"])
        for flag in ("read", "flagged", "answered", "forwarded"):
            c.eq(f"{name}: {flag}", d[flag], m[flag])
        c.eq(f"{name}: role", d["role"], m["role"] or "other")
        c.eq(f"{name}: labels", len(d.get("labels", [])), len(m["labels"]))
        c.eq(f"{name}: conversation", d["conversation"], m["conversation"])
        if m["file_missing"]:
            c.eq(f"{name}: body", d["body"], "missing")
            c.eq(f"{name}: raw is 404", srv.status(f"/v1/messages/{r}/raw"), 404)
            continue
        c.eq(f"{name}: body", d["body"], "partial" if m["partial"] else "full")
        path = os.path.join(a.fixtures, m["file"])
        status, head, raw = srv.raw(f"/v1/messages/{r}/raw")
        c.ok(f"{name}: raw is the message in the file", status == 200 and raw == emlx_message(path))
        if m["broken"]:
            continue
        c.eq(f"{name}: message_id", d["message_id"], (m["message_id"] or "").strip("<>"))
        c.eq(f"{name}: in_reply_to", d.get("in_reply_to", ""), (m["in_reply_to"] or "").strip("<>"))
        c.eq(f"{name}: references", d.get("references", []), [x.strip("<>") for x in m["references"]])
        if m["body_text"] is not None:
            c.eq(f"{name}: text", d["text"].strip(), m["body_text"].strip())
            if m["body_text"].strip():
                c.eq(f"{name}: text_from", d["text_from"], "plain")
        elif m["has_html"]:
            c.eq(f"{name}: text_from", d["text_from"], "html")
        if m["has_html"]:
            c.ok(f"{name}: html is given", bool(d.get("html")))
            text = d["text"] if m["body_text"] is None else d.get("html", "")
            if m["body_text"] is None:
                c.ok(f"{name}: html text has its words", all(w in text for w in m["html_words"]), str([w for w in m["html_words"] if w not in text]))
                c.ok(f"{name}: html text leaves out hidden words", not any(w in text for w in m["html_absent"]))
        # Files.
        c.eq(f"{name}: attachments", d["attachments"], own_files(m))
        want = {f["part"]: f for f in m["attachments"]}
        got_files = {f["part"]: f for f in d["files"]}
        c.eq(f"{name}: files", sorted(got_files), sorted(want))
        for part, f in want.items():
            g = got_files.get(part)
            if g is None:
                continue
            c.eq(f"{name}: file {part} name", unicodedata.normalize("NFC", g["name"]), unicodedata.normalize("NFC", f["name"] or ""))
            c.eq(f"{name}: file {part} type", g["type"], f["mime"])
            state = "in_message" if f["in_file"] else ("saved" if f["on_disk"] else "not_downloaded")
            c.eq(f"{name}: file {part} state", g["state"], state)
            status, head, body = srv.raw(f"/v1/messages/{r}/files/{part}")
            if state == "not_downloaded":
                c.eq(f"{name}: file {part} bytes are 409", status, 409)
                continue
            if f.get("truncated"):
                continue
            c.eq(f"{name}: file {part} size", g["size"], f["size"])
            c.ok(f"{name}: file {part} bytes", status == 200 and hashlib.sha256(body).hexdigest() == f["sha256"], f"status {status}, {len(body)} bytes")
            where = srv.get(f"/v1/messages/{r}/files/{part}", path=1)
            c.ok(f"{name}: file {part} path", os.path.isfile(where["path"]) and hashlib.sha256(open(where["path"], "rb").read()).hexdigest() == f["sha256"])
        c.eq(f"{name}: an unknown file is 404", srv.status(f"/v1/messages/{r}/files/99.99"), 404)

    # Conversations.
    for t in exp["threads"]:
        rows = [r for r in t["rowids"] if r in by_row]
        full = srv.get(f"/v1/conversations/{t['conversation']}")
        c.eq(f"conversation {t['conversation']}: messages", sorted(m["rowid"] for m in full["messages"]), sorted(rows))
        c.ok(f"conversation {t['conversation']}: oldest first", all(full["messages"][i]["date"] <= full["messages"][i + 1]["date"] for i in range(len(full["messages"]) - 1)))
        c.eq(f"conversation {t['conversation']}: by message", srv.get(f"/v1/messages/{rows[0]}/conversation")["id"], t["conversation"])
        c.eq(f"conversation {t['conversation']}: unread", full["unread"], sum(1 for r in rows if not by_row[r]["read"]))
    convs = all_pages(srv, "/v1/conversations", "conversations", limit=40)
    c.eq("conversations: each once", len(convs), len({m["conversation"] for m in alive}))
    c.eq("conversations: counts add up", sum(x["count"] for x in convs), len(alive))

    # Search.
    for probe in exp["search"]["probes"]:
        w = probe["word"]
        want = sorted(r for r in probe["subject_folded"] if r in by_row)
        got_rows = sorted(m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q=w, limit=500, **{"in": "subject"}))
        c.eq(f"search subject '{w}'", got_rows, want)
        c.eq(f"search subject '{w}': total", srv.get("/v1/search", q=w, **{"in": "subject"})["total"], len(want))
    words = collections.defaultdict(set)
    for r, m in by_row.items():
        if m["body_text"] and not m["file_missing"] and not m["broken"]:
            for tok in "".join(ch if ch.isalnum() else " " for ch in fold(m["body_text"])).split():
                words[tok].add(r)
    plain_only = {r for r, m in by_row.items() if m["body_text"] and not m["has_html"] or m["body_text"]}
    picked = [w for w in sorted(words, key=lambda w: (-len(words[w]), w)) if len(w) > 3][:6] + [w for w in sorted(words) if len(words[w]) == 1][:6]
    for w in picked:
        got_rows = {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q=w, limit=500, **{"in": "body"})}
        c.ok(f"search body '{w}' finds every plain text with the word", words[w] <= got_rows, f"missing {sorted(words[w] - got_rows)[:5]}")
        res = srv.get("/v1/search", q=w, limit=5, **{"in": "body"})
        c.ok(f"search body '{w}': snippets hold the word", all(w in fold(m.get("snippet", "")) for m in res["messages"] if m["rowid"] in words[w]), "")
    two = picked[0] + " " + picked[1]
    got_rows = {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q=two, limit=500, **{"in": "body"})}
    c.ok("search body: two words must both be there", (words[picked[0]] & words[picked[1]]) <= got_rows and all(r not in got_rows for r in (words[picked[0]] ^ words[picked[1]]) if r in plain_only and not by_row[r]["has_html"]))
    c.eq("search: unknown word finds nothing", srv.get("/v1/search", q="zzzqqqxxx", **{"in": "all"})["total"], 0)
    c.eq("search: a quote in q is safe", srv.status("/v1/search?q=" + urllib.parse.quote('a" OR b NEAR(')), 200)
    c.eq("search: no q is 400", srv.status("/v1/search"), 400)
    c.ok("search: all finds what subject finds", {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q="lighthouse", limit=500, **{"in": "subject"})} <= {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q="lighthouse", limit=500)})

    # Errors, and the read-only rule as a client sees it.
    c.eq("unknown message is 404", srv.status("/v1/messages/999999999"), 404)
    c.eq("unknown mailbox is 404", srv.status("/v1/messages?mailbox=0000000000000000"), 404)
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        c.ok(f"{method} on a message is refused", srv.raw(f"/v1/messages/{alive[0]['rowid']}", method=method)[0] in (404, 405))

    # The ranked search, which is the default. It is built beside the server after the start.
    import time as clock
    end = clock.time() + 20
    while clock.time() < end and srv.get("/v1/health")["ranked"] == 0: clock.sleep(0.05)
    c.eq("best: every message is in the index", srv.get("/v1/health")["ranked"], srv.get("/v1/health")["messages"])
    best = lambda q, **more: srv.get("/v1/search", q=q, **more)
    exact = {m["rowid"] for m in all_pages(srv, "/v1/search", "messages", q="lighthouse", limit=500, **{"in": "all"})}
    res = best("lighthouse", limit=500)
    c.eq("best: is the default", res.get("order"), "best")
    c.ok("best: finds what the exact search finds", exact <= {m["rowid"] for m in res["messages"]}, f"{len(exact)} exact, {len(res['messages'])} best")
    c.ok("best: says which words matched", all(m["matched"] for m in res["messages"]))
    top = lambda q: {m["rowid"] for m in best(q, limit=len(exact) + 20)["messages"]}
    c.ok("best: a slip still finds it", len(exact & top("lighthuose")) >= len(exact) * 0.9)
    c.ok("best: a part of the word still finds it", len(exact & top("ighthous")) >= len(exact) * 0.9)
    c.ok("best: two ways of asking", len(exact & top("zzzqqqxxx | lighthouse")) >= len(exact) * 0.9)
    pages = []; before = None
    while True:
        r = best("lighthouse", limit=7, **({"before": before} if before else {})); pages += [m["rowid"] for m in r["messages"]]; before = r.get("next")
        if not before or len(pages) > 2000: break
    c.eq("best: pages give each message once, in order", pages, [m["rowid"] for m in res["messages"]])
    c.ok("best: filters hold", all(not m["read"] for m in best("lighthouse", unread=1, limit=500)["messages"]))
    c.eq("best: nothing for a word nobody wrote", best("zzzqqqxxxyyy")["messages"], [])
    c.ok("best: a quoted phrase is searched exactly", "order" not in best('"lighthouse"'))
    for m in alive:
        for f in (m.get("files") or [])[:1]:
            name = f.get("name") or ""
            if len(name) > 8 and name.isascii() and not f.get("inline"):
                hits = [x["rowid"] for x in best(name, limit=50)["messages"]]
                c.ok("best: found by the name of its attachment", m["rowid"] in hits, f"row {m['rowid']}")
                break

    # The door: no token, a wrong one, another name for this Mac, a web page.
    st_ = os.stat(srv.token_file)
    c.eq("door: only the user can read the token", oct(st_.st_mode & 0o777), "0o600")
    c.eq("door: the token is 32 random bytes", len(srv.token), 64)
    c.eq("door: `applemaild token` prints it", subprocess.run([a.binary, "token"] + common, capture_output=True, text=True).stdout.strip(), srv.token)
    c.eq("door: `applemaild token --header`", json.loads(subprocess.run([a.binary, "token", "--header"] + common, capture_output=True, text=True).stdout), {"Authorization": f"Bearer {srv.token}"})
    door = [("no token", {"Authorization": None}, 401), ("a wrong token", {"Authorization": "Bearer " + "0" * 64}, 401), ("half the token", {"Authorization": "Bearer " + srv.token[:32]}, 401),
            ("another host name", {"Host": f"evil.example:{srv.port}"}, 403), ("a web page", {"Origin": "https://evil.example"}, 403), ("a local file in a browser", {"Origin": "null"}, 403)]
    for path in ("/v1/health", "/v1/messages", "/v1/search?q=lighthouse", f"/v1/messages/{alive[0]['rowid']}/raw", "/nowhere"):
        for what, head, want in door:
            status, _, body = srv.raw(path, headers=head)
            c.eq(f"door: {what} at {path.split('?')[0]}", status, want)
            c.ok("door: a refusal says nothing about mail", len(body) < 200)
    for what, head, want in door:
        c.eq(f"door: {what} at /mcp", srv.raw("/mcp", "POST", '{"jsonrpc":"2.0","id":1,"method":"tools/list"}', head)[0], want)
        c.eq(f"door: {what} at /v1/refresh", srv.raw("/v1/refresh", "POST", "", head)[0], want)
    status, head, _ = srv.raw("/v1/messages", "OPTIONS", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization", "Authorization": None})
    c.ok("door: a page gets no leave to ask", status == 403 and not any(k.lower().startswith("access-control") for k in head))
    c.eq("door: localhost is this Mac too", srv.raw("/v1/health", headers={"Host": f"localhost:{srv.port}"})[0], 200)

    # Requests nobody should send. A crash here would take the whole server down, so each
    # must get an answer and leave the server running.
    row = alive[0]["rowid"]
    odd = [
        "/v1/messages?limit=abc", "/v1/messages?limit=-1", "/v1/messages?limit=99999999999999999999", "/v1/messages?before=garbage",
        "/v1/messages?before=9999999999999999999999.1", "/v1/messages?before=.", "/v1/messages?since=9999-99-99&until=0000-00-00",
        "/v1/messages?since=-5&until=abc", "/v1/messages?role=nothing", "/v1/messages?mailbox=%ff%fe", "/v1/messages?account=%00",
        "/v1/messages?unread=&flagged=&attachments=", "/v1/messages?" + "&".join(f"k{i}=v" for i in range(300)),
        "/v1/search?q=%ff%fe%fd", "/v1/search?q=%00", "/v1/search?q=%", "/v1/search?q=%2", "/v1/search?q=" + "a" * 6000,
        "/v1/search?q=" + urllib.parse.quote("\"" * 51), "/v1/search?q=*", "/v1/search?q=" + urllib.parse.quote("* \" ( ) : ^ - + NEAR AND OR NOT"),
        "/v1/search?q=a&in=nowhere", "/v1/search?q=%7C%7C%7C", "/v1/search?q=" + "%7C".join(["lighthouse"] * 60), "/v1/search?q=lighthouse&before=-1", "/v1/search?q=lighthouse&before=99999999999999", "/v1/search?q=" + "ab" * 40 + "&limit=500", "/v1/search?q=a&in=body&before=x", "/v1/search?q=" + urllib.parse.quote("é" * 500) + "&in=body",
        "/v1/search?q=" + "+".join(["lighthouse"] * 40), "/v1/search?q=%F0%9F%98%80&in=body",
        f"/v1/messages/{row}?max_chars=-3", f"/v1/messages/{row}?max_chars=1", f"/v1/messages/{row}?max_chars=abc&html=maybe",
        f"/v1/messages/{row}/files/..%2F..%2F..%2Fetc%2Fpasswd", f"/v1/messages/{row}/files/%00", f"/v1/messages/{row}/files/1.1.1.1.1.1.1.1",
        f"/v1/messages/{row}/files/2?path=1", "/v1/messages/-1", "/v1/messages/99999999999999999999999999", "/v1/messages/%ff",
        "/v1/messages/ffffffffffffffff", "/v1/messages/0x10", "/v1/conversations/abc", "/v1/conversations/-9223372036854775808",
        "/v1/conversations?limit=0", "/v1/changes?since=abc", "/v1/changes?since=-1", "/v1/changes?since=18446744073709551615",
        "/v1/mailboxes?account=", "/v1//messages", "/v1/messages/", "/%2e%2e/%2e%2e/etc/passwd", "/v1/health?" + "x" * 7000,
    ]
    for path in odd:
        try:
            status = srv.status(path)
        except Exception as e:
            status = repr(e)
        c.ok(f"an odd request gets an answer: {path[:60]}", status in (200, 400, 404, 409, 414, 431), str(status))
    # A filter that is misspelled or makes no sense is refused by name: left out, it would give more
    # than was asked for, and a cursor left out gives the first page again, for ever.
    lists = ("/v1/messages?", "/v1/conversations?", "/v1/search?q=lighthouse&", "/v1/search?q=lighthouse&in=subject&")
    wrong = [("unread", "maybe"), ("unread", ""), ("flagged", "yes"), ("attachments", "2"), ("brief", "on"), ("since", "nonsense"), ("until", "2026-13-01"),
             ("since", "2026-02-30"), ("limit", "abc"), ("limit", "0"), ("limit", "501"), ("role", "inbx"), ("in", "nowhere"), ("before", "garbage"), ("before", ""), ("unred", "1"), ("Unread", "1")]
    refused = [(at + f"{k}={v}", k) for at in lists for k, v in wrong if not (k == "in" and "in=" in at)]
    refused += [("/v1/messages?unread=1&unread=0", "unread"), ("/v1/messages?before=20", "before"), ("/v1/messages?q=a&in=body", "in"), ("/v1/search?q=lighthouse&in=all&before=20", "before"),
                ("/v1/mailboxes?acount=x", "acount"), ("/v1/accounts?unread=1", "unread"), ("/v1/health?x=1", "x"), ("/v1/changes?sinc=1", "sinc"), ("/v1/events?sinc=1", "sinc"),
                (f"/v1/messages/{row}?max_chars=-3", "max_chars"), (f"/v1/messages/{row}?html=maybe", "html"), (f"/v1/messages/{row}/files/2?pth=1", "pth"), (f"/v1/messages/{row}/raw?html=1", "html")]
    def refusal(path):
        """(status, body); no body when it is taken, because that of `/v1/events` never ends."""
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
        try:
            conn.request("GET", path, headers={"Authorization": f"Bearer {srv.token}"}); r = conn.getresponse()
            return r.status, r.read() if r.status != 200 else b"{}"
        finally:
            conn.close()
    for path, name in refused:
        status, raw = refusal(path)
        c.ok(f"refused by name: {path}", status == 400 and f"'{name}'" in json.loads(raw)["error"]["message"], f"{status} {raw[:120]}")
    for path in ("/v1/messages?unread=true&flagged=0&attachments=false&brief=1&since=2024-02-29&until=1798502400&limit=500&role=outbox", "/v1/messages?&limit=5&", f"/v1/messages/{row}?html=1&max_chars=0"):
        c.eq(f"still taken: {path}", srv.status(path), 200)
    for tool, arguments, name in (("mail_list", {"unread": "maybe"}, "unread"), ("mail_list", {"unred": True}, "unred"), ("mail_list", {"q": "lighthouse"}, "q"), ("mail_search", {"q": "lighthouse", "since": "last week"}, "since"),
                                  ("mail_search", {"q": "lighthouse", "limit": 5000}, "limit"), ("mail_read", {"id": str(row), "max": 5}, "max"), ("mail_folders", {"account": "x"}, "account")):
        out = json.loads(srv.raw("/mcp", method="POST", body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}))[2])["result"]
        c.ok(f"MCP {tool}: {name} is refused by name", out["isError"] and f"'{name}'" in out["content"][0]["text"], str(out)[:200])
    for body in ("", "{", "[]", "null", "{\"jsonrpc\":\"2.0\",\"id\":1}", "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\"}",
                 "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"mail_read\",\"arguments\":{\"id\":{\"a\":[1,2]}}}}",
                 "{\"jsonrpc\":\"2.0\",\"id\":\"x\",\"method\":\"tools/call\",\"params\":{\"name\":\"mail_search\",\"arguments\":{\"q\":\"\\u0000\\ud83d\",\"limit\":-4}}}",
                 "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"mail_file\",\"arguments\":{\"id\":\"1\",\"part\":\"../../x\"}}}",
                 "\xff\xfe", "{\"method\":" + "[" * 3000):
        try:
            status = srv.raw("/mcp", method="POST", body=body.encode("latin-1"))[0]
        except Exception as e:
            status = repr(e)
        c.ok(f"an odd MCP message gets an answer: {body[:40]!r}", status in (200, 202, 400, 413), str(status))
    c.ok("the server survived the odd requests", srv.alive() and srv.get("/v1/health")["status"] == "ok")

    # MCP.
    def rpc(method, params=None):
        status, _, body = srv.raw("/mcp", method="POST", body=json.dumps({"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}}))
        return json.loads(body)
    tools = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
    c.ok("mcp: only reading tools", all(t.startswith("mail_") for t in tools) and not any(w in " ".join(tools) for w in ("send", "delete", "move", "reply", "mark", "flag")), str(tools))
    out = rpc("tools/call", {"name": "mail_search", "arguments": {"q": "lighthouse", "in": "subject"}})["result"]
    c.eq("mcp: search total", json.loads(out["content"][0]["text"])["total"], len([r for r in exp["search"]["probes"][0]["subject_folded"] if r in by_row]))
    one = json.loads(rpc("tools/call", {"name": "mail_read", "arguments": {"id": str(alive[0]["rowid"])}})["result"]["content"][0]["text"])
    c.eq("mcp: read gives the message", one["rowid"], alive[0]["rowid"])
    c.ok("the server is still running", srv.alive())
finally:
    srv.stop()
    shutil.rmtree(data, ignore_errors=True)
c.done("e2e")
