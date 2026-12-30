"""End-to-end test of staying in step: the invented Mail folder changes the way Mail changes
its store while the server runs, and the server must notice, by itself, within seconds.

Builds its own copy of the invented mail in a temporary folder, so it can change it freely.
"""
import argparse, json, os, shutil, sqlite3, subprocess, sys, tempfile, time
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, HttpError, all_pages

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild")
p.add_argument("--port", default="0")
a = p.parse_args()

here = os.path.dirname(os.path.abspath(__file__))
fixtures = os.path.join(here, "..", "fixtures")
work = tempfile.mkdtemp(prefix="applemaild-sync-")
root = os.path.join(work, "mail")
subprocess.run([sys.executable, os.path.join(fixtures, "build.py"), "--out", root], check=True, capture_output=True)
exp = lambda: json.load(open(os.path.join(root, "expected.json")))


def mutate(*args):
    r = subprocess.run([sys.executable, os.path.join(fixtures, "mutate.py"), "--root", root, *map(str, args)], check=True, capture_output=True, text=True)
    return json.loads(r.stdout.strip().splitlines()[-1])


c = Checks()
srv = Server(a.binary, a.port, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", os.path.join(work, "data")])
waits = []


def wait_changes(since, what, limit_s=6.0):
    """The changes after revision `since`, once there are some. Records how long it took."""
    t = time.time()
    while time.time() - t < limit_s:
        got = srv.get("/v1/changes", since=since)
        if got["changes"]:
            waits.append((what, time.time() - t))
            return got
        time.sleep(0.05)
    waits.append((what, limit_s))
    return {"revision": since, "changes": [], "reset": False}


def until(what, test, limit_s=15.0):
    t = time.time()
    while time.time() - t < limit_s:
        try:
            if test():
                waits.append((what, time.time() - t))
                return True
        except HttpError:
            pass
        time.sleep(0.1)
    return False


try:
    start = exp()
    cases = start["cases"]
    c.ok("the indexer the server started finishes by itself", until("first index", lambda: srv.get("/v1/health")["indexed"] >= 293))
    born = rev = srv.get("/v1/health")["revision"]
    before = srv.get("/v1/health")["messages"]

    # A new message arrives.
    did = mutate("add", "--subject", "Zebra arrival quuxword", "--body", "the plughword is in this body")
    ch = wait_changes(rev, "new message seen")
    new = srv.get(f"/v1/messages/{did['rowid']}")
    c.eq("add: one change, added", [(x["what"], x["id"]) for x in ch["changes"]], [("added", new["id"])])
    c.eq("add: it is the newest", srv.get("/v1/messages", limit=1)["messages"][0]["rowid"], did["rowid"])
    c.eq("add: one more message", srv.get("/v1/health")["messages"], before + 1)
    c.eq("add: text", new["text"].strip(), "the plughword is in this body")
    c.eq("add: found by subject at once", srv.get("/v1/search", q="quuxword", **{"in": "subject"})["total"], 1)
    c.ok("add: found by body once the indexer ran", until("new message searchable by body", lambda: srv.get("/v1/search", q="plughword", **{"in": "body"})["total"] == 1))
    c.ok("add: found by the ranked search soon after, even with a slip", until("new message in the ranked search", lambda: len(srv.get("/v1/search", q="plughwrod")["messages"]) >= 1))
    rev = ch["revision"]

    # Read and flag.
    unread = cases["unread"][0]
    key = srv.get(f"/v1/messages/{unread}")["id"]
    mutate("read", unread)
    ch = wait_changes(rev, "read flag seen")
    c.eq("read: one change, changed", [(x["what"], x["id"]) for x in ch["changes"]], [("changed", key)])
    c.eq("read: the message is read", srv.get(f"/v1/messages/{key}")["read"], True)
    rev = ch["revision"]
    mutate("flag", unread)
    ch = wait_changes(rev, "flag seen")
    c.eq("flag: the message is flagged", srv.get(f"/v1/messages/{key}")["flagged"], True)
    c.ok("flag: it is in the flagged list", unread in {m["rowid"] for m in all_pages(srv, "/v1/messages", "messages", flagged=1, limit=500)})
    rev = ch["revision"]

    # A move that gives the message a new row number: the id must stay.
    moved = next(m for m in start["messages"] if m["role"] == "inbox" and m["account"] == start["accounts"][1]["uuid"] and not m["deleted"] and m["message_id"] and m["rowid"] not in sum(start["duplicates"].values(), []))
    key = srv.get(f"/v1/messages/{moved['rowid']}")["id"]
    did = mutate("move", moved["rowid"], "Archive", "--renumber")
    ch = wait_changes(rev, "move seen")
    after = srv.get(f"/v1/messages/{key}")
    c.eq("move: the id still finds it", after["rowid"], did["new_rowid"])
    c.eq("move: it is in the archive", after["role"], "archive")
    c.eq("move: the old row number is gone", srv.status(f"/v1/messages/{moved['rowid']}"), 404)
    c.eq("move: one change, changed", [(x["what"], x["id"]) for x in ch["changes"]], [("changed", key)])
    rev = ch["revision"]

    # A partial file becomes whole.
    part = cases["partial-cut-not-on-disk"][0]
    was = srv.get(f"/v1/messages/{part}")
    c.eq("complete: partial before", was["body"], "partial")
    missing = [f for f in was["files"] if f["state"] == "not_downloaded"]
    c.eq("complete: a file that is not downloaded gives 409 on a test folder", srv.status(f"/v1/messages/{part}/files/{missing[0]['part']}"), 409)
    mutate("complete", part)
    c.ok("complete: whole after", until("partial file became whole", lambda: srv.get(f"/v1/messages/{part}")["body"] == "full", 5))
    now = srv.get(f"/v1/messages/{part}")
    c.eq("complete: its files are in the message now", {f["state"] for f in now["files"]}, {"in_message"})
    c.eq("complete: the file can be fetched", srv.status(f"/v1/messages/{part}/files/{missing[0]['part']}"), 200)

    # Mail downloads one attachment.
    other = cases["partial-cut-some-on-disk"][0]
    was = srv.get(f"/v1/messages/{other}")
    gone = [f for f in was["files"] if f["state"] == "not_downloaded"]
    if gone:
        mutate("fetch-attachment", other, "--part", gone[0]["part"])
        c.ok("fetch-attachment: the file is saved", until("downloaded attachment seen", lambda: [f for f in srv.get(f"/v1/messages/{other}")["files"] if f["part"] == gone[0]["part"]][0]["state"] == "saved", 5))
        c.eq("fetch-attachment: its bytes are served", srv.status(f"/v1/messages/{other}/files/{gone[0]['part']}"), 200)

    # A message goes away for good.
    rev = srv.get("/v1/health")["revision"]
    victim = cases["ordinary-plain"][0]
    key = srv.get(f"/v1/messages/{victim}")["id"]
    mutate("expunge", victim)
    ch = wait_changes(rev, "removal seen")
    c.eq("expunge: one change, removed", [(x["what"], x["id"]) for x in ch["changes"]], [("removed", key)])
    c.eq("expunge: 404 by id", srv.status(f"/v1/messages/{key}"), 404)
    rev = ch["revision"]

    # A reply joins a conversation.
    first = cases["thread-gmail"][0]
    conv = srv.get(f"/v1/messages/{first}/conversation")
    did = mutate("add", "--reply-to", first, "--body", "a reply")
    ch = wait_changes(rev, "reply seen")
    after = srv.get(f"/v1/messages/{did['rowid']}/conversation")
    c.eq("reply: the conversation has one more", after["count"], conv["count"] + 1)
    c.ok("reply: the first message is in it", first in {m["rowid"] for m in after["messages"]})

    # Everything that happened, asked for from the start.
    all_changes = srv.get("/v1/changes", since=born)
    c.eq("changes from before this run is a reset", srv.get("/v1/changes", since=1)["reset"], True)
    c.ok("changes from the first revision list every step", len(all_changes["changes"]) >= 6 and not all_changes["reset"])
    c.eq("changes from a revision that never was is a reset", srv.get("/v1/changes", since=born + 999999)["reset"], True)

    # What goes wrong is told, and is over when it is over.
    health = lambda: srv.get("/v1/health")
    told = lambda: [x["what"] for x in health().get("errors", [])]
    c.ok("health: all is well", until("the search index is up to date", lambda: health()["status"] == "ok" and told() == []))
    c.ok("health: when Mail's index was loaded", abs(time.time() - health().get("loaded", 0)) < 60)
    index = os.path.join(root, "V10", "MailData", "Envelope Index"); held = health()["messages"]
    os.rename(index, index + ".away")
    c.ok("health: Mail's index cannot be read", until("a lost index told", lambda: told()[:1] == ["mail_index"] and health()["status"] == "degraded"))
    c.eq("health: the last good mail is still served", health()["messages"], held)
    os.rename(index + ".away", index)
    c.ok("health: well again", until("the index is back", lambda: health()["status"] == "ok" and told() == []))
    store = sqlite3.connect(os.path.join(work, "data", "store.db"), timeout=10)
    store.execute("ALTER TABLE texts RENAME TO texts_away"); store.commit()
    c.ok("health: the search index cannot be built", until("a broken store told", lambda: told() == ["search_index"]))
    store.execute("ALTER TABLE texts_away RENAME TO texts"); store.commit(); store.close()
    c.ok("health: built again by itself", until("the search index is back", lambda: health()["status"] == "ok" and told() == []))

    # And after all that, the whole folder still matches the truth.
    truth = {m["rowid"]: m for m in exp()["messages"] if not m["deleted"]}
    listed = {m["rowid"]: m for m in all_pages(srv, "/v1/messages", "messages", limit=500)}
    c.eq("after every change: the same messages as the truth", sorted(listed), sorted(truth))
    c.eq("after every change: read flags as the truth", sorted(r for r, m in listed.items() if m["read"]), sorted(r for r, m in truth.items() if m["read"]))
    c.eq("after every change: subjects as the truth", sum(1 for r, m in listed.items() if m["subject"] != truth[r]["subject"]), 0)
    for what, s in waits:
        print(f"  {what:36s} {s * 1000:7.0f} ms")
    c.ok("every change was seen within 3 s", all(s < 3.0 for what, s in waits if what.endswith("seen")), str([w for w in waits if w[1] >= 3.0]))
    c.ok("the server is still running", srv.alive())
finally:
    srv.stop()
    shutil.rmtree(work, ignore_errors=True)
c.done("sync")
