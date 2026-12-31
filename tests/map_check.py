#!/usr/bin/env python3
"""`just docs`: do the notes still name what is there? An agent believes them.

  * every route of server/api.blood and server/live.blood and every tool of server/mcp.blood is in the feature map
  * the map names no route or tool that is gone
  * every file and every `just` recipe that a note names exists
  * AGENTS.md, which every session reads, stays short

Needs no Blood and no mail.
"""
import glob, os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); os.chdir(ROOT)
MAP = ".claude/skills/verify/features.md"
AGENTS_MOST = 4600  # bytes, about 1,100 tokens
bad = []
read = lambda p: open(p, encoding="utf-8").read()

features = read(MAP)
routes = {f"{m.upper()} {p}" for m, p in re.findall(r'\bb\.add\w*\(\.(\w+), "([^"]+)"', read("server/api.blood") + read("server/live.blood"))}
tools = set(re.findall(r'"name":"(mail_\w+)"', read("server/mcp.blood")))
if len(routes) < 20 or len(tools) < 10: bad.append("this check no longer finds the routes or the tools in the code: bring tests/map_check.py up to date")
in_map = set(re.findall(r"`((?:GET|POST|PATCH|DELETE) /[^`]+)`", features)); tools_in_map = set(re.findall(r"`(mail_\w+)`", features))
for x in sorted((routes | tools) - in_map - tools_in_map): bad.append(f"{MAP}: `{x}` is missing: add it to the row of its feature, with its files and tests")
for x in sorted((in_map - routes) | (tools_in_map - tools)): bad.append(f"{MAP}: `{x}` is not in the code any more: take it out")

recipes = set(re.findall(r"(?m)^([a-z][\w-]*)(?: [^:\n]*)?:(?!=)", read("justfile")))
notes = ["AGENTS.md", "README.md", *glob.glob("docs/**/*.md", recursive=True), *glob.glob(".claude/skills/**/*.md", recursive=True), ".github/pull_request_template.md"]
for note in notes:
    for n, line in enumerate(read(note).split("\n"), 1):
        for path in re.findall(r"`([\w.][\w./-]*\.(?:blood|py|sh|md|json|yml))\b[^`]*`", line):
            top = path.split("/")[0]
            if "/" in path and top not in ("server", "lib", "docs", "tests", "bench", "experiments", ".claude", ".github"): continue
            places = [path] if "/" in path else [path, f"server/{path}", f"tests/{path}", f"tests/e2e/{path}", f"tests/fixtures/{path}", f"docs/{path}", os.path.join(os.path.dirname(note), path)]
            if path.startswith(("out/", "bench/results")) or any(os.path.exists(p) for p in places): continue
            if "/" in path or note == MAP: bad.append(f"{note}:{n}: `{path}` does not exist: name the file that took its place")
        for recipe in re.findall(r"`just ([a-z][\w-]*)", line):
            if recipe not in recipes: bad.append(f"{note}:{n}: there is no recipe `just {recipe}`: see `just --list`")
size = len(read("AGENTS.md").encode())
if size > AGENTS_MOST: bad.append(f"AGENTS.md: {size} bytes, at most {AGENTS_MOST}: every session pays for it. Move what holds for one kind of task to a note or a skill")
for b in bad: print(f"docs: {b}")
if not bad: print(f"docs: ok ({len(routes)} routes, {len(tools)} tools, {len(notes)} notes)")
sys.exit(1 if bad else 0)
