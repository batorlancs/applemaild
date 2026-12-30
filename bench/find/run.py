#!/usr/bin/env python3
"""Asks every search engine the same questions and marks who finds the right mail.

    run.py TEST.db QUESTIONS.jsonl [--split dev|test] [--engines a,b] [--out result.json]

Prints counts, shares and times only. An engine is `name(questions) -> {id: ([message ids], ms)}`,
best answer first, at most 50.
"""
import argparse, collections, json, multiprocessing as mp, os, re, sqlite3, statistics, subprocess, sys, time, unicodedata
here = os.path.dirname(os.path.abspath(__file__)); root = os.path.dirname(os.path.dirname(here))
MOST = 50
fold = lambda s: "".join(c for c in unicodedata.normalize("NFKD", s.lower().replace("ß", "s")) if not unicodedata.combining(c))
words = lambda q: re.findall(r"\w+", q)

def _scan(job):
    """One share of the messages, read and searched as plain text for every question."""
    path, lo, hi, qs, how = job
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    hits, took = collections.defaultdict(list), collections.Counter()
    rows = [(r, day, id, (subject + "\n" + people + "\n" + files + "\n" + text)) for r, id, day, subject, people, files, text in db.execute("SELECT rowid, id, day, subject, people, files, text FROM docs WHERE rowid >= ? AND rowid < ?", (lo, hi))]
    rows = [(d, r, id, t.lower() if how == "phrase" else fold(t)) for r, d, id, t in rows]
    for q in qs:
        # `a b | c d` asks in two ways: a message fits when it fits one of them.
        asks = [[w.strip().lower()] if how == "phrase" else words(fold(w)) for w in q["q"].split("|")]
        t0 = time.perf_counter()
        for d, r, id, t in rows:
            if any(all(n in t for n in ns) for ns in asks): hits[q["id"]].append((d, r, id))
        took[q["id"]] = (time.perf_counter() - t0) * 1000
    return dict(hits), dict(took)

def scan(how):
    def run(path, qs):
        n = sqlite3.connect(f"file:{path}?mode=ro", uri=True).execute("SELECT max(rowid) FROM docs").fetchone()[0]
        step = n // 24 + 1
        with mp.get_context("spawn").Pool(6) as pool:
            parts = pool.map(_scan, [(path, lo, lo + step, qs, how) for lo in range(1, n + 1, step)], chunksize=1)
        out = {}
        for q in qs:
            all_ = sorted((h for hits, _ in parts for h in hits.get(q["id"], [])), reverse=True)
            out[q["id"]] = ([h[2] for h in all_[:MOST]], sum(t[q["id"]] for _, t in parts))
        return out
    return run

def fts(join, order, columns="{subject people body files}"):
    def run(path, qs):
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True); out = {}
        for q in qs:
            t0 = time.perf_counter()
            ask = columns + " : (" + " OR ".join("(" + join.join(f'"{w}"' for w in words(way)) + ")" for way in q["q"].split("|")) + ")"
            by = "bm25(fts, 3.0, 2.5, 1.0, 2.5)" if order == "best" else "d.day DESC, d.rowid DESC"
            got = [r[0] for r in db.execute(f"SELECT d.id FROM fts JOIN docs d ON d.rowid = fts.rowid WHERE fts MATCH ? ORDER BY {by} LIMIT {MOST}", (ask,))]
            out[q["id"]] = (got, (time.perf_counter() - t0) * 1000)
        return out
    return run

def blood(ways):
    def run(path, qs):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as f:
            f.write("".join(json.dumps({"id": q["id"], "q": q["q"]}) + "\n" for q in qs)); f.flush()
            p = subprocess.run([os.path.join(root, "out/applemaild"), "try-find", path, f.name, ways, str(MOST)], capture_output=True, text=True)
        if p.returncode: raise SystemExit(p.stderr)
        print("   ", p.stderr.strip().replace("\n", "\n    "), file=sys.stderr)
        return {r["id"]: (r["found"], r["us"] / 1000) for r in map(json.loads, p.stdout.splitlines())}
    return run

ENGINES = {
    "apple-mail-mcp": (scan("phrase"), "the words as one phrase in the text, newest first: the rule of mcp-apple-mail 3.3.0, with subject, sender and body all searched"),
    "plain-scan": (scan("words"), "every word somewhere in the text, newest first"),
    "sqlite-now": (fts(" AND ", "newest", "{subject people body}"), "applemaild before: every word, newest first"),
    "sqlite-best-all": (fts(" AND ", "best"), "every word, best match first"),
    "sqlite-best-any": (fts(" OR ", "best"), "any of the words, best match first"),
    "blood-words": (blood("-"), "applemaild's own ranked index, whole words"),
    "blood-forms": (blood("f"), "... and other forms of a word"),
    "blood": (blood("fpt"), "... and parts of words and typing mistakes"),
}

def mark(qs, answers):
    def score(sel):
        first = [next((k for k, id in enumerate(answers[q["id"]][0]) if id in q["relevant"]), None) for q in sel]
        n = len(sel) or 1
        return {"n": len(sel), "top1": sum(f == 0 for f in first) / n, "top10": sum(f is not None and f < 10 for f in first) / n, "mrr": sum(1 / (f + 1) for f in first if f is not None and f < 10) / n}
    ms = sorted(answers[q["id"]][1] for q in qs)
    types = list(dict.fromkeys(q["type"] for q in qs))
    return {"all": score(qs), "ms": statistics.median(ms), "ms90": ms[len(ms) * 9 // 10], "types": {t: score([q for q in qs if q["type"] == t]) for t in types}}

if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("db"); a.add_argument("questions"); a.add_argument("--split"); a.add_argument("--engines"); a.add_argument("--out"); a.add_argument("--misses"); a.add_argument("--rewritten", help="a file of {id, q} to ask instead: what an agent makes of the questions")
    a = a.parse_args()
    qs = [q for q in map(json.loads, open(a.questions, encoding="utf-8")) if not a.split or q["split"] == a.split]
    if a.rewritten:
        by = {r["id"]: r["q"] for r in map(json.loads, open(a.rewritten, encoding="utf-8"))}
        qs = [dict(q, q=by.get(q["id"], q["q"])) for q in qs]
    names = a.engines.split("+" if "+" in a.engines else ",") if a.engines else list(ENGINES)
    for name in names:
        if name.startswith("blood:"): ENGINES[name] = (blood(name[6:]), "the ranked index with other weights")
    result = {}
    for name in names:
        answers = ENGINES[name][0](a.db, qs); result[name] = dict(mark(qs, answers), what=ENGINES[name][1])
        if a.misses == name:
            for q in qs:
                f = next((k for k, id in enumerate(answers[q["id"]][0]) if id in q["relevant"]), None)
                if f is None or f >= 10: print(q["id"], q["type"], "rank", f)
    types = list(result[names[0]]["types"])
    print(f"{'found in the first 10, %':18s}" + "".join(f"{t[:8]:>9s}" for t in types) + "      all    top1     mrr    ms  slowest10%")
    for name, r in result.items():
        print(f"{name:24s}" + "".join(f"{r['types'][t]['top10'] * 100:9.0f}" for t in types) + f"{r['all']['top10'] * 100:9.0f}{r['all']['top1'] * 100:8.0f}{r['all']['mrr']:8.2f}{r['ms']:7.2f}{r['ms90']:8.2f}")
    if a.out: json.dump(result, open(a.out, "w"), indent=1)
