#!/usr/bin/env python3
"""Times real calls against Apple Mail servers on this Mac. Standard library only.

    python3 bench/harness.py                         every installed server
    python3 bench/harness.py --servers rusty,imdinu  some of them
    python3 bench/harness.py --url http://127.0.0.1:8765 --label after-cache
    python3 bench/harness.py --pick-words            how often candidate words occur
    python3 bench/harness.py --list                  what is installed

Method: one probe call first, and the scenario is skipped when the probe takes over 10
seconds; then 5 warm-up calls and 10 measured ones; the median, p5 and p95 are reported in
milliseconds. Every answer is checked to be a real result, and the number of items in it
is recorded so that servers can be checked against each other.

Read-only: it calls only the tools named in adapters.py and refuses a tool whose name
looks like a write. Nothing from a message is printed or saved: timings, counts and sizes.
"""

import argparse
import atexit
import datetime
import http.client
import json
import os
import platform
import queue
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import adapters
from adapters import BENCH, MAIL_INDEX, SCENARIOS, TITLES

RESULTS = BENCH / "results"
DEFAULT_WORDS = ["meeting", "invoice", "update"]
CANDIDATE_WORDS = [
    "meeting", "invoice", "update", "report", "order", "payment", "welcome", "account",
    "reminder", "confirmation", "ticket", "schedule", "project", "password", "delivery",
]
# A tool with one of these in its name is never called, whatever an adapter says.
WRITE_WORDS = re.compile(
    r"send|compose|reply|forward|move|delete|trash|flag|mark|update|create|draft|save|"
    r"export|sync|archive|write|manage|unsubscribe|empty|junk|rename",
    re.I,
)
BODY_KEYS = ("content", "body", "text", "body_text", "plain", "plain_text", "html")


class Timeout(Exception):
    pass


class Died(Exception):
    pass


# --- processes -------------------------------------------------------------------------

_live = set()


def spawn(argv, env=None, stderr=False):
    """Start a program in its own process group, so its children end with it."""
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None if stderr else subprocess.DEVNULL,
        env={**os.environ, **(env or {})},
        start_new_session=True,
    )
    _live.add(proc)
    return proc


def group_alive(pid):
    try:
        os.killpg(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def stop(proc):
    """End a server and everything it started (an osascript child, say).

    The process group is signalled before the pipes are closed: closing stdout while the
    reader thread waits on it would block until the server ends by itself.
    """
    _live.discard(proc)
    try:
        proc.stdin.close()
    except OSError:
        pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            break
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and (proc.poll() is None or group_alive(proc.pid)):
            time.sleep(0.005)
        if proc.poll() is not None and not group_alive(proc.pid):
            break
    try:
        proc.wait(1.0)
        proc.stdout.close()
    except (subprocess.TimeoutExpired, OSError):
        pass


@atexit.register
def _stop_all():
    for proc in list(_live):
        stop(proc)


# --- MCP over stdio ----------------------------------------------------------------------


class McpClient:
    """A minimal MCP client: newline-delimited JSON-RPC on the server's stdin and stdout."""

    def __init__(self, argv, env=None, stderr=False):
        self.spawned = time.perf_counter()
        self.proc = spawn(argv, env, stderr)
        self.inbox = queue.Queue()
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        # The arrival time is taken here, so that decoding JSON is not in the timing.
        try:
            for line in self.proc.stdout:
                self.inbox.put((time.perf_counter(), line))
        except (OSError, ValueError):
            pass
        self.inbox.put((time.perf_counter(), None))

    def _send(self, message):
        try:
            self.proc.stdin.write(json.dumps(message).encode() + b"\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            raise Died("the server closed its input")

    def request(self, method, params, timeout):
        """Returns (sent, arrived, message, bytes of the answer)."""
        self.next_id += 1
        wanted = self.next_id
        sent = time.perf_counter()
        self._send({"jsonrpc": "2.0", "id": wanted, "method": method, "params": params})
        deadline = sent + timeout
        while True:
            try:
                arrived, line = self.inbox.get(timeout=max(0.0, deadline - time.perf_counter()))
            except queue.Empty:
                raise Timeout()
            if line is None:
                raise Died("the server exited")
            try:
                message = json.loads(line)
            except ValueError:
                continue  # a server that logs to stdout
            if not isinstance(message, dict):
                continue
            if "method" in message and "id" in message:
                self._answer(message)
            elif message.get("id") == wanted:
                return sent, arrived, message, len(line)

    def _answer(self, message):
        """Servers may ask the client things. Only a ping gets a yes."""
        if message["method"] == "ping":
            reply = {"result": {}}
        else:
            reply = {"error": {"code": -32601, "message": "not offered by this client"}}
        self._send({"jsonrpc": "2.0", "id": message["id"], **reply})

    def initialize(self, timeout):
        """Returns (seconds from spawn to the answer, the server's info)."""
        _, arrived, message, _ = self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "applemaild-bench", "version": "1"},
            },
            timeout,
        )
        if "error" in message:
            raise Died("initialize was refused")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return arrived - self.spawned, message["result"].get("serverInfo", {})

    def tools(self, timeout=30):
        found, cursor = {}, None
        while True:
            params = {"cursor": cursor} if cursor else {}
            _, _, message, _ = self.request("tools/list", params, timeout)
            result = message.get("result", {})
            for tool in result.get("tools", []):
                found[tool["name"]] = tool
            cursor = result.get("nextCursor")
            if not cursor:
                return found

    def close(self):
        stop(self.proc)


