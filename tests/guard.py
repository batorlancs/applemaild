#!/usr/bin/env python3
"""The safety check: `just guard`. Can anything here change mail, or talk to somebody it should not?

It works from lists of what is allowed, not of what is forbidden: a call nobody thought of is
refused until it is added here, by hand and in a pull request. What the compiler can hold, it
holds (`needs` in every signature, `caps` in every package); this file holds the rest:

  packages   what each package may reach at all
  system     which parts of `std.sys` and `std.os` the server may use; no program is ever started
             outside lib/mailapp
  mail       only the worker reaches `mailapp.Change`; its scripts never delete mail
  files      only server/datadir.blood writes files, only the two store files open a database
             for writing, and only applemaild's own
  routes     every route is GET or named here
  network    Google's addresses, with the permission that can change nothing

`tests/guard_selftest.py` breaks each rule once and expects to be caught. Needs no Blood.
"""
import os, re, sys

CAPS = {"lib/sqlite3": "[.Fs]", "lib/mime": "[]", "lib/htmltext": "[]", "lib/mailapp": "[.Process]"}
SYSTEM = {"Fs", "Stdio", "Env", "Random", "Net", "Poll", "Clock", "Dns", "TlsRoots", "IoError", "FileKind"}
OS = {"args", "argv0_bytes", "Errno", "Fd"}
READS = {"read", "read_into", "read_text", "read_at", "list", "stat", "exists", "open", "close"}
ROUTES = {
    ("Post", "/mcp"), ("Post", "/v1/refresh"), ("Post", "/v1/actions"),
    ("Post", "/v1/drafts"), ("Patch", "/v1/drafts/{id}"), ("Delete", "/v1/drafts/{id}"),
    ("Post", "/v1/drafts/{id}/send"), ("Post", "/v1/drafts/{id}/files"), ("Delete", "/v1/drafts/{id}/files/{file}"),
}
ADDRESSES = {
    "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com", "https://gmail.googleapis.com",
    "https://www.googleapis.com/auth/gmail.metadata", "https://myaccount.google.com/connections",
    "https://console.cloud.google.com/apis/library/gmail.googleapis.com",
}
CHANGES_MAIL = re.compile(
    r"\b(send|delete|move|duplicate|reply|forward|redirect|bounce)\b|outgoing message|make new"
    r"|set (read|flagged|junk|deleted|mailbox|flag|background|subject|content|sender)|empty trash|erase|synchronize", re.I)
# The two things the send script may remove: the recipients Mail itself put on a message it has
# not sent yet, and the one signature the script made to carry the text of that mail.
MAY_DELETE = re.compile(r"(delete every (to|cc|bcc) recipient of outMsg|tell application \"Mail\" to delete \(every signature whose name is my textName\(\)\))$")
UNSENT = re.compile(r"set outMsg to (make new outgoing message with properties \{[^}]*\}|reply orig opening window false|forward orig opening window false)$")


def sources(root):
    """Every Blood file that goes into the program, as (path, [(line number, code)]) without comments."""
    out = []
    for top in ("server", "lib"):
        for folder, _, names in os.walk(os.path.join(root, top)):
            for n in sorted(names):
                if not n.endswith(".blood") or n.endswith("_tests.blood") or n in ("package.blood", "workspace.blood"): continue
                path = os.path.join(folder, n)
                lines = open(path, encoding="utf-8").read().split("\n")
                out.append((os.path.relpath(path, root), [(i + 1, l) for i, l in enumerate(lines) if not l.lstrip().startswith("//")]))
    return out


