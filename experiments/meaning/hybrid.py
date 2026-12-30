#!/usr/bin/env python3
"""Marks the full language model among real mail, and together with the ranked index.
    hybrid.py TEST.db FOLDER [--split dev|test] [--out r.json]
FOLDER holds real_vec.npz, inv_vec.npz and q_vec.npz (query vectors), from embed.py."""
import argparse, json, os, sys, time
import numpy as np
here = os.path.dirname(os.path.abspath(__file__)); find = os.path.join(here, "../../bench/find"); sys.path.insert(0, find)
from run import blood, fts, mark
a = argparse.ArgumentParser(); a.add_argument("db"); a.add_argument("dir"); a.add_argument("--split", default="dev"); a.add_argument("--out"); a = a.parse_args()
load = lambda p: [json.loads(l) for l in open(p, encoding="utf-8")]
qs = [q for q in load(find + "/queries.jsonl") if q["split"] == a.split]; by = {r["id"]: r["q"] for r in load(find + "/rewritten.jsonl")}
parts = [np.load(f"{a.dir}/{n}.npz") for n in ("real_vec", "inv_vec")]
ids = np.concatenate([p["ids"] for p in parts]); D = np.concatenate([p["v"].astype(np.float32) for p in parts])
z = np.load(f"{a.dir}/q_vec.npz"); Q = dict(zip(z["ids"], z["v"]))
model = {}
for q in qs:
    t = time.perf_counter(); s = D @ Q[q["id"]]; o = np.argpartition(-s, 400)[:400]; o = o[np.argsort(-s[o])]
    model[q["id"]] = (list(dict.fromkeys(ids[o].tolist()))[:100], (time.perf_counter() - t) * 1000)
words = blood("fpt")(a.db, qs); smart = blood("fpt")(a.db, [dict(q, q=by[q["id"]]) for q in qs])
def fuse(*lists, k=10, w=None):
    out = {}
    for q in qs:
        s = {}
        for n, l in enumerate(lists):
            for r, id in enumerate(l[q["id"]][0]): s[id] = s.get(id, 0) + (w[n] if w else 1) / (k + r)
        out[q["id"]] = (sorted(s, key=lambda i: -s[i])[:50], sum(l[q["id"]][1] for l in lists))
    return out
runs = {"blood": words, "model": model, "blood+model": fuse(words, model), "agent+blood": smart, "agent+blood+model": fuse(smart, model)}
res = {n: mark(qs, r) for n, r in runs.items()}; types = list(res["blood"]["types"])
print(f"{'top 10, %':20s}" + "".join(f"{t[:8]:>9s}" for t in types) + "      all    top1     mrr")
for n, r in res.items(): print(f"{n:20s}" + "".join(f"{r['types'][t]['top10'] * 100:9.0f}" for t in types) + f"{r['all']['top10'] * 100:9.0f}{r['all']['top1'] * 100:8.0f}{r['all']['mrr']:8.2f}")
if a.out: json.dump(res, open(a.out, "w"), indent=1)