def unwrap(message):
    """The decoded payload of a tools/call answer, and an error reason when it failed."""
    if "error" in message:
        return None, f"JSON-RPC error {message['error'].get('code')}", message["error"].get("message")
    result = message.get("result") or {}
    texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    if result.get("isError"):
        return None, "the tool reported an error", "\n".join(texts)
    structured = result.get("structuredContent")
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            structured = structured["result"]
        if isinstance(structured, str):
            # A tool that returns JSON as a string: the items are inside it.
            try:
                structured = json.loads(structured)
            except ValueError:
                pass
        return structured, None, None
    decoded = []
    for text in texts:
        try:
            decoded.append(json.loads(text))
        except ValueError:
            return "\n".join(texts), None, None
    if len(decoded) == 1:
        return decoded[0], None, None
    return decoded, None, None


# --- HTTP ----------------------------------------------------------------------------------


class HttpClient:
    """GET against applemaild, with a new connection per call or one kept open."""

    def __init__(self, url, keep):
        parts = urllib.parse.urlsplit(url)
        self.host, self.port = parts.hostname, parts.port or 80
        self.base = parts.path.rstrip("/")
        self.keep = keep
        self.conn = None
        self.reused = 0
        self.reconnects = 0

    def get(self, path, timeout):
        """Returns (seconds, status, body). The connection set-up is inside the timing."""
        start = time.perf_counter()
        for attempt in (0, 1):
            fresh = self.conn is None
            if fresh:
                self.conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
            self.conn.timeout = timeout
            if self.conn.sock is not None:
                self.conn.sock.settimeout(timeout)
            try:
                headers = {} if self.keep else {"Connection": "close"}
                if os.environ.get("APPLEMAILD_TOKEN"):
                    headers["Authorization"] = "Bearer " + os.environ["APPLEMAILD_TOKEN"]
                self.conn.request("GET", self.base + path, headers=headers)
                response = self.conn.getresponse()
                body = response.read()
            except TimeoutError:
                self.close()
                raise Timeout()
            except (http.client.HTTPException, OSError):
                # A kept connection the server has closed: once more on a new one.
                self.close()
                if fresh or attempt:
                    raise Died("the server did not answer")
                self.reconnects += 1
                continue
            seconds = time.perf_counter() - start
            if not self.keep or response.will_close:
                self.close()
            elif not fresh:
                self.reused += 1
            return seconds, response.status, body

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None


# --- measuring -----------------------------------------------------------------------------


class Sample:
    def __init__(self, seconds, items=None, size=None, error=None, detail=None, extra=None):
        self.seconds, self.items, self.size = seconds, items, size
        self.error, self.detail, self.extra = error, detail, extra or {}


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def ms(seconds):
    return round(seconds * 1000, 3)


def measure(step, opts, recover=lambda: None):
    """Probe, warm up, measure. `step(timeout)` makes one call and returns a Sample."""
    wait = max(opts.cutoff, opts.probe_wait)
    try:
        probe = step(wait)
    except Timeout:
        recover()
        return {"status": "skipped", "reason": f"probe took over {wait:g} s"}
    except Died as died:
        recover()
        return {"status": "error", "reason": str(died)}
    if probe.error:
        if opts.show_errors and probe.detail:
            print(f"      error text: {probe.detail[:400]}", file=sys.stderr)
        return {"status": "error", "reason": probe.error, "probe_ms": ms(probe.seconds)}
    if probe.seconds > opts.cutoff:
        # It did answer, so say how long it took and what it held, but do not time it.
        return {
            "status": "skipped",
            "reason": f"probe took {probe.seconds:.1f} s, over the limit of {opts.cutoff:g} s",
            "probe_ms": ms(probe.seconds), "items": probe.items, "bytes": probe.size,
            **probe.extra,
        }

    out = {"status": "ok", "probe_ms": ms(probe.seconds)}
    samples = []
    try:
        for index in range(opts.warmup + opts.runs):
            sample = step(opts.cutoff * 3)
            if sample.error:
                return {**out, "status": "error", "reason": "a later call failed: " + sample.error}
            if index >= opts.warmup:
                samples.append(sample)
    except Timeout:
        recover()
        return {**out, "status": "error", "reason": "a call after the probe timed out"}
    except Died as died:
        recover()
        return {**out, "status": "error", "reason": str(died)}

    if samples:
        times = [s.seconds for s in samples]
        counts = [s.items for s in samples]
        out.update(
            median_ms=ms(percentile(times, 0.5)),
            p5_ms=ms(percentile(times, 0.05)),
            p95_ms=ms(percentile(times, 0.95)),
            min_ms=ms(min(times)),
            max_ms=ms(max(times)),
            runs_ms=[ms(t) for t in times],
            items=counts[-1],
            items_stable=len(set(counts)) == 1,
            bytes=samples[-1].size,
            **samples[-1].extra,
        )
    else:
        out.update(items=probe.items, bytes=probe.size, **probe.extra)
    return out


