#!/usr/bin/env python3
"""Tries weights for the ranked index on the `dev` questions. TEST.db as for run.py.
    tune.py TEST.db REAL_QUESTIONS.jsonl beside whole long part   (each a comma list)"""
import itertools, json, os, sys, contextlib, io
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
from concurrent.futures import ThreadPoolExecutor
from run import blood, mark
db, real = sys.argv[1:3]
load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8")]
dev = [q for q in load(here + "/queries.jsonl") if q["split"] == "dev"]
by = {r["id"]: r["q"] for r in load(here + "/rewritten.jsonl")}
sets = {"asked": dev, "rewritten": [dict(q, id="R" + q["id"], q=by[q["id"]]) for q in dev], "real": [q for q in load(real) if q["split"] == "dev"]}
every = [q for s in sets.values() for q in s]
def one(w):
    r = blood("fpt," + ",".join(w))(db, every)
    return w, [mark(s, r)["all"] for s in sets.values()]
grid = list(itertools.product(*[x.split(",") for x in sys.argv[3:]]))
with contextlib.redirect_stderr(io.StringIO()), ThreadPoolExecutor(2) as pool: out = list(pool.map(one, grid))
out.sort(key=lambda x: -sum(m["mrr"] + m["top10"] for m in x[1]))
print("beside whole long part | top10/mrr", *sets)
for w, m in out[:12] + out[-1:]: print(*w, "|", "  ".join(f"{x['top10'] * 100:.0f}/{x['mrr']:.3f}" for x in m))
