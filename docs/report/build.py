"""Fills the figures of docs/report/index.html from a benchmark result file.

    python3 docs/report/build.py bench/results/<file>.json [--unit-tests N]

Everything the page shows is in its DATA block; this script rewrites that block and nothing
else. Figures that the harness does not measure (indexing, tests, published numbers of other
servers) are the constants below: change them here when they are measured again.
"""
import json, os, statistics, sys

here = os.path.dirname(os.path.abspath(__file__))
result = json.load(open(sys.argv[1]))
unit_tests = sys.argv[sys.argv.index("--unit-tests") + 1] if "--unit-tests" in sys.argv else "157"

# Measured outside the harness; see docs/findings.md and docs/testing.md.
INDEX_SECONDS = 14
CHANGE_SEEN_S = 0.3
E2E_CHECKS = "7,869"
SYNC_CHECKS = "33"
REAL_CHECKS = "47"
# From imdinu.github.io/apple-mail-mcp/benchmarks: 73,500 messages, M4 Max, median ms, the
# range over the servers measured there.
PUBLISHED = {"accounts": [1, 1], "list": [1, 5], "get": [1, 3], "search_subject": [3, 12], "search_body": [28, 28]}

servers = result["servers"]
ours = servers["applemaild-keep"]["scenarios"]
other = servers.get("patrickfreyer", {}).get("scenarios", {})
floor = servers.get("sqlite-floor", {}).get("scenarios", {})
words = [w["word"] for w in result["words"]]


def med(s):
    return s["median_ms"] if s and s.get("status") == "ok" else None


def spread(s):
    return f"p5 {s['p5_ms']:.2f}, p95 {s['p95_ms']:.2f}"


def several(table, prefix):
    got = [med(table.get(f"{prefix}:{w}")) for w in words]
    return [g for g in got if g is not None]


def other_of(key):
    """(ms, one call only, label, note, table text) for the other server's scenario."""
    s = other.get(key)
    if not s:
        return {}
    if s.get("status") == "ok":
        return {"other": s["median_ms"], "other_text": f"{s['median_ms']:.0f}"}
    if s.get("probe_ms"):
        sec = s["probe_ms"] / 1000
        return {"other": s["probe_ms"], "other_once": True, "other_label": f"{sec:.0f} s", "other_note": f"One call took {sec:.1f} s, so it was not repeated.", "other_text": f"{s['probe_ms']:.0f} (one call)"}
    return {"other": 60000, "other_once": True, "other_label": "no answer in 60 s", "other_note": "The first call had not answered after 60 s and was stopped.", "other_text": "no answer in 60 s"}


def floor_of(keys):
    got = [med(floor.get(k)) for k in keys]
    got = [round(g, 2) for g in got if g is not None]
    return [min(got), max(got)] if got else None


rows = []
for key, name in (("accounts", "List accounts"), ("list", "50 newest messages"), ("get", "One message with its text")):
    row = {"name": name, "ours": round(ours[key]["median_ms"], 3), "ours_range": spread(ours[key]), "published": PUBLISHED[key], "floor": floor_of([key])}
    row.update(other_of(key))
    rows.append(row)