def judge(adapter, scenario, payload, size, seconds, opts):
    """Turn a decoded answer into a Sample: is it a real result, how many items."""
    error = adapter.hidden_error(payload)
    if error:
        return Sample(seconds, error=error)
    items = adapter.count(scenario, payload)
    extra = {}
    if scenario in ("accounts", "list", "get") and not items and items is not None:
        return Sample(seconds, error="the answer is empty")
    if scenario == "get" and isinstance(payload, dict):
        extra["body_chars"] = max(
            (len(payload[k]) for k in BODY_KEYS if isinstance(payload.get(k), str)), default=None
        )
    if isinstance(payload, dict):
        for key in adapters.APPLEMAILD_TOTAL_KEYS:
            if isinstance(payload.get(key), int):
                extra["total_reported"] = payload[key]
                break
        if isinstance(payload.get("has_more"), bool):
            extra["has_more"] = payload["has_more"]
    if opts.shape and (adapter.key, scenario) not in _shaped:
        _shaped.add((adapter.key, scenario))
        print(f"      shape: {skeleton(payload)}", file=sys.stderr)
    return Sample(seconds, items, size, extra=extra)


_shaped = set()


def skeleton(value, depth=0):
    """The structure of an answer with every value taken out, for writing an adapter."""
    if isinstance(value, dict):
        if depth > 2:
            return "{...}"
        parts = []
        for key, inner in list(value.items())[:25]:
            shown = key if re.fullmatch(r"[a-z][A-Za-z0-9_]{0,30}", str(key)) else "<key>"
            parts.append(f"{shown}: {skeleton(inner, depth + 1)}")
        return "{" + ", ".join(parts) + "}"
    if isinstance(value, list):
        return f"[{len(value)} x {skeleton(value[0], depth + 1)}]" if value else "[0]"
    if isinstance(value, str):
        if depth == 0:
            lines = value.splitlines()
            masked = [re.sub(r"\d", "9", re.sub(r"[^\W\d_]", "x", l))[:60] for l in lines[:8]]
            return f"text, {len(lines)} lines: " + " | ".join(masked)
        return f"str({len(value)})"
    return type(value).__name__


# --- one server ------------------------------------------------------------------------------


def searches(opts):
    return [(s, w) for s in ("search_subject", "search_body") for w in opts.words]


def wanted(opts, scenario):
    return scenario in opts.scenarios


def note(text):
    print(text, file=sys.stderr, flush=True)


_last = [time.perf_counter()]


def report(name, result):
    if result["status"] == "ok" and "median_ms" in result:
        text = f"{result['median_ms']:.2f} ms  items={result.get('items')}"
    elif result["status"] == "ok":
        text = f"once: {result.get('ms')} ms  items={result.get('items')}"
    else:
        text = result["status"] + (": " + result["reason"] if result.get("reason") else "")
    if result.get("busy_after_s"):
        text += f"; Mail was busy for {result['busy_after_s']:.0f} s after it"
    now = time.perf_counter()
    note(f"    {name:<28} {text}   [{now - _last[0]:.0f} s]")
    _last[0] = now


