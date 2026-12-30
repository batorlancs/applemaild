"""Experiment: SQLite FTS5 with the trigram tokenizer, for finding parts of words.

    python3 experiments/search-engines/trigram.py <store.db> <scratch folder> [word ...]

Reads the texts of an applemaild store, builds a trigram index of them in the scratch folder
and times searches for parts of words against a plain scan. Prints sizes, counts and timings
only. The scratch folder holds mail text: keep it out of the repository and delete it after.
"""
import json, os, sqlite3, statistics, sys, time, unicodedata


def fold(s):
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if not ("\u0300" <= c <= "\u036f")).lower()


store, scratch, words = sys.argv[1], sys.argv[2], sys.argv[3:]
os.makedirs(scratch, exist_ok=True)
path = os.path.join(scratch, "trigram.db")
if os.path.exists(path):
    os.remove(path)
src = sqlite3.connect(f"file:{store}?mode=ro", uri=True)
db = sqlite3.connect(path)
db.execute("PRAGMA journal_mode = OFF")
db.execute("PRAGMA synchronous = OFF")
db.execute("CREATE VIRTUAL TABLE tri USING fts5(body, content='', tokenize='trigram')")
t = time.time()
n = size = 0
for rowid, text in src.execute("SELECT rowid, text FROM texts"):
    folded = fold(text)
    db.execute("INSERT INTO tri (rowid, body) VALUES (?, ?)", (rowid, folded))
    n += 1
    size += len(folded.encode())
db.commit()
built = time.time() - t
out = {"messages": n, "text_bytes": size, "build_s": round(built, 1), "index_bytes": os.path.getsize(path), "searches": []}
texts = [(r, fold(x)) for r, x in src.execute("SELECT rowid, text FROM texts")]
for i, w in enumerate(words, 1):
    w = fold(w)
    took = []
    for _ in range(5):
        a = time.perf_counter_ns()
        got = {r for (r,) in db.execute("SELECT rowid FROM tri WHERE tri MATCH ?", ('"' + w.replace('"', '') + '"',))}
        took.append(time.perf_counter_ns() - a)
    a = time.perf_counter_ns()
    want = {r for r, x in texts if w in x}
    scan = time.perf_counter_ns() - a
    out["searches"].append({"search": i, "letters": len(w), "trigram": len(got), "trigram_us": statistics.median(took) // 1000, "scan": len(want), "scan_us": scan // 1000, "same": got == want})
print(json.dumps(out, indent=1))
