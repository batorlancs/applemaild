"""Live updates (`GET /v1/events`) on a copy of the invented mail that changes under the server.

The main check is a client that knows the mailbox only from its events: after many random
changes, dropped connections and a restart of the server, its copy must equal the truth.
Without `--part` all parts run beside each other.
"""
import argparse, json, os, random, shutil, socket, sqlite3, statistics, subprocess, sys, tempfile, threading, time
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, HttpError, all_pages, run_parts

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild"); p.add_argument("--fixtures", default="tests/fixtures/out"); p.add_argument("--port", default="0")
p.add_argument("--steps", type=int, default=60); p.add_argument("--seed", type=int, default=1)
p.add_argument("--part", default="")
a = p.parse_args()
PARTS = ("listeners", "client", "torn", "hidden", "quiet")
if not a.part: run_parts(__file__, PARTS, [f"--{k}={v}" for k, v in vars(a).items() if k != "part"])
R = random.Random(a.seed)
work = tempfile.mkdtemp(prefix="applemaild-live-"); root = os.path.join(work, "mail")
shutil.copytree(a.fixtures, root)
mutate_py = os.path.join(os.path.dirname(__file__), "../fixtures/mutate.py")
truth = lambda: json.load(open(os.path.join(root, "expected.json")))


def mutate(*args):
    r = subprocess.run([sys.executable, mutate_py, "--root", root, *map(str, args)], check=True, capture_output=True, text=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


def start():
    return Server(a.binary, a.port, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", os.path.join(work, "data")])


class Events:
    """One open stream. `next` gives (event name, id, data) or None when nothing came in time."""

    def __init__(self, srv, since=None, last=None, headers=None, method="GET"):
        self.s = socket.create_connection(("127.0.0.1", srv.port), timeout=5)
        h = {"Host": f"127.0.0.1:{srv.port}", "Authorization": f"Bearer {srv.token}", "Accept": "text/event-stream"}
        if last is not None: h["Last-Event-ID"] = str(last)
        h.update(headers or {})
        path = "/v1/events" + (f"?since={since}" if since is not None else "")
        self.s.sendall((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items() if v is not None) + "\r\n").encode())
        self.buf = b""; self.comments = 0; self.closed = False
        while b"\r\n\r\n" not in self.buf: self.more()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.status = int(head.split()[1]); self.head = head.decode().lower(); self.chunked = "transfer-encoding: chunked" in self.head

    def more(self):
        d = self.s.recv(65536)
        if not d: self.closed = True; raise EOFError
        self.buf += d

    def next(self, limit=5.0):
        end = time.time() + limit
        while True:
            text = self.buf.replace(b"\r\n", b"\n")
            while b"\n\n" in text:
                block, text = text.split(b"\n\n", 1); self.buf = text
                f = {}
                for line in block.decode().split("\n"):
                    if line.startswith(":"): self.comments += 1; continue
                    k, _, v = line.partition(":"); f[k] = f.get(k, "") + v.removeprefix(" ")
                if "data" in f: return f.get("event"), f.get("id"), json.loads(f["data"])
            left = end - time.time()
            if left <= 0: return None
            self.s.settimeout(left)
            try: self.more()
            except (TimeoutError, socket.timeout): return None
            except (EOFError, OSError): self.closed = True; return None

    def close(self): self.s.close()


class Model:
    """A client: it loads its lists when told to start over, and else only what changed."""

    def __init__(self): self.mail, self.rev, self.loads, self.events = {}, None, 0, 0
    entry = staticmethod(lambda m: (m["rowid"], m["read"], m["flagged"], m["mailbox"], m["attachments"], m["subject"]))

    def take(self, srv, event):
        _, id_, d = event; self.events += 1
        if d["reset"]:
            self.loads += 1; self.mail = {m["id"]: self.entry(m) for m in all_pages(srv, "/v1/messages", "messages", limit=500)}
        for ch in d["changes"]:
            if ch["what"] == "removed": self.mail.pop(ch["id"], None); continue
            try: self.mail[ch["id"]] = self.entry(srv.get(f"/v1/messages/{ch['id']}"))
            except HttpError as e:
                if e.status != 404: raise
                self.mail.pop(ch["id"], None)
        self.rev = d["revision"]

def index_db():
    """Mail's index in the test folder, to change it the way Mail does."""
    return sqlite3.connect(os.path.join(root, "V10/MailData/Envelope Index"), isolation_level=None, timeout=5, check_same_thread=False)


def listeners():
    """The door, the shape of an event, and every listener told of every change."""
    # The door and the shape of the answer.
    for what, head, want in (("no token", {"Authorization": None}, 401), ("a wrong token", {"Authorization": "Bearer x"}, 401), ("a web page", {"Origin": "https://evil.example"}, 403), ("another host", {"Host": "evil.example"}, 403)):
        e = Events(srv, headers=head); c.eq(f"door: {what}", e.status, want); e.close()
    e = Events(srv, method="POST"); c.eq("only GET", e.status, 405); e.close()
    t = time.time(); e = Events(srv); first = e.next()
    c.eq("it is an event stream", (e.status, "content-type: text/event-stream" in e.head), (200, True))
    c.ok("the first event comes at once", time.time() - t < 0.1, f"{time.time() - t:.3f} s")
    rev = srv.get("/v1/health")["revision"]
    c.eq("without a revision: start over", (first[0], first[1], first[2]["reset"], first[2]["changes"], first[2]["revision"]), ("changes", str(rev), True, [], rev))
    e2 = Events(srv, since=rev); got = e2.next()
    c.eq("with the current revision: nothing missed", (got[2]["reset"], got[2]["changes"]), (False, []))
    c.eq("a revision from the future: start over", Events(srv, since=rev + 5).next()[2]["reset"], True)
    c.eq("not a number: start over", Events(srv, since="abc").next()[2]["reset"], True)
    c.eq("quiet when nothing happens", e.next(1.0), None)

    # New mail reaches every listener, with the same event.
    t = time.time(); did = mutate("add", "--subject", "Live one", "--body", "first"); done = time.time()
    got, got2 = e.next(), e2.next(); took.append(time.time() - done)
    new = srv.get(f"/v1/messages/{did['rowid']}")
    c.eq("new mail: added, by its id", [(x["what"], x["id"]) for x in got[2]["changes"]], [("added", new["id"])])
    c.eq("new mail: every listener gets the same", got, got2)
    c.eq("the event says what /v1/changes says", srv.get("/v1/changes", since=rev), got[2])
    c.eq("the event's id is the revision", int(got[1]), got[2]["revision"])
    rev = got[2]["revision"]
    for how in ("read", "flag", "unflag", "unread", "expunge"):
        mutate(how, did["rowid"]); done = time.time(); got = e.next(); took.append(time.time() - done)
        c.eq(f"{how}: one change", [(x["what"], x["id"]) for x in got[2]["changes"]], [("removed" if how == "expunge" else "changed", new["id"])])

    # Mail lists a message before its text is there.
    did = mutate("add", "--subject", "Late text", "--body", "the word snorkelbell", "--late"); got = e.next(); key = got[2]["changes"][0]["id"]
    c.eq("late text: listed without a body", srv.get(f"/v1/messages/{key}")["body"], "missing")
    late = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".late")]
    os.rename(late[0], late[0][:-5]); done = time.time(); got = e.next()
    c.ok("late text: the client is told when it comes", got and [(x["what"], x["id"]) for x in got[2]["changes"]] == [("changed", key)], str(got))
    c.ok("late text: within 1.5 s", time.time() - done < 1.5, f"{time.time() - done:.2f} s")
    c.eq("late text: the body is there then", srv.get(f"/v1/messages/{key}")["body"], "full")
    end = time.time() + 10
    while time.time() < end and not srv.get("/v1/search", q="snorkelbell", **{"in": "body"})["total"]: time.sleep(0.1)
    c.eq("late text: it becomes searchable by itself", srv.get("/v1/search", q="snorkelbell", **{"in": "body"})["total"], 1)

    # A listener that was away gets exactly what it missed, by `since` or by Last-Event-ID.
    e.close(); e2.close(); rev = srv.get("/v1/health")["revision"]
    ids = []
    for n in range(3): ids.append(srv_id := mutate("add", "--subject", f"Missed {n}")["rowid"]); time.sleep(0.5)
    time.sleep(1)
    want = srv.get("/v1/changes", since=rev)
    c.eq("missed: three changes", len([x for x in want["changes"] if x["what"] == "added"]), 3)
    c.eq("missed: by since", Events(srv, since=rev).next()[2], want)
    c.eq("missed: by Last-Event-ID, which wins", Events(srv, since=1, last=rev).next()[2], want)

    # Many listeners, some gone without a word, some that never read. The server stays quick.
    many = [Events(srv, since=rev) for _ in range(60)]
    for x in many[:20]: x.close()
    mutate("add", "--subject", "For many")
    seen = 0
    for x in many[20:]:
        while (got := x.next(4)) and not any(srv.get(f"/v1/messages/{ch['id']}")["subject"] == "For many" for ch in got[2]["changes"] if ch["what"] == "added"): pass
        seen += got is not None
    c.eq("40 listeners at once all hear of new mail", seen, 40)
    c.ok("requests stay quick beside them", srv.time("/v1/messages?limit=50") < 2.0)
    for x in many[20:]: x.close()
    print(f"  an event arrives {statistics.median(took) * 1000:.0f} ms after Mail's index changed (slowest {max(took) * 1000:.0f} ms)")