class McpRun:
    """Runs the scenarios against one MCP server, restarting it when a call hangs."""

    def __init__(self, adapter, argv, opts):
        self.adapter, self.argv, self.opts = adapter, argv, opts
        self.client = None
        self.tools = {}
        self.info = {}
        self.payloads = {}
        self.quick = None  # seconds a cheap call takes when Mail is idle
        self.waited = 0.0

    def start(self):
        self.client = McpClient(self.argv, self.adapter.env, self.opts.stderr)
        _, self.info = self.client.initialize(60)
        self.tools = self.client.tools()

    def respawn(self):
        if self.client:
            self.client.close()
        self.client = None
        try:
            self.start()
        except (Timeout, Died):
            self.client = None

    def restart(self):
        """After a call was given up on: a new process, and wait until Mail is free again.

        Stopping an AppleScript server does not stop what Mail is doing for it, and the
        next calls are slow until Mail is done. So the cheap accounts call is repeated
        until it is as quick as it was, and the wait is recorded with the scenario.
        """
        began = time.perf_counter()
        self.respawn()
        time.sleep(self.opts.settle)
        call = self.adapter.call("accounts", None, self.opts.limit, None)
        if self.quick is not None and call is not None:
            limit = max(3 * self.quick, 1.0)
            while self.client and time.perf_counter() - began < self.opts.settle_max:
                try:
                    sent, arrived, _, _ = self.client.request(
                        "tools/call", {"name": call[0], "arguments": call[1]}, 30
                    )
                    if arrived - sent < limit:
                        break
                    time.sleep(2)
                except (Timeout, Died):
                    self.respawn()
        self.waited += time.perf_counter() - began

    def cold_start(self, timeout):
        client = McpClient(self.argv, self.adapter.env, self.opts.stderr)
        try:
            seconds, _ = client.initialize(timeout)
        finally:
            client.close()
        return Sample(seconds, items=1)

    def check(self, tool, arguments):
        if WRITE_WORDS.search(tool):
            return f"refused: the tool name {tool} looks like a write"
        spec = self.tools.get(tool)
        if spec is None:
            return f"the server has no tool {tool}"
        known = (spec.get("inputSchema") or {}).get("properties")
        unknown = [a for a in arguments if known is not None and a not in known]
        if unknown:
            return f"the tool {tool} has no argument {', '.join(unknown)}"
        return None

    def step(self, scenario, tool, arguments):
        def call(timeout):
            if self.client is None:
                raise Died("the server could not be restarted")
            sent, arrived, message, size = self.client.request(
                "tools/call", {"name": tool, "arguments": arguments}, timeout
            )
            payload, error, detail = unwrap(message)
            if error:
                return Sample(arrived - sent, error=error, detail=detail)
            sample = judge(self.adapter, scenario, payload, size, arrived - sent, self.opts)
            if not sample.error:
                self.payloads[scenario] = payload
            return sample

        return call

    def scenario(self, scenario, word=None, ref=None, limit=None, once=False):
        """Measure one scenario. `once` makes a single untimed-method call instead."""
        call = self.adapter.call(scenario, word, limit or self.opts.limit, ref)
        if call is None:
            return {"status": "not offered"}
        problem = self.check(*call)
        if problem:
            return {"status": "error", "reason": problem}
        step = self.step(scenario, *call)
        self.waited = 0.0
        result = self.once(step) if once else measure(step, self.opts, self.restart)
        if self.waited:
            result["busy_after_s"] = round(self.waited, 1)
        return result

    def once(self, step):
        try:
            sample = step(self.opts.once_timeout)
        except Timeout:
            self.restart()
            return {"status": "skipped", "reason": f"took over {self.opts.once_timeout:g} s"}
        except Died as died:
            self.restart()
            return {"status": "error", "reason": str(died)}
        if sample.error:
            return {"status": "error", "reason": sample.error}
        return {"status": "ok", "ms": ms(sample.seconds), "items": sample.items, **sample.extra}

    def close(self):
        if self.client:
            self.client.close()


def run_mcp(adapter, opts):
    out = {"name": adapter.name, "kind": "mcp", "note": adapter.note, "scenarios": {}}
    argv = adapter.command()
    if argv is None:
        return {**out, "status": "not installed"}
    if adapter.needs and not Path(adapter.needs).exists():
        return {**out, "status": "not ready", "reason": f"{Path(adapter.needs).name} is missing"}
    out["version"] = adapter.version()
    out["command"] = " ".join(a.replace(str(BENCH) + "/", "") for a in argv)
    run = McpRun(adapter, argv, opts)
    results = out["scenarios"]

    if wanted(opts, "cold_start"):
        results["cold_start"] = measure(run.cold_start, opts)
        report("cold_start", results["cold_start"])
    try:
        run.start()
    except (Timeout, Died) as failure:
        return {**out, "status": "error", "reason": f"did not start: {failure or 'timed out'}"}
    out["status"] = "ok"
    out["server_info"] = {k: run.info.get(k) for k in ("name", "version")}
    out["tools"] = len(run.tools)

    try:
        for scenario in ("accounts", "list"):
            if wanted(opts, scenario):
                results[scenario] = run.scenario(scenario)
                report(scenario, results[scenario])
        if results.get("accounts", {}).get("median_ms"):
            run.quick = results["accounts"]["median_ms"] / 1000
        if wanted(opts, "get"):
            if adapter.call("get", None, opts.limit, {"id": 0, "item": {}}) is None:
                results["get"] = {"status": "not offered"}
            else:
                if "list" not in run.payloads:
                    # No listing to take an id from: ask for one email, untimed.
                    run.scenario("list", limit=1, once=True)
                ref = adapter.reference(run.payloads["list"]) if "list" in run.payloads else None
                if ref is None:
                    results["get"] = {"status": "skipped", "reason": "no id: the listing gave none"}
                else:
                    results["get"] = run.scenario("get", ref=ref)
                    results["get"]["id_kind"] = type(ref["id"]).__name__
            report("get", results["get"])
        # The timed calls of a kind first, for every word, and only then the calls that ask
        # for every match: those are the ones a slow server has to be stopped in.
        for scenario in ("search_subject", "search_body"):
            if not wanted(opts, scenario):
                continue
            for word in opts.words:
                results[f"{scenario}:{word}"] = run.scenario(scenario, word=word)
                report(f"{scenario}:{word}", results[f"{scenario}:{word}"])
            for word in opts.words:
                result = results[f"{scenario}:{word}"]
                if result["status"] == "ok" and opts.all_limit:
                    result["all"] = run.scenario(scenario, word=word, limit=opts.all_limit, once=True)
                    result["all"]["limit"] = opts.all_limit
                    report(f"  every match of {word}", result["all"])
    finally:
        run.close()
    return out