for prefix, name in (("search_subject", "Search in subjects"), ("search_body", "Search in message text")):
    mine = several(ours, prefix)
    row = {"name": name, "sub": "median of " + ", ".join(words), "ours": round(statistics.median(mine), 3), "ours_range": f"{min(mine):.2f} to {max(mine):.2f} over the words",
           "ours_text": f"{statistics.median(mine):.2f}", "published": PUBLISHED[prefix], "floor": floor_of([f"{prefix}:{w}" for w in words])}
    theirs = [(w, other.get(f"{prefix}:{w}")) for w in words]
    done = [(w, s) for w, s in theirs if s and s.get("status") == "ok"]
    if done:
        w, s = done[0]
        skipped = len(theirs) - len(done)
        row.update({"other": s["median_ms"], "other_text": f"{s['median_ms']:.0f} ({len(done)} of {len(theirs)} words)",
                    "other_note": f"{s['median_ms'] / 1000:.1f} s median for “{w}”." + (f" The other {skipped} words took too long to repeat or did not answer in 60 s." if skipped else "")})
    else:
        probes = [s["probe_ms"] for w, s in theirs if s and s.get("probe_ms")]
        if probes:
            row.update({"other": min(probes), "other_once": True, "other_label": f"{min(probes) / 1000:.0f} s", "other_text": f"{min(probes):.0f} (one call)", "other_note": f"Best single call {min(probes) / 1000:.1f} s; none was fast enough to repeat."})
        elif theirs[0][1]:
            row.update(other_of(f"{prefix}:{words[0]}"))
    if prefix == "search_body":
        row["published_note"] = "imdinu only, with its own full-text index (73,500 messages, M4 Max). The others have no body search or time out."
    rows.append(row)

row = {"name": "Cold start", "sub": "process start to first answer", "ours": round(ours["cold_start"]["median_ms"], 2), "ours_range": spread(ours["cold_start"]), "ours_note": "It loads the whole index before it answers."}
row.update(other_of("cold_start"))
rows.append(row)

body = several(ours, "search_body")
subject = several(ours, "search_subject")
m = result["machine"]
data = {
    "tiles": [
        {"value": f"{ours['list']['median_ms']:.2f}", "unit": "ms", "label": "50 newest messages"},
        {"value": f"{ours['get']['median_ms']:.2f}", "unit": "ms", "label": "one message with its text"},
        {"value": f"{statistics.median(subject):.2f}", "unit": "ms", "label": "search in subjects"},
        {"value": f"{statistics.median(body):.2f}", "unit": "ms", "label": "search in all message text"},
        {"value": str(INDEX_SECONDS), "unit": "s", "label": f"to read and index all {result['mailbox']['messages']:,} messages"},
        {"value": str(CHANGE_SEEN_S), "unit": "s", "label": "until a change in Mail is in the API"},
    ],
    "rows": rows,
    "tests": [
        ["Unit tests", "invented strings and random bytes", f"{unit_tests} pass", "Each function does what it says. The mail and HTML parsers never crash on damaged input."],
        ["Read-only guard", "the source code", "passes", "Nothing can send, move, delete or mark. Only one file may talk to Mail.app, and only to check for mail, save attachments or start it."],
        ["End to end", "an invented Mail folder with 72 kinds of hard message", f"{E2E_CHECKS} checks pass", "Every field of every message, every attachment byte for byte, lists, filters, paging, conversations, search, the MCP tools, and 61 hostile requests that must not crash it."],
        ["Staying in step", "the invented folder changing under the running server", f"{SYNC_CHECKS} checks pass", "New mail, read and flag changes, moves, a partial file becoming whole and removals all reach the API by themselves."],
        ["Real mailbox", f"{result['mailbox']['messages']:,} real messages, read-only", f"{REAL_CHECKS} checks pass", "Counts equal Mail's own index, search equals a plain scan, every file on disk can be fetched with the listed size. Prints counts only."],
    ],
    "tests_chip": f"{unit_tests} unit tests and {E2E_CHECKS} end-to-end checks pass",
    "text": {"body-range": f"{min(body):.1f} to {max(body):.1f} ms", "brief-size": "190", "full-size": "485"},
    "footer": f"Benchmark run {result['started']} on {m['cpu']}, {m['cores']} cores, {m['memory_gb']} GB, macOS {m['macos']}. Blood 0.0.26. Figures are medians; hover a mark for its spread.",
}

page = os.path.join(here, "index.html")
html = open(page).read()
a, b = html.index("/*DATA*/") + len("/*DATA*/"), html.index("/*END*/")
open(page, "w").write(html[:a] + json.dumps(data, ensure_ascii=False, indent=1) + html[b:])
print(f"report: {len(rows)} rows from {os.path.basename(sys.argv[1])}")