def client():
    """The client that lives from events alone."""
    global srv
    rev = srv.get("/v1/health")["revision"]
    model = Model(); e = Events(srv); drops = restarts = 0
    live = [m["rowid"] for m in truth()["messages"] if not m["deleted"]]
    for step in range(a.steps):
        do = R.choice(["add", "add", "read", "unread", "flag", "unflag", "expunge", "move", "drop", "late"]) if step != a.steps // 2 else "restart"
        row = R.choice(live)
        try:
            if do == "add": live.append(mutate("add", "--subject", f"Step {step}")["rowid"])
            elif do == "late":
                live.append(mutate("add", "--subject", f"Step {step}", "--late")["rowid"]); time.sleep(0.3)
                for d, _, fs in os.walk(root):
                    for f in fs:
                        if f.endswith(".late"): os.rename(os.path.join(d, f), os.path.join(d, f[:-5]))
            elif do == "expunge": mutate("expunge", row); live.remove(row)
            elif do == "move": did = mutate("move", row, "Archive", "--renumber"); live.remove(row); live.append(did["new_rowid"])
            elif do in ("drop", "restart"):
                e.close(); drops += 1
                if do == "restart": srv.stop(); mutate("add", "--subject", "While it was down"); srv = start(); restarts += 1; live = [m["rowid"] for m in truth()["messages"] if not m["deleted"]]
                e = Events(srv, last=model.rev)
            else: mutate(do, row)
        except subprocess.CalledProcessError: pass  # this message has no Archive to go to
        while R.random() < 0.6 and (got := e.next(0.4)): model.take(srv, got)
    while got := e.next(4): model.take(srv, got)
    want = {m["id"]: Model.entry(m) for m in all_pages(srv, "/v1/messages", "messages", limit=500)}
    c.eq("model: the same messages as the server", sorted(model.mail), sorted(want))
    c.eq("model: each as the server has it", [k for k in want if model.mail.get(k) != want[k]], [])
    c.eq("model: the same rows as the truth", sorted(v[0] for v in model.mail.values()), sorted(m["rowid"] for m in truth()["messages"] if not m["deleted"]))
    c.eq("model: it loaded its lists twice, at the start and after the restart", model.loads, 2)
    print(f"  {a.steps} steps, {model.events} events, {drops} dropped connections, {restarts} restart")

    # A revision from before the restart never passes for a current one, however much happened.
    c.eq("after a restart: an old revision starts over, in /v1/changes too", srv.get("/v1/changes", since=rev)["reset"], True)