def run_floor(adapter, opts):
    out = {
        "name": adapter.name, "kind": "floor", "note": adapter.note,
        "version": adapter.version(), "status": "ok", "scenarios": {},
    }
    adapter.open()
    results = out["scenarios"]

    def step_for(scenario, word, limit):
        def call(timeout):
            seconds, rows = adapter.run(scenario, word, limit, None)
            return Sample(seconds, len(rows))

        return call

    plan = [(s, None) for s in ("accounts", "list")] + searches(opts)
    for scenario, word in plan:
        if not wanted(opts, scenario):
            continue
        key = f"{scenario}:{word}" if word else scenario
        if adapter.run(scenario, word, 1, None) is None:
            results[key] = {"status": "not offered"}
            continue
        results[key] = measure(step_for(scenario, word, opts.limit), opts)
        if word and opts.all_limit:
            seconds, rows = adapter.run(scenario, word, opts.all_limit, None)
            results[key]["all"] = {
                "status": "ok", "ms": ms(seconds), "items": len(rows), "limit": opts.all_limit,
            }
        report(key, results[key])
    for scenario in ("cold_start", "get"):
        if wanted(opts, scenario):
            results[scenario] = {"status": "not offered"}
    adapter.close()
    return out


def wait_for_http(url, path, seconds):
    """Poll until the server answers 200 on `path`. Returns the time it took."""
    start = time.perf_counter()
    client = HttpClient(url, keep=False)
    while time.perf_counter() - start < seconds:
        try:
            _, status, _ = client.get(path, 1.0)
            if status == 200:
                return time.perf_counter() - start
        except (Died, Timeout):
            pass
        time.sleep(0.001)
    raise Timeout()


def run_http(adapter, opts, keep):
    label = "kept connection" if keep else "new connection per call"
    out = {
        "name": f"applemaild, {label}", "kind": "http", "note": adapter.note,
        "url": opts.url, "status": "ok", "scenarios": {},
    }
    results = out["scenarios"]
    client = HttpClient(opts.url, keep)
    payloads = {}

    def step_for(scenario, path):
        def call(timeout):
            seconds, status, body = client.get(path, timeout)
            if status != 200:
                return Sample(seconds, error=f"HTTP status {status}")
            try:
                payload = json.loads(body)
            except ValueError:
                return Sample(seconds, error="the answer is not JSON")
            sample = judge(adapter, scenario, payload, len(body), seconds, opts)
            if not sample.error:
                payloads[scenario] = payload
            return sample

        return call

    def scenario(name, word=None, ref=None, every=False):
        limit = opts.all_limit if every else opts.limit
        path = adapter.path(name, word, limit, ref, every)
        if path is None:
            return {"status": "not offered"}
        if not every:
            return measure(step_for(name, path), opts, client.close)
        try:
            sample = step_for(name, path)(opts.once_timeout)
        except (Timeout, Died) as failure:
            return {"status": "error", "reason": str(failure) or "timed out"}
        if sample.error:
            return {"status": "error", "reason": sample.error}
        return {"status": "ok", "ms": ms(sample.seconds), "items": sample.items,
                "limit": limit, **sample.extra}

    try:
        _, _, body = client.get(adapter.path("accounts", None, opts.limit, None), 5)
    except (Timeout, Died):
        return {**out, "status": "error", "reason": "nothing answers at that URL"}

    for name in ("accounts", "list"):
        if wanted(opts, name):
            results[name] = scenario(name)
            report(name, results[name])
    if wanted(opts, "get"):
        if "list" not in payloads:
            scenario("list")
        ref = adapter.reference(payloads["list"]) if "list" in payloads else None
        if ref is None:
            results["get"] = {"status": "skipped", "reason": "no id: the listing gave none"}
        else:
            results["get"] = scenario("get", ref=ref)
        report("get", results["get"])
    for name, word in searches(opts):
        if not wanted(opts, name):
            continue
        result = scenario(name, word=word)
        if result["status"] == "ok" and opts.all_limit:
            result["all"] = scenario(name, word=word, every=True)
        results[f"{name}:{word}"] = result
        report(f"{name}:{word}", result)
    if keep:
        out["connections_reused"] = client.reused
        out["reconnects"] = client.reconnects
    client.close()
    return out


