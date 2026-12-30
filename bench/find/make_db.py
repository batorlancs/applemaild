#!/usr/bin/env python3
"""Makes the test database `run.py` searches: the invented mails of corpus.jsonl, and with
--store the messages of a real applemaild store around them, as the haystack.

    make_db.py OUT.db                                    the invented mails alone
    make_db.py OUT.db --store DIR/store.db [--index P]   among real mail

With --store the file holds the text of real mail: keep it in a scratch folder and delete it.
"""
import argparse, datetime, json, os, sqlite3
here = os.path.dirname(os.path.abspath(__file__))
a = argparse.ArgumentParser()
a.add_argument("out"); a.add_argument("--store")
a.add_argument("--index", default=os.path.expanduser("~/Library/Mail/V10/MailData/Envelope Index"))
a = a.parse_args()
for end in ("", "-wal", "-shm"):
    if os.path.exists(a.out + end): os.remove(a.out + end)
db = sqlite3.connect(a.out, isolation_level=None)
db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; CREATE TABLE docs (id TEXT, day INTEGER, subject TEXT, people TEXT, files TEXT, text TEXT);"); db.execute("BEGIN")
rows = []
if a.store:
    ix = sqlite3.connect(f"file:{a.index}?mode=ro", uri=True)
    ix.text_factory = lambda b: b.decode("utf-8", "replace")
    addr = {r: ((c or "") + " " + (m or "")).strip() for r, m, c in ix.execute("SELECT ROWID, address, comment FROM addresses")}
    subj = dict(ix.execute("SELECT ROWID, subject FROM subjects"))
    to = {}
    for m, x in ix.execute("SELECT message, address FROM recipients"): to.setdefault(m, []).append(addr.get(x, ""))
    meta = {r: (d or 0, (p or "") + (subj.get(s) or ""), "\n".join([addr.get(f, "")] + to.get(r, []))) for r, d, p, s, f in ix.execute("SELECT ROWID, date_received, subject_prefix, subject, sender FROM messages WHERE deleted = 0")}
    st = sqlite3.connect(f"file:{a.store}?mode=ro", uri=True)
    st.text_factory = lambda b: b.decode("utf-8", "replace")
    n = 0
    for r, text, names in st.execute("SELECT rowid, text, names FROM texts"):
        if r in meta:
            d, s, p = meta[r]
            db.execute("INSERT INTO docs VALUES (?,?,?,?,?,?)", (f"r{r}", d // 86400, s, p, names, text)); n += 1
    print(n, "real messages")
path = os.path.join(here, "corpus.jsonl")
if os.path.exists(path):
    n = 0
    for line in open(path, encoding="utf-8"):
        if not line.strip(): continue
        m = json.loads(line)
        day = int(datetime.datetime.fromisoformat(m["date"].replace("Z", "+00:00")).timestamp()) // 86400
        people = "\n".join([f"{m['from_name']} {m['from_address']}"] + m["to"])
        db.execute("INSERT INTO docs VALUES (?,?,?,?,?,?)", (m["id"], day, m["subject"], people, "\n".join(m["files"]), m["body"])); n += 1
    print(n, "invented messages")
db.execute("COMMIT"); db.executescript("CREATE VIRTUAL TABLE fts USING fts5(subject, people, body, files, content='', tokenize='unicode61'); INSERT INTO fts(rowid, subject, people, body, files) SELECT rowid, subject, people, text, files FROM docs;")
db.close()
