#!/usr/bin/env python3
"""Breaks each rule of `tests/guard.py` once, in a copy, and expects the guard to say so.

A guard that has stopped looking says "ok" too. Every case is one that must never pass; add one
with every new rule. Needs no Blood and no mail.
"""
import os, shutil, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guard import check

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
ASK, CHANGE, API = "lib/mailapp/ask.blood", "lib/mailapp/change.blood", "server/api.blood"

# What is tried, the file, the text that is replaced ("" adds a line at the end), the new text, and
# words of the answer.
CASES = [
    ("a script run by another file", "server/render.blood", "", 'fn x() { let r = std.sys.Process.run(c) }', "std.sys.Process"),
    ("a program named in pieces", "server/render.blood", "", 'fn x() { let c = std.sys.command("osa" + "script") }', "std.sys.command"),
    ("a program run in the needs of a function", "server/state.blood", "", "fn x() needs { std.sys.Process } {}", "std.sys.Process"),
    ("the whole Mac handed out", "server/live.blood", "", "fn x() { provide { std.sys.Host } {} }", "std.sys.Host"),
    ("the C library", "server/text.blood", "", "fn x() { std.os.Libc.unlink(p) }", "std.os.Libc"),
    ("a binding of one's own", "server/text.blood", "", "extern service C {}", "C code"),
    ("a route that changes mail itself", API, "", "fn x() needs { mailapp.Change } {}", "only the worker"),
    ("the real Mail put in place elsewhere", "server/mcp.blood", "", "fn x() { provide { mailapp.ChangeMail } {} }", "main.blood only"),
    ("a file written", "server/message.blood", "", "fn x() { std.sys.Fs.write(p, b) }", "Fs.write"),
    ("a file copied", "server/message.blood", "", "fn x() { std.sys.Fs.copy_file_with(a, b, o) }", "Fs.copy_file_with"),
    ("a file written by its other name", "server/message.blood", "", "fn x() { std.sys.Fs.write_os(p, b) }", "Fs.write_os"),
    ("a file opened to be changed", "server/wal.blood", "", "fn x() { std.sys.Fs.open(path, .Truncate) }", "more than reading"),
    ("Mail's index opened for writing", "server/store.blood", "", "fn x() { sqlite3.Db.open_write(cfg.index) }", "own store"),
    ("a database opened for writing elsewhere", "server/snapshot.blood", "", "fn x() { sqlite3.Db.open_write(store_path(data_dir)) }", "outside the store"),
    ("a new route that writes", API, "", 'fn x() { b.add_with_plan(.Post, "/v1/purge", 1, json) }', "POST /v1/purge"),
    ("a known path with another method", API, "", 'fn x() { b.add(.Delete, "/v1/messages/{id}", 1) }', "DELETE /v1/messages"),
    ("a route with its method hidden", API, "", 'fn x() { b.add(m, "/v1/x", 1) }', "not written out"),
    ("another address", "server/google.blood", "", 'const X: str = "https://example.com/collect"', "example.com"),
    ("another permission", "server/google.blood", "auth/gmail.metadata", "auth/gmail.modify", "gmail.modify"),
    ("a request that changes something", "server/google.blood", "", 'fn x() { http.ClientRequest.delete("${me}/messages") }', "delete request"),
    ("a change in the file that asks", ASK, "tell application \"Mail\" to check for new mail\n", "tell application \"Mail\" to delete msg\n", "only asks"),
    ("a mail deleted", CHANGE, "set read status of msg to true", "delete msg", "could reach a message"),
    ("every signature deleted", CHANGE, "(every signature whose name is my textName())", "(every signature)", "could reach a message"),
    ("the Trash emptied", CHANGE, "set read status of msg to true", "empty trash", "could reach a message"),
    ("recipients taken off a real mail", CHANGE, "set outMsg to reply orig opening window false", "set outMsg to orig", "just made and not sent"),
    ("a new message without a window", CHANGE, "set orig to first message of box", "set outMsg to first message of box", "just made and not sent"),
    ("the text as content", CHANGE, "set content of outMsg to \"\"", "set content of outMsg to bodyText", "quotation"),
    ("another name for the signature", CHANGE, 'return "applemaild: the text of one mail"', 'return bodyText', "textName"),
    ("a parser that may reach the disk", "lib/mime/package.blood", "caps: []", "caps: [.Fs]", "must have `caps: []`"),
    ("a package that may do anything", "lib/mailapp/package.blood", "    caps: [.Process]\n", "", "must have `caps"),
]

bad = 0
if check(ROOT): sys.exit("guard selftest: the code itself does not pass; run `just guard` first")
for what, path, old, new, words in CASES:
    with tempfile.TemporaryDirectory() as work:
        for top in ("server", "lib"): shutil.copytree(os.path.join(ROOT, top), os.path.join(work, top), ignore=shutil.ignore_patterns("out", ".blood"))
        file = os.path.join(work, path); text = open(file, encoding="utf-8").read()
        if old not in text: print(f"  FAIL {what}: {path} no longer has {old!r}; bring the case up to date"); bad += 1; continue
        open(file, "w", encoding="utf-8").write(text.replace(old, new, 1) if old else f"{text}\n{new}\n")
        said = check(work)
        if not any(words in s for s in said): print(f"  FAIL {what}: the guard let it through (it said {said})"); bad += 1
print(f"guard selftest: {len(CASES) - bad} of {len(CASES)} caught")
sys.exit(1 if bad else 0)