def run_applemaild(opts):
    """Both HTTP variants, and the cold start when the harness may start the server."""
    adapter = adapters.Applemaild()
    ready = adapter.path("accounts", None, opts.limit, None)
    cold = {"status": "not measured", "reason": "give --applemaild-cmd to measure it"}
    proc = None
    if opts.applemaild_cmd:
        argv = shlex.split(opts.applemaild_cmd)

        def cold_start(timeout):
            started = spawn(argv, stderr=opts.stderr)
            try:
                return Sample(wait_for_http(opts.url, ready, timeout), items=1)
            finally:
                stop(started)

        if wanted(opts, "cold_start"):
            cold = measure(cold_start, opts)
            cold["until"] = f"the first 200 on {ready}"
        proc = spawn(argv, stderr=opts.stderr)
        try:
            wait_for_http(opts.url, ready, 30)
        except Timeout:
            stop(proc)
            failed = {"name": adapter.name, "kind": "http", "status": "error",
                      "reason": "the command did not bring a server up", "scenarios": {}}
            return {"applemaild-new": failed}
    report("cold_start", cold)
    out = {}
    try:
        for key, keep in (("applemaild-new", False), ("applemaild-keep", True)):
            note(f"  {key}")
            out[key] = run_http(adapter, opts, keep)
            if out[key]["status"] != "ok":
                note(f"    {out[key]['status']}: {out[key].get('reason', '')}")
            out[key]["scenarios"]["cold_start"] = cold
            if opts.applemaild_version:
                out[key]["version"] = opts.applemaild_version
    finally:
        if proc:
            stop(proc)
    return out


# --- the mailbox and the machine -------------------------------------------------------------


def index_db():
    return sqlite3.connect(f"file:{MAIL_INDEX}?mode=ro", uri=True)


def mailbox_facts():
    try:
        db = index_db()
        urls = [u for (u,) in db.execute("select url from mailboxes")]
        facts = {
            "messages": db.execute("select count(*) from messages").fetchone()[0],
            "mailboxes": len(urls),
            "accounts": len({u.split("/")[2] for u in urls if u.count("/") >= 2}),
            "index_bytes": MAIL_INDEX.stat().st_size,
        }
        db.close()
        return facts
    except (sqlite3.Error, OSError) as failure:
        return {"error": type(failure).__name__}


def word_facts(word):
    """How many rows of Mail's index have the word in the subject. The check for servers."""
    try:
        db = index_db()
        rows, distinct = db.execute(
            "select count(*), count(distinct m.global_message_id) from messages m "
            "join subjects s on s.rowid = m.subject where s.subject like ?",
            (f"%{word}%",),
        ).fetchone()
        live = db.execute(
            "select count(*) from messages m join subjects s on s.rowid = m.subject "
            "where s.subject like ? and m.deleted = 0",
            (f"%{word}%",),
        ).fetchone()[0]
        db.close()
        return {"word": word, "subject_rows": rows, "subject_rows_not_deleted": live,
                "subject_distinct_messages": distinct}
    except sqlite3.Error as failure:
        return {"word": word, "error": type(failure).__name__}


def sysctl(name):
    return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()


def machine_facts():
    return {
        "model": sysctl("hw.model"),
        "cpu": sysctl("machdep.cpu.brand_string"),
        "cores": int(sysctl("hw.ncpu") or 0),
        "memory_gb": round(int(sysctl("hw.memsize") or 0) / 2**30),
        "macos": platform.mac_ver()[0],
        "build": subprocess.run(
            ["sw_vers", "-buildVersion"], capture_output=True, text=True
        ).stdout.strip(),
        "python": platform.python_version(),
        "mail_running": subprocess.run(["pgrep", "-x", "Mail"], capture_output=True).returncode == 0,
    }


# --- the table -----------------------------------------------------------------------------