def check(root):
    """What is wrong, a line each: where, what, and what to do instead."""
    bad = []
    say = lambda path, n, what, instead: bad.append(f"{path}:{n}: {what}\n    instead: {instead}")
    read = lambda path: open(os.path.join(root, path), encoding="utf-8").read()
    files = sources(root)

    # packages
    manifest = read("server/package.blood")
    for package, caps in CAPS.items():
        if f"    caps: {caps}\n" not in read(f"{package}/package.blood"):
            say(f"{package}/package.blood", 1, f"this package must have `caps: {caps}`", "keep the package pure and let the server do what needs the system")
        dep = re.search(rf'Dep \{{ name: "{package[4:]}".*', manifest)
        if not dep or f"caps: {caps}" not in dep.group(0):
            say("server/package.blood", 1, f"{package} is given other `caps` than {caps}", "see CAPS in tests/guard.py")

    for path, code in files:
        mine = path.startswith("server/")
        routes = any("http.RouterBuilder" in line for _, line in code)
        for n, line in code:
            # system
            if path != "lib/mailapp/ask.blood" and path != "lib/mailapp/change.blood":
                for what in re.findall(r"std\.sys\.(\w+)", line):
                    if what in SYSTEM or (what == "Host" and path == "server/main.blood"): continue
                    if path.startswith("lib/") and path.endswith("/bench.blood"): continue
                    say(path, n, f"`std.sys.{what}` is not allowed here", "ask through `mailapp.Ask`; if it is no program and changes nothing, add it to SYSTEM in tests/guard.py")
                for what in re.findall(r"std\.os\.(\w+)", line):
                    if what not in OS and not path.endswith("/bench.blood"): say(path, n, f"`std.os.{what}` is not allowed here", "use the services of std.sys")
            if re.search(r"\bextern\b|std\.Unsafe", line) and path != "lib/sqlite3/sqlite3.blood":
                say(path, n, "C code outside lib/sqlite3", "use std, or make the case for a binding in a package of its own")
            # mail
            if re.search(r"\bmailapp\.Change\b", line) and path not in ("server/worker.blood", "server/main.blood"):
                say(path, n, "`mailapp.Change` can change mail, and only the worker may need it", "queue a job (server/jobs.blood) and let server/worker.blood do it")
            if re.search(r"\b(ChangeMail|AskMac)\b", line) and path != "server/main.blood" and not path.startswith("lib/mailapp/"):
                say(path, n, "the real Mail is put in place in server/main.blood only", "take the service through `needs`")
            # files
            if mine:
                for what in re.findall(r"\bFs\.(\w+)", line):
                    if what in READS or path == "server/datadir.blood" or (what == "with_lock" and path == "server/main.blood"): continue
                    say(path, n, f"`Fs.{what}` may change a file", "add a function to server/datadir.blood that can only reach applemaild's own folder")
                if re.search(r"\bFs\.open\(", line) and not re.search(r"\bFs\.open\([^()]*, \.Read\)", line):
                    say(path, n, "a file is opened for more than reading", "open it with `.Read`")
                if re.search(r"\bwith (std\.sys\.)?Fs\b|\bFs\s*=", line): say(path, n, "`Fs` under another name hides what is done with it", "call `std.sys.Fs` by its name")
            if "open_write" in line and path != "lib/sqlite3/sqlite3.blood":
                if path not in ("server/store.blood", "server/draftstore.blood"):
                    say(path, n, "a database is opened for writing outside the store", "put it in server/store.blood or server/draftstore.blood")
                elif "open_write(store_path(data_dir))" not in line:
                    say(path, n, "only applemaild's own store may be opened for writing", "open `store_path(data_dir)`; Mail's files are read with `open_read`")
            # routes
            if routes and re.search(r"\bb\.add\w*\(", line):
                m = re.search(r'\bb\.add\w*\(\.(\w+), "([^"]*)"', line)
                if not m: say(path, n, "a route whose method or path is not written out", "write both as literals, so that this check can read them")
                elif m.group(1) not in ("Get", "Head") and m.groups() not in ROUTES:
                    say(path, n, f"{m.group(1).upper()} {m.group(2)} is a new route that can change something", "a read is GET; a write needs a token level (`level_for`), tests, and a line in ROUTES")
            # network
            for url in re.findall(r"https?://[a-z0-9$][\w${}./-]*", line, re.I):
                url = url.rstrip("./")
                if url in ADDRESSES or url.startswith(("http://127.0.0.1", "http://${")): continue
                say(path, n, f"{url} is an address nobody agreed to", "the only network is Google's, for accounts the user allowed (docs/google.md)")
            for what in re.findall(r"ClientRequest\.(\w+)", line):
                if what != "get" and 'ClientRequest.post("${at.token}${path}")' not in line:
                    say(path, n, f"a {what} request could change something at Google", "only the key is asked for with POST (`token_request`)")

    # The scripts, line by line.
    by_path = dict(files)
    ask, change = by_path["lib/mailapp/ask.blood"], by_path["lib/mailapp/change.blood"]
    for n, line in ask:
        if CHANGES_MAIL.search(line): say("lib/mailapp/ask.blood", n, "a word that changes mail is in the file that only asks", "it belongs in lib/mailapp/change.blood, behind `Change`")
    for n, line in change:
        s = line.strip()
        if re.search(r"\bdelete\b|empty trash|erase", s, re.I) and not MAY_DELETE.search(s):
            say("lib/mailapp/change.blood", n, "a delete that could reach a message", "Trash is a move; nothing is ever deleted for good")
        if re.search(r"set outMsg to|to outMsg\s*$", s) and not UNSENT.search(s):
            say("lib/mailapp/change.blood", n, "`outMsg` must be a message Mail has just made and not sent", "make it in one of the three allowed ways (UNSENT in tests/guard.py)")
        if re.search(r"content *: *bodyText|set content of outMsg to bodyText", s) and s != "set theSig to make new signature with properties {name:my textName(), content:bodyText}":
            say("lib/mailapp/change.blood", n, "the text of a mail given as `content` goes out as a quotation", "give it as the one-time signature (docs/findings/sending.md)")
    if sum(bool(re.search(r'^return "applemaild: [a-z ]+"$', l)) for _, l in change) != 1:
        say("lib/mailapp/change.blood", 1, "`textName` must be one fixed name that says it is applemaild's", "without it the script could delete a signature of the owner")
    return bad


if __name__ == "__main__":
    found = check(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    for f in found: print(f"guard: {f}")
    if not found: print("guard: ok")
    sys.exit(1 if found else 0)
