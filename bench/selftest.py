#!/usr/bin/env python3
"""Checks the harness itself against a stand-in server with invented mail. Needs no Mail.

    python3 bench/selftest.py
"""

import argparse
import socket
import sys
import time

import adapters
import harness

SERVER = str(adapters.BENCH / "selftest_server.py")
failures = []


def check(what, got, want):
    ok = got == want
    print(f"{'ok  ' if ok else 'FAIL'} {what}" + ("" if ok else f": got {got!r}, want {want!r}"))
    if not ok:
        failures.append(what)


class Fake(adapters.Mcp):
    key = "selftest"
    name = "stand-in"
    commands = [[sys.executable, SERVER, "mcp"]]

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "list_accounts", {}
        if scenario == "list":
            return "get_emails", {"limit": limit}
        if scenario == "get":
            return "get_email", {"message_id": ref["id"]}
        scope = "subject" if scenario == "search_subject" else "body"
        return "search", {"query": word, "scope": scope, "limit": limit}


class Slow(Fake):
    def call(self, scenario, word, limit, ref):
        return {"accounts": ("slow", {}), "list": ("broken", {})}.get(scenario) or (
            ("send_email", {}) if scenario == "search_subject" else ("search", {"nope": 1})
        )


def options(**changes):
    opts = argparse.Namespace(
        cutoff=0.5, probe_wait=1.0, settle=0.0, settle_max=1.0, warmup=1, runs=3, limit=50, all_limit=5000, once_timeout=5.0,
        scenarios=list(adapters.SCENARIOS), words=["meeting"], shape=False,
        show_errors=False, stderr=False, url=None, applemaild_cmd=None,
        applemaild_version=None,
    )
    vars(opts).update(changes)
    return opts


def main():
    print("MCP")
    out = harness.run_mcp(Fake(), options())["scenarios"]
    check("cold start is measured", out["cold_start"]["status"], "ok")
    check("three measured runs", len(out["list"]["runs_ms"]), 3)
    check("accounts", out["accounts"]["items"], 2)
    check("list returns the limit", out["list"]["items"], 50)
    check("get by id", (out["get"]["status"], out["get"]["body_chars"] > 0), ("ok", True))
    check("subject search at the limit", out["search_subject:meeting"]["items"], 30)
    check("body search at the limit", out["search_body:meeting"]["items"], 40)
    check("body search, every match", out["search_body:meeting"]["all"]["items"], 40)

    print("failures are reported, not timed")
    began = time.perf_counter()
    out = harness.run_mcp(Slow(), options(scenarios=["accounts", "list", "search_subject", "search_body"]))
    out = out["scenarios"]
    check("a hung server is stopped at once", time.perf_counter() - began < 3, True)
    check("a slow probe is skipped", out["accounts"]["status"], "skipped")
    check("an error inside a success", out["list"]["reason"], "payload says success is false")
    check("a write tool is refused", out["search_subject:meeting"]["reason"][:7], "refused")
    check("an unknown argument", out["search_body:meeting"]["reason"],
          "the tool search has no argument nope")

    print("HTTP")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    opts = options(url=f"http://127.0.0.1:{port}",
                   applemaild_cmd=f"{sys.executable} {SERVER} http {port}")
    servers = harness.run_applemaild(opts)
    for key in ("applemaild-new", "applemaild-keep"):
        out = servers[key]["scenarios"]
        check(f"{key}: cold start", out["cold_start"]["status"], "ok")
        check(f"{key}: list", out["list"]["items"], 50)
        check(f"{key}: get", out["get"]["status"], "ok")
        check(f"{key}: subject search", out["search_subject:meeting"]["items"], 30)
        check(f"{key}: total reported", out["search_body:meeting"]["all"]["total_reported"], 40)
    check("the kept connection is reused", servers["applemaild-keep"]["connections_reused"] > 20, True)

    data = {
        "label": "selftest", "started": "now", "words": [{"word": "meeting"}],
        "machine": harness.machine_facts(), "mailbox": {},
        "method": {"probe_cutoff_s": 0.5, "warmup": 1, "runs": 3, "limit": 50, "all_limit": 5000},
        "servers": servers,
    }
    check("the table renders", "| Scenario |" in harness.markdown(data), True)
    print("selftest failed" if failures else "selftest passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