def row_keys(data):
    keys = [s for s in SCENARIOS if not s.startswith("search")]
    for word in data["words"]:
        keys += [f"search_subject:{word['word']}", f"search_body:{word['word']}"]
    used = {k for server in data["servers"].values() for k in server.get("scenarios", {})}
    return [k for k in keys if k in used]


def row_title(key):
    scenario, _, word = key.partition(":")
    return TITLES[scenario] + (f" “{word}”" if word else "")


def time_cell(result):
    if result is None:
        return "—"
    status = result["status"]
    if status == "ok" and "median_ms" in result:
        return f"**{result['median_ms']:.2f}** ({result['p5_ms']:.2f}–{result['p95_ms']:.2f})"
    if status == "not offered":
        return "—"
    return f"{status}: {result.get('reason', '')}".rstrip(": ")


def count_cell(result):
    if result is None:
        return "—"
    if result["status"] == "skipped" and result.get("items") is not None:
        return f"{result['items']} (from the probe)"
    if result["status"] != "ok":
        return "—"
    text = "?" if result.get("items") is None else str(result["items"])
    if result.get("items_stable") is False:
        text += " (changed between calls)"
    every = result.get("all")
    if every and every["status"] == "ok":
        text += f" / {every['items']}"
        if every.get("total_reported") is not None:
            text += f" (says {every['total_reported']})"
    elif every:
        text += f" / {every['status']}"
    if result.get("body_chars") is not None:
        text += f" (body {result['body_chars']} chars)"
    return text


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def markdown(data):
    machine, mailbox, method = data["machine"], data["mailbox"], data["method"]
    servers = {k: s for k, s in data["servers"].items() if s.get("scenarios")}
    names = [s["name"] for s in servers.values()]
    keys = row_keys(data)
    out = [
        f"# Benchmark {data['started']} ({data['label']})",
        "",
        f"{machine['model']}, {machine['cpu']}, {machine['cores']} cores, "
        f"{machine['memory_gb']} GB, macOS {machine['macos']} ({machine['build']}). "
        f"Mailbox: {mailbox.get('messages', '?')} messages in {mailbox.get('mailboxes', '?')} "
        f"mailboxes of {mailbox.get('accounts', '?')} account ids.",
        "",
        f"Milliseconds, median of {method['runs']} calls after {method['warmup']} warm-up "
        f"calls, with p5–p95 in brackets. A scenario whose first call takes over "
        f"{method['probe_cutoff_s']:g} s is skipped. Lists ask for {method['limit']} items.",
        "",
        table(["Scenario"] + names,
              [[row_title(k)] + [time_cell(s["scenarios"].get(k)) for s in servers.values()]
               for k in keys]),
        "",
        "## Items returned",
        "",
        f"What each answer held: the count at the limit of {method['limit']}, and after the "
        f"slash the count when asked for up to {method['all_limit']}. "
        "The last column is the number of rows in Mail's own index whose subject has the word "
        "(all rows, then rows not marked deleted).",
        "",
    ]
    truth = {w["word"]: w for w in data["words"]}
    rows = []
    for key in keys:
        if key == "cold_start":
            continue
        scenario, _, word = key.partition(":")
        fact = truth.get(word, {})
        index = "—"
        if scenario == "search_subject" and "subject_rows" in fact:
            index = f"{fact['subject_rows']} / {fact['subject_rows_not_deleted']}"
        rows.append([row_title(key)] + [count_cell(s["scenarios"].get(key)) for s in servers.values()]
                    + [index])
    out += [table(["Scenario"] + names + ["Mail's index"], rows), "", "## Servers", ""]
    for key, server in data["servers"].items():
        line = f"- **{server['name']}** (`{key}`): "
        if server["status"] != "ok":
            line += server["status"] + (", " + server["reason"] if server.get("reason") else "")
        else:
            line += f"version {server.get('version') or 'unknown'}"
            if server.get("tools"):
                line += f", {server['tools']} tools"
            if "connections_reused" in server:
                line += f", {server['connections_reused']} calls on a reused connection"
        out.append(line + ". " + server.get("note", ""))
    return "\n".join(out) + "\n"


# --- main ------------------------------------------------------------------------------------


