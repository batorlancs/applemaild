#!/usr/bin/env python3
"""Search by meaning with the lookup table alone (`embed.py words`): a text is the weighted mean
of its tokens' vectors. No model runs. Marks it with bench/find/run.py's rules.

    static.py TEST.db WORDS.npz QUESTIONS.jsonl OUT.npz [--split dev]
"""
import argparse, collections, json, os, sqlite3, sys, time
import numpy as np
os.environ["HF_HUB_OFFLINE"] = "1"; os.environ["TOKENIZERS_PARALLELISM"] = "true"
from transformers import AutoTokenizer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../bench/find"))
from run import mark
a = argparse.ArgumentParser(); a.add_argument("db"); a.add_argument("words"); a.add_argument("questions"); a.add_argument("out"); a.add_argument("--split"); a = a.parse_args()
tok = AutoTokenizer.from_pretrained("intfloat/multilingual-e5-small"); V = np.load(a.words)["v"]
ids, texts = [], []
for id, s, p, f, t in sqlite3.connect(f"file:{a.db}?mode=ro", uri=True).execute("SELECT id, subject, people, files, substr(text, 1, 1800) FROM docs"):
    t = " ".join(t.split())
    ids.append(id); texts.append(f"{s}. {s}. {f}. {t[:900]}")
    if len(t) > 900: ids.append(id); texts.append(f"{s}. {t[900:]}")
t0 = time.time(); enc = []
for b in range(0, len(texts), 4096): enc += tok(texts[b:b + 4096], add_special_tokens=False, truncation=True, max_length=300)["input_ids"]
df = np.zeros(len(V)); 
for e in enc: df[list(set(e))] += 1
idf = np.log(1 + len(enc) / (1 + df)); idf[:4] = 0
def vec(e):
    c = collections.Counter(e); k = list(c)
    if not k: return np.zeros(V.shape[1], np.float32)
    x = (V[k] * (idf[k] * (1 + np.log(list(c.values()))))[:, None]).sum(0); return x / (np.linalg.norm(x) + 1e-9)
D = np.stack([vec(e) for e in enc]).astype(np.float32); mean = D.mean(0); D -= mean; D /= np.linalg.norm(D, axis=1, keepdims=True) + 1e-9
print(len(ids), "pieces", round(time.time() - t0), "s")
qs = [q for q in map(json.loads, open(a.questions)) if not a.split or q["split"] == a.split]
ans = {}
for q in qs:
    x = vec(tok(q["q"], add_special_tokens=False)["input_ids"]) - mean; s = D @ (x / np.linalg.norm(x)); o = np.argsort(-s)[:200]
    ans[q["id"]] = (list(dict.fromkeys(ids[i] for i in o))[:50], 0)
r = mark(qs, ans); print({t: round(v["top10"] * 100) for t, v in r["types"].items()}, "all", round(r["all"]["top10"] * 100))
np.savez(a.out, ids=np.array(ids), v=D.astype(np.float16), idf=idf, mean=mean)