def torn():
    """Mail writes while the server reads. A message must never be shown without its subject or
    sender, which are in other tables: all of one load has to come from the same moment."""
    db, writer = index_db(), index_db()
    cols = lambda t: [r[1] for r in db.execute(f"PRAGMA table_info({t})") if r[1] != "ROWID"]
    like = db.execute("SELECT ROWID, global_message_id, subject, sender FROM messages WHERE deleted=0 AND sender IS NOT NULL AND global_message_id IS NOT NULL ORDER BY ROWID DESC LIMIT 1").fetchone()
    torn, whole, stop = [], 0, threading.Event(); e = Events(srv); e.next()
    def write():
        n = 0
        while not stop.is_set():
            n += 1; writer.execute("BEGIN IMMEDIATE")
            g = insert("message_global_data", message_id=2**50 + n, message_id_header=f"<hot.{n}@arrival.example>")
            insert("messages", subject=insert("subjects", subject=f"Hot {n}"), sender=insert("addresses", address=f"hot{n}@arrival.example", comment=""), global_message_id=g, subject_prefix="")
            writer.execute("COMMIT"); time.sleep(0.002)
    shape = {t: (cols(t), db.execute(f"SELECT {','.join(cols(t))} FROM {t} WHERE ROWID=?", (r,)).fetchone()) for t, r in (("message_global_data", like[1]), ("messages", like[0]), ("subjects", like[2]), ("addresses", like[3]))}
    def insert(table, **new):
        names, vals = shape[table]; d = dict(zip(names, vals)); d.update(new)
        return writer.execute(f"INSERT INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})", list(d.values())).lastrowid
    w = threading.Thread(target=write); w.start(); end = time.time() + 12
    while time.time() < end:
        if not (got := e.next(1)): continue
        for ch in got[2]["changes"][:8]:  # the newest come first, and only those can be half there
            m = srv.get(f"/v1/messages/{ch['id']}")
            if (m["subject"] or "").startswith("Hot") and (m["from"] or {}).get("address", "").startswith("hot"): whole += 1
            else: torn.append(m["rowid"])
    stop.set(); w.join()
    c.ok("while Mail writes: new messages were looked at", whole > 20, str(whole)); c.eq("while Mail writes: none without its subject or sender", torn, [])
    # And when a subject or sender does change later, the client is told.
    while e.next(2): pass
    row, key = db.execute("SELECT max(ROWID) FROM messages").fetchone()[0], None
    key = next(m["id"] for m in all_pages(srv, "/v1/messages", "messages", limit=500) if m["rowid"] == row)
    db.execute("UPDATE messages SET subject=? WHERE ROWID=?", (insert("subjects", subject="Another subject"), row)); got = e.next()
    c.eq("a new subject is a change", got and [(x["what"], x["id"]) for x in got[2]["changes"]], [("changed", key)])


