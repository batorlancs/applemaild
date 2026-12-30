#!/usr/bin/env python3
"""Watches the running server while real test mails arrive, and checks each one by itself.

    python3 tests/watch.py [--minutes 15]

Looks only at messages with `applemaild-test <name>` in the subject. Of any other mail it says
nothing but how many arrived. For each test mail: how long until it was listed, until its text
was there and until the search found it; whether each attachment can be fetched, with its size
and SHA-256; and then every change (read, flagged, moved, deleted).
"""
import argparse, hashlib, http.client, json, os, re, time
p = argparse.ArgumentParser(); p.add_argument("--port", type=int, default=8025); p.add_argument("--minutes", type=float, default=15)
p.add_argument("--data", default=os.path.expanduser("~/Library/Application Support/applemaild")); a = p.parse_args()
AUTH = {"Authorization": "Bearer " + open(os.path.join(a.data, "token")).read().strip()}


def ask(path):
    c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=30); c.request("GET", path, headers=AUTH); r = c.getresponse(); return r.status, r.read()


def message(key):
    status, body = ask(f"/v1/messages/{key}"); return json.loads(body) if status == 200 else None


begin = time.time(); say = lambda name, text: print(f"{time.strftime('%H:%M:%S')}.{int(time.time() * 10) % 10}  {name:14s} {text}", flush=True)
kinds = {x["id"]: f"{x['kind']} {x['name']}" for x in json.loads(ask("/v1/accounts")[1])["accounts"]}
mine, others, todo = {}, 0, {}


def look(key, first):
    global others
    m = message(key)
    if not m: return
    name = re.search(r"applemaild-test[ -]+([\w-]{1,14})", m["subject"] or "", re.I)
    if not name:
        others += first; return
    name = name[1]; now = (m["read"], m["flagged"], m["role"], m["body"])
    if key not in mine:
        mine[key] = {"name": name, "last": now, "seen": time.time()}
        say(name, f"row {m['rowid']}, listed {time.time() - m['sent']:.0f} s after it was sent ({kinds.get(m['account'], '?')}, {m['role']}), text: {m['body']}")
        todo[key] = {"text": m["body"] == "missing", "search": True, "files": None}
        if m["body"] != "missing": say(name, f"text: {len(m['text'])} characters, {len(m['files'])} files")
        return
    old = mine[key]["last"]; mine[key]["last"] = now
    for what, was, is_ in zip(("read", "flagged", "folder", "text"), old, now):
        if was != is_: say(name, f"{what}: {was} -> {is_}")


def work():
    """The checks that take a while: the search, then the files Mail may have to download."""
    for key, t in list(todo.items()):
        name, m = mine[key]["name"], message(key)
        if not m: del todo[key]; continue
        if t["search"]:
            hits = json.loads(ask(f"/v1/search?q=applemaild-test+{name}&limit=50")[1])["messages"]
            if key in {x["id"] for x in hits}: t["search"] = False; say(name, f"found by the search {time.time() - mine[key]['seen']:.1f} s after it was listed")
        if m["body"] == "missing": continue
        if t["files"] is None: t["files"] = [f["part"] for f in m["files"]]
        for part in list(t["files"]):
            f = next((f for f in m["files"] if f["part"] == part), None)
            status, body = ask(f"/v1/messages/{key}/files/{part}") if f else (404, b"")
            if status == 202: continue  # Mail is downloading it
            t["files"].remove(part)
            say(name, f"file {part}: {len(body)} bytes, sha256 {hashlib.sha256(body).hexdigest()[:16]}" if status == 200 else f"file {part}: FAILED with {status}")
        if not t["search"] and not t["files"]: del todo[key]; say(name, "all checks done")


print("watching for mails with `applemaild-test <name>` in the subject; ctrl+c ends it", flush=True)
rev = None
try:
    while time.time() - begin < a.minutes * 60:
        try:
            c = http.client.HTTPConnection("127.0.0.1", a.port, timeout=1.0); c.request("GET", "/v1/events" + (f"?since={rev}" if rev else ""), headers=AUTH)
            r = c.getresponse(); s = r.fp; buf = b""
            while time.time() - begin < a.minutes * 60:
                try: got = r.read1(65536)
                except TimeoutError: work(); break  # a read that timed out cannot go on: connect again from `rev`
                if not got: break
                buf += got
                while b"\n\n" in buf:
                    block, buf = buf.split(b"\n\n", 1); data = [l[5:] for l in block.split(b"\n") if l.startswith(b"data:")]
                    if not data: continue
                    d = json.loads(b"".join(data))
                    if d["reset"] and rev: say("server", "started again; changes in between are not shown")
                    rev = d["revision"]
                    for ch in d["changes"]:
                        if ch["what"] != "removed": look(ch["id"], ch["what"] == "added")
                        elif ch["id"] in mine: say(mine.pop(ch["id"])["name"], "deleted"); todo.pop(ch["id"], None)
                work()
            c.close()
        except (OSError, http.client.HTTPException): time.sleep(1)
except KeyboardInterrupt: pass
print(f"{len(mine)} test mails there, {others} other mails arrived, {len(todo)} with checks still open")
