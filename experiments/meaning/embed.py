#!/usr/bin/env python3
"""Search by meaning, measured with the multilingual-e5-small model that is on this Mac.
Works offline: nothing leaves the machine. Vectors of real mail are as private as the mail.

    embed.py mails TEST.db OUT.npz [--chunks 2] [--only invented]    a vector per piece of mail
    embed.py words OUT.npz [--dims 256]                              one vector per token: the model
                                                                     boiled down to a lookup table
"""
import os, sys, sqlite3, time, argparse
os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"
import numpy as np, torch
from transformers import AutoTokenizer, AutoModel
NAME = "intfloat/multilingual-e5-small"
tok = AutoTokenizer.from_pretrained(NAME)
dev = "mps" if torch.backends.mps.is_available() else "cpu"
model = AutoModel.from_pretrained(NAME, torch_dtype=torch.float16 if dev == "mps" else torch.float32).eval().to(dev)

def embed(texts, longest=256, batch=96):
    order = sorted(range(len(texts)), key=lambda i: -len(texts[i])); out = np.zeros((len(texts), 384), np.float32); t0 = time.time()
    with torch.no_grad():
        for b in range(0, len(order), batch):
            ids = order[b:b + batch]
            x = tok([texts[i] for i in ids], return_tensors="pt", padding=True, truncation=True, max_length=longest).to(dev)
            h = model(**x).last_hidden_state; m = x.attention_mask[..., None].to(h.dtype)
            v = torch.nn.functional.normalize(((h * m).sum(1) / m.sum(1)).float(), dim=1)
            out[ids] = v.cpu().numpy()
            if (b // batch) % 200 == 0: print(b, "of", len(texts), round(time.time() - t0), "s", flush=True)
    return out

def pieces(subject, sender, files, text, most, size=900):
    head = f"passage: {subject}. {sender}. {files}. ".replace("\n", " ")
    text = " ".join(text.split()); out = [head + text[:size]]
    for k in range(1, most):
        if len(text) > size * k: out.append(f"passage: {subject}. " + text[size * k:size * (k + 1)])
    return out

if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("what"); a.add_argument("paths", nargs="+"); a.add_argument("--chunks", type=int, default=2); a.add_argument("--only"); a.add_argument("--dims", type=int, default=256)
    a = a.parse_args()
    if a.what == "mails":
        ids, texts = [], []
        for id, s, p, f, t in sqlite3.connect(f"file:{a.paths[0]}?mode=ro", uri=True).execute("SELECT id, subject, people, files, text FROM docs"):
            if a.only and id.startswith("r"): continue
            for x in pieces(s, p.split("\n")[0], f, t, a.chunks): ids.append(id); texts.append(x)
        v = embed(texts); np.savez(a.paths[1], ids=np.array(ids), v=v.astype(np.float16)); print(len(ids), "pieces")
    else:
        n = len(tok); t0 = time.time(); out = np.zeros((n, 384), np.float32)
        with torch.no_grad():
            for b in range(0, n, 2048):
                ids = torch.arange(b, min(n, b + 2048)); x = torch.stack([torch.full_like(ids, tok.bos_token_id), ids, torch.full_like(ids, tok.eos_token_id)], 1).to(dev)
                out[b:b + len(ids)] = model(input_ids=x, attention_mask=torch.ones_like(x)).last_hidden_state.float().mean(1).cpu().numpy()
        out -= out.mean(0); c = out.T @ out / n; w, u = np.linalg.eigh(c); u = u[:, ::-1][:, :a.dims]
        v = out @ u; v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
        np.savez(a.paths[0], v=v.astype(np.float32)); print(n, "tokens,", round(time.time() - t0), "s")