def hidden():
    """Mail writes to its index at every check for new mail. Without news that must not cost a
    load, and whatever is news must still be seen, also two opposite changes at the same moment."""
    db = index_db(); e = Events(srv); e.next()
    # The server knows what the index holds from its first look on: until then any write costs a load.
    db.execute("UPDATE messages SET flagged=1-flagged WHERE ROWID=(SELECT max(ROWID) FROM messages WHERE deleted=0)")
    while e.next(2): pass
    loads = srv.get("/v1/health")["reloads"]
    db.execute("CREATE TABLE IF NOT EXISTS e2e_noise (x)")
    for n in range(8): db.execute("INSERT INTO e2e_noise VALUES (?)", (n,)); time.sleep(0.4)
    c.eq("a write without news costs no load", srv.get("/v1/health")["reloads"], loads); c.eq("a write without news is no event", e.next(0.5), None)
    # What Mail writes at a check, `properties` and counters in `mailboxes`, costs not even a look.
    db.execute("CREATE TABLE IF NOT EXISTS properties (key TEXT PRIMARY KEY, value TEXT)"); db.execute("INSERT OR REPLACE INTO properties VALUES ('e2e', '0')"); time.sleep(1.5)
    counter = next(r[1] for r in db.execute("PRAGMA table_info(mailboxes)") if r[1] not in ("ROWID", "url") and "INT" in r[2].upper() and not r[5])
    def noise(n): db.execute("UPDATE properties SET value=? WHERE key='e2e'", (str(n),)); db.execute(f"UPDATE mailboxes SET {counter}={counter}+1 WHERE ROWID=(SELECT min(ROWID) FROM mailboxes)")
    looks = srv.get("/v1/health")["looks"]
    for n in range(10): noise(n); time.sleep(0.3)
    c.eq("Mail's own notes cost no look", srv.get("/v1/health")["looks"], looks)
    # But a change that hides between such writes is seen: before, after, in the same transaction,
    # and with the log written back or started over in between.
    rows_hidden = [r[0] for r in db.execute("SELECT ROWID FROM messages WHERE deleted=0 ORDER BY ROWID LIMIT 24")]; missed = []
    for n, row in enumerate(rows_hidden):
        if n % 4 == 1: noise(n)
        if n % 6 == 5: db.execute(f"PRAGMA wal_checkpoint({R.choice(['PASSIVE', 'RESTART', 'TRUNCATE'])})").fetchall()
        if n % 4 == 2: db.execute("BEGIN IMMEDIATE"); noise(n)
        db.execute("UPDATE messages SET flagged=1-flagged WHERE ROWID=?", (row,))
        if n % 4 == 2: noise(n + 1); db.execute("COMMIT")
        if n % 4 == 3: noise(n)
        if not (got := e.next(3)) or len(got[2]["changes"]) != 1: missed.append((n, got and len(got[2]["changes"])))
    c.eq("changes hidden between Mail's notes are all seen", missed, [])
    rows = [r[0] for r in db.execute("SELECT ROWID FROM messages WHERE deleted=0 ORDER BY ROWID DESC LIMIT 3")]
    db.execute("UPDATE messages SET read=(ROWID=?) WHERE ROWID IN (?,?)", (rows[0], rows[0], rows[1]))
    while e.next(2): pass
    db.execute("UPDATE messages SET read=1-read WHERE ROWID IN (?,?)", (rows[0], rows[1])); got = e.next()
    c.eq("one read and one unread at once: two changes", got and len(got[2]["changes"]), 2)
    box = db.execute("SELECT ROWID FROM mailboxes WHERE ROWID<>(SELECT mailbox FROM messages WHERE ROWID=?) LIMIT 1", (rows[2],)).fetchone()[0]
    for what, sql, args in (("flagged", "UPDATE messages SET flagged=1-flagged WHERE ROWID=?", (rows[2],)), ("size", "UPDATE messages SET size=size+1 WHERE ROWID=?", (rows[2],)),
                            ("date", "UPDATE messages SET date_received=date_received+1 WHERE ROWID=?", (rows[2],)), ("conversation", "UPDATE messages SET conversation_id=conversation_id+1 WHERE ROWID=?", (rows[2],)),
                            ("label", "INSERT INTO labels (message_id, mailbox_id) VALUES (?,?)", (rows[2], box)), ("folder", "UPDATE messages SET mailbox=? WHERE ROWID=?", (box, rows[2])), ("deleted", "UPDATE messages SET deleted=1 WHERE ROWID=?", (rows[2],))):
        db.execute(sql, args); got = e.next(4); c.ok(f"seen when it is the only change: {what}", got and len(got[2]["changes"]) >= 1, str(got))


def quiet():
    """A quiet connection says every 15 s that it is alive. And it ends when the server does."""
    e = Events(srv); e.next()
    e.next(16.5); c.ok("a sign of life every 15 s", e.comments >= 1, str(e.comments))
    c.ok("the server is still running", srv.alive()); srv.stop(); e.next(2); c.ok("the stream ends with the server", e.closed)


c = Checks(); srv = start(); took = []
try:
    end = time.time() + 20
    while time.time() < end and srv.get("/v1/health")["indexed"] < 293: time.sleep(0.1)
    time.sleep(2.5)  # the server takes the indexer's attachment counts at most every 2 s
    {"listeners": listeners, "client": client, "torn": torn, "hidden": hidden, "quiet": quiet}[a.part]()
finally:
    srv.stop(); shutil.rmtree(work, ignore_errors=True)
c.done(f"live {a.part}")
