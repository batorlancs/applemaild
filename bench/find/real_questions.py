#!/usr/bin/env python3
"""Makes questions about real mail whose answer is known: picks messages at random and asks for
each with a few of its own words. The output holds words of real mail: scratch folder only.

    real_questions.py TEST.db OUT.jsonl [--each 80]
"""
import argparse, json, random, re, sqlite3, unicodedata
a = argparse.ArgumentParser(); a.add_argument("db"); a.add_argument("out"); a.add_argument("--each", type=int, default=80); a.add_argument("--seed", type=int, default=7)
a = a.parse_args(); R = random.Random(a.seed)
db = sqlite3.connect(a.db)
db.execute("CREATE VIRTUAL TABLE temp.v USING fts5vocab('main','fts','row')")
fold = lambda s: "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))
words = lambda s: re.findall(r"[^\W\d_]{4,20}", fold(s))
have = lambda w: (db.execute("SELECT doc FROM v WHERE term = ?", (w,)).fetchone() or (0,))[0]
n = db.execute("SELECT max(rowid) FROM docs").fetchone()[0]
near = "qwertzuiopasdfghjklyxcvbnm"
def slip(w):
    i = R.randrange(1, len(w) - 1); k = R.randrange(4)
    if k == 0: return w[:i] + w[i + 1] + w[i] + w[i + 2:]
    if k == 1: return w[:i] + w[i + 1:]
    if k == 2: return w[:i] + w[i] + w[i:]
    return w[:i] + near[(near.find(w[i]) + 1) % 26] + w[i + 1:]
def pick(text, lo, hi, k, least=4):
    pool = list({w for w in words(text) if len(w) >= least}); R.shuffle(pool); out = []
    for w in pool[:60]:
        if lo <= have(w) <= hi: out.append(w)
        if len(out) == k: return out
    return None
out = []; kinds = ["rare", "common", "subject", "typo", "part"]; got = dict.fromkeys(kinds, 0)
while min(got.values()) < a.each:
    kind = min(got, key=got.get)
    r = R.randrange(1, n + 1)
    row = db.execute("SELECT id, subject, people, text FROM docs WHERE rowid = ?", (r,)).fetchone()
    if not row or not row[0].startswith("r") or len(row[3]) < 200: continue
    i, subject, people, text = row
    if kind == "rare": q = pick(text, 3, 400, 3)
    elif kind == "common": q = pick(text, 400, 6000, 5)
    elif kind == "subject":
        w = pick(subject, 2, 3000, 2); p = words(people.split("\n")[0]); q = w + [p[0]] if w and p else None
    else:
        q = pick(text, 3, 400, 3, 7)
        if q:
            if kind == "typo": q[0] = slip(q[0])
            else: k = max(4, len(q[0]) * 2 // 3); s = R.randrange(1, len(q[0]) - k + 1); q[0] = q[0][s:s + k]
    if not q: continue
    # The same mail stored twice (two accounts, a resent notice) is as good an answer.
    same = [x[0] for x in db.execute("SELECT id FROM docs WHERE subject = ? AND length(text) = ? LIMIT 50", (subject, len(text)))] if len(subject) else [i]
    got[kind] += 1
    out.append({"id": f"{kind}{got[kind]}", "type": kind, "lang": "-", "q": " ".join(q), "relevant": sorted(set(same + [i])), "split": "dev" if got[kind] % 2 else "test"})
open(a.out, "w").write("".join(json.dumps(x) + "\n" for x in out))
print(len(out), "questions")