def parse():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--servers", help="comma-separated keys; default: all that are installed")
    parser.add_argument("--scenarios", help="comma-separated; default: " + ",".join(SCENARIOS))
    parser.add_argument("--words", help="search words; default: " + ",".join(DEFAULT_WORDS))
    parser.add_argument("--label", default="baseline", help="goes into the result file name")
    parser.add_argument("--url", help="applemaild's address, like http://127.0.0.1:8765")
    parser.add_argument("--applemaild-cmd", help="command that starts applemaild on --url; "
                        "the harness then starts and stops it, and measures its cold start")
    parser.add_argument("--applemaild-version", help="recorded with the result")
    parser.add_argument("--only-applemaild", action="store_true", help="skip the other servers")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--cutoff", type=float, default=10.0, help="probe limit in seconds")
    parser.add_argument("--probe-wait", type=float, default=60.0,
                        help="how long to wait for a probe before the server is stopped; an "
                        "answer after --cutoff is still a skip, with its time recorded")
    parser.add_argument("--limit", type=int, default=50, help="items a list or search asks for")
    parser.add_argument("--all-limit", type=int, default=5000,
                        help="limit of the one untimed search that counts matches; 0 turns it off")
    parser.add_argument("--once-timeout", type=float, default=30.0)
    parser.add_argument("--settle", type=float, default=5.0,
                        help="seconds to wait after a call was given up on")
    parser.add_argument("--settle-max", type=float, default=300.0,
                        help="longest wait for Mail to be free again after such a call")
    parser.add_argument("--no-save", action="store_true", help="print the table only")
    parser.add_argument("--list", action="store_true", help="show what is installed and exit")
    parser.add_argument("--pick-words", action="store_true",
                        help="count candidate words in the subjects of Mail's index and exit")
    parser.add_argument("--shape", action="store_true",
                        help="print the structure of each answer, values removed")
    parser.add_argument("--show-errors", action="store_true",
                        help="print a server's error text (it may name a mailbox; never saved)")
    parser.add_argument("--stderr", action="store_true", help="let the servers' stderr through")
    opts = parser.parse_args()
    opts.scenarios = opts.scenarios.split(",") if opts.scenarios else list(SCENARIOS)
    opts.words_given = bool(opts.words)
    opts.words = opts.words.split(",") if opts.words else list(DEFAULT_WORDS)
    unknown = [s for s in opts.scenarios if s not in SCENARIOS]
    if unknown:
        parser.error("unknown scenario: " + ", ".join(unknown))
    if (opts.only_applemaild or opts.applemaild_cmd) and not opts.url:
        parser.error("--only-applemaild and --applemaild-cmd need --url")
    return opts


def main():
    opts = parse()
    known = {a.key: a for a in adapters.SERVERS}

    if opts.pick_words:
        for word in opts.words if opts.words_given else CANDIDATE_WORDS:
            fact = word_facts(word)
            print(f"{word:<14} subject rows: {fact.get('subject_rows', fact.get('error'))}")
        return 0
    if opts.list:
        for adapter in adapters.SERVERS:
            argv = adapter.command() if adapter.kind == "mcp" else True
            ready = argv and not (getattr(adapter, "needs", None) and not Path(adapter.needs).exists())
            state = "ready" if ready else ("index missing" if argv else "not installed")
            print(f"{adapter.key:<14} {state:<14} {adapter.version() or '':<24} {adapter.name}")
        return 0

    if opts.only_applemaild:
        chosen = []
    elif opts.servers:
        missing = [k for k in opts.servers.split(",") if k not in known]
        if missing:
            sys.exit("unknown server: " + ", ".join(missing) + ". Known: " + ", ".join(known))
        chosen = [known[k] for k in opts.servers.split(",")]
    else:
        chosen = list(adapters.SERVERS)

    started = datetime.datetime.now()
    data = {
        "schema": 1,
        "label": opts.label,
        "started": started.strftime("%Y-%m-%d %H:%M"),
        "machine": machine_facts(),
        "mailbox": mailbox_facts(),
        "method": {
            "probe_cutoff_s": opts.cutoff, "warmup": opts.warmup, "runs": opts.runs,
            "limit": opts.limit, "all_limit": opts.all_limit,
        },
        "words": [word_facts(w) for w in opts.words],
        "servers": {},
    }
    for adapter in chosen:
        note(f"{adapter.key}")
        runner = run_floor if adapter.kind == "floor" else run_mcp
        data["servers"][adapter.key] = runner(adapter, opts)
        server = data["servers"][adapter.key]
        if server["status"] != "ok":
            note(f"    {server['status']}" + (": " + server["reason"] if server.get("reason") else ""))
    if opts.url:
        note("applemaild")
        data["servers"].update(run_applemaild(opts))
    data["seconds"] = round((datetime.datetime.now() - started).total_seconds(), 1)

    text = markdown(data)
    print(text)
    if not opts.no_save:
        RESULTS.mkdir(exist_ok=True)
        label = re.sub(r"[^A-Za-z0-9_.-]+", "-", opts.label)
        stem = str(RESULTS / f"{started.strftime('%Y-%m-%d-%H%M')}-{label}")
        Path(stem + ".json").write_text(json.dumps(data, indent=1) + "\n")
        Path(stem + ".md").write_text(text)
        note(f"saved {stem}.json")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        _stop_all()
        sys.exit("interrupted: nothing was saved")
