#!/usr/bin/env python3
"""Prints two result files side by side, with the change in percent.

    python3 bench/compare.py OLD.json NEW.json           every server in both files
    python3 bench/compare.py OLD.json NEW.json --server applemaild-keep
    python3 bench/compare.py --latest                    the two newest files in results/

A negative change is faster. A change inside the spread of the runs (the p5 to p95 of
either file) is marked "noise": it is no proof of anything.
"""

import argparse
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


def load(path):
    data = json.loads(Path(path).read_text())
    data["file"] = Path(path).name
    return data


def state(result):
    if result is None:
        return "absent"
    if result["status"] == "ok" and "median_ms" in result:
        return None
    return result["status"]


def line(old, new):
    """(old text, new text, change text) for one scenario of one server."""
    bad_old, bad_new = state(old), state(new)
    old_text = bad_old or f"{old['median_ms']:.2f}"
    new_text = bad_new or f"{new['median_ms']:.2f}"
    if bad_old or bad_new:
        change = "" if bad_old == bad_new else f"was {old_text}, now {new_text}"
        return old_text, new_text, change
    a, b = old["median_ms"], new["median_ms"]
    change = f"{(b - a) / a * 100:+.0f}%" if a else "n/a"
    # The spreads overlap: the difference is within what one run varies by.
    if old["p5_ms"] <= b <= old["p95_ms"] or new["p5_ms"] <= a <= new["p95_ms"]:
        change += " (noise)"
    if old.get("items") != new.get("items"):
        change += f"  items {old.get('items')} -> {new.get('items')}"
    return old_text, new_text, change


def compare(old, new, only=None):
    out = [f"old: {old['file']}  ({old['started']}, {old['mailbox'].get('messages', '?')} messages)",
           f"new: {new['file']}  ({new['started']}, {new['mailbox'].get('messages', '?')} messages)"]
    if old["method"] != new["method"]:
        out.append("NOTE: the two runs did not use the same method; see \"method\" in the files.")
    servers = [k for k in new["servers"] if k in old["servers"] and (not only or k in only)]
    if not servers:
        out.append("No server is in both files. Servers: "
                   f"{', '.join(old['servers'])} | {', '.join(new['servers'])}")
    for key in servers:
        a, b = old["servers"][key].get("scenarios", {}), new["servers"][key].get("scenarios", {})
        names = list(b) + [n for n in a if n not in b]
        names.sort(key=lambda n: n != "cold_start")  # a stable sort: cold start first
        rows = [(name, *line(a.get(name), b.get(name))) for name in names]
        versions = (old["servers"][key].get("version"), new["servers"][key].get("version"))
        out += ["", f"{new['servers'][key]['name']} ({key})"
                + (f"  version {versions[0]} -> {versions[1]}" if versions[0] != versions[1] else "")]
        width = max(len(r[0]) for r in rows) if rows else 8
        out.append(f"  {'scenario':<{width}}  {'old ms':>12}  {'new ms':>12}  change")
        out += [f"  {name:<{width}}  {o:>12}  {n:>12}  {c}" for name, o, n, c in rows]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--latest", action="store_true")
    parser.add_argument("--server", action="append", help="only this server; may repeat")
    opts = parser.parse_args()
    files = opts.files
    if opts.latest:
        files = [str(p) for p in sorted(RESULTS.glob("*.json"))[-2:]]
    if len(files) != 2:
        parser.error("give two result files, or --latest with at least two files in results/")
    print(compare(load(files[0]), load(files[1]), opts.server))
    return 0


if __name__ == "__main__":
    sys.exit(main())
