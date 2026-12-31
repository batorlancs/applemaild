#!/usr/bin/env python3
"""Asks a real server, on invented mail, and shows what it answers. For looking, not for testing.

    python3 tests/try.py [--scope read|actions|send] [--save NAME] STEP [STEP ...]

A STEP is one of
    'GET /v1/messages?limit=2'                 any method and path, then a JSON body if there is one
    'POST /v1/drafts {"to":["a@b.example"]}'
    'MCP mail_search {"q":"invoice"}'          an MCP tool; `MCP` alone lists the tools
    'MAIL add --subject Hello'                 the mail changes: an action of tests/fixtures/mutate.py
    'EVENTS 3'                                 what /v1/events says in 3 s; opened before the step ahead of it

`{last.PATH}` in a step is a value of the answer before it, as in
    'POST /v1/drafts {"subject":"x"}' 'GET /v1/drafts/{last.id}'

The server is started for this run on a copy of the invented mail and with a folder of its own, and
stopped after it. It cannot be pointed at the real mailbox, so everything it prints may be shown.
`--save NAME` also writes steps and answers to out/evidence/NAME.md. Ends with 1 when the server
died, answered 500, or a step could not be read; a refusal (4xx) is an answer.
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "e2e"))
from client import Server, EventStream

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--scope", default="read", choices=("read", "actions", "send"))
p.add_argument("--save", default="", metavar="NAME")
p.add_argument("--max", type=int, default=2500, help="characters shown of one answer (0: all)")
p.add_argument("--binary", default=os.path.join(HERE, "..", "out", "applemaild"))
p.add_argument("steps", nargs="+", metavar="STEP")
a = p.parse_args()
if a.save and not re.fullmatch(r"[\w-]+", a.save): sys.exit("try: --save takes letters, digits, - and _")

work = tempfile.mkdtemp(prefix="applemaild-try-")
mail, data = os.path.join(work, "mail"), os.path.join(work, "data")
shutil.copytree(os.path.join(HERE, "fixtures", "out"), mail)
said, last, srv, bad = [], None, None, False


def show(text):
    print(text, flush=True); said.append(text)


def fill(step):
    """The step with every `{last.PATH}` replaced."""
    def value(m):
        v = last
        for part in m.group(1).split("."):
            try: v = v[int(part)] if isinstance(v, list) else v[part]
            except (KeyError, IndexError, ValueError, TypeError): sys.exit(f"try: the last answer has no {m.group(1)!r}")
        return str(v)
    return re.sub(r"\{last\.([\w.]+)\}", value, step)


def ask(method, path, body=None):
    global last, bad
    began = time.perf_counter()
    status, headers, raw = srv.raw(path, method, body, {"Content-Type": "application/json"} if body else None)
    ms = (time.perf_counter() - began) * 1000
    kind = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
    try: last = json.loads(raw); text = json.dumps(last, indent=1, ensure_ascii=False)
    except ValueError: last = None; text = raw.decode("utf-8", "replace") if kind.startswith(("text/", "message/")) else f"({len(raw)} bytes of {kind or 'nothing'})"
    if a.max and len(text) > a.max: text = f"{text[:a.max]}\n… {len(text) - a.max} more characters (--max 0 shows all)"
    show(f"{status} in {ms:.1f} ms\n{text}")
    if status >= 500: bad = True


try:
    token = subprocess.run([a.binary, "token", "--data", data, "--scope", a.scope], capture_output=True, text=True, check=True).stdout.strip()
    srv = Server(a.binary, 0, mail_root=os.path.join(mail, "V10"), accounts=os.path.join(mail, "Accounts4.sqlite"), extra=["--data", data])
    srv.token = token
    streams = {}
    for i, step in enumerate(a.steps):
        after = a.steps[i + 1].split() if i + 1 < len(a.steps) else []
        if after and after[0] == "EVENTS": streams[i + 1] = EventStream(srv.port, token)
        step = fill(step); show(f"\n> {step}")
        word, _, rest = step.partition(" ")
        if word == "MAIL":
            done = subprocess.run([sys.executable, os.path.join(HERE, "fixtures", "mutate.py"), "--root", mail, *__import__("shlex").split(rest)], capture_output=True, text=True)
            if done.returncode: sys.exit(f"try: {done.stderr.strip()}")
            last = json.loads(done.stdout); show(done.stdout.strip()); time.sleep(1.5)
        elif word == "EVENTS":
            stream = streams.get(i) or EventStream(srv.port, token)
            stream.read(float(rest or 3)); stream.close()
            last = [{"event": e, "id": n, "data": d} for e, n, d in stream.seen]; show(json.dumps(last, indent=1, ensure_ascii=False))
        elif word == "MCP":
            tool, _, args = rest.partition(" ")
            call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": json.loads(args or "{}")}} if tool else {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            ask("POST", "/mcp", json.dumps(call))
        elif word in ("GET", "HEAD", "POST", "PATCH", "DELETE") and rest.startswith("/"):
            path, _, body = rest.partition(" ")
            ask(word, path, body or None)
        else: sys.exit(f"try: {step!r} is no step; see --help")
        if not srv.alive(): show("the server died"); bad = True; break
finally:
    if srv: srv.stop()
    shutil.rmtree(work, ignore_errors=True)
if a.save:
    out = os.path.join(HERE, "..", "out", "evidence", f"{a.save}.md"); os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w").write(f"# {a.save}\n\nInvented mail, scope `{a.scope}`.\n\n```\n" + "\n".join(said).strip() + "\n```\n"); print(f"\nsaved: {os.path.relpath(out)}")
sys.exit(1 if bad else 0)
