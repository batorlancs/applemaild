# The loop. `just all` is what a change must pass.
set shell := ["zsh", "-cu"]

blood := env("HOME") / ".blood/bin/blood"

default: all

# Everything a change must pass, on the Mac that has the mail.
all: check-all e2e-real

# The part of it that needs no mail and no permission: invented mail only, works in any worktree.
# Notes in out/checked which files it passed on; `gh pr create` asks for that (.claude/hooks).
check-all:
    #!/bin/sh
    set -e
    before=$(sh tests/tree.sh)
    {{just_executable()}} checks e2e
    mkdir -p out
    if [ "$(sh tests/tree.sh)" = "$before" ]; then echo "$before" > out/checked; echo "check-all: passed on $before"
    else echo "check-all: passed, but files changed meanwhile; run it again before a pull request"; exit 1; fi

# While working: all of it but the two parts that wait for real timers (e2e-live, e2e-google).
quick: checks e2e-fast

# What needs no server, beside each other.
[parallel]
checks: check lint guard docs test build fixtures

[parallel]
[private]
e2e-fast: e2e-routes e2e-sync e2e-writes

check:
    {{blood}} check

# Fails on a warning. A failure that is dropped on purpose names the error it drops.
lint:
    {{blood}} lint

# Unit tests of every package, the ones outside the workspace too.
test:
    {{blood}} test
    for p in lib/*/; do if ! grep -q "\"${p%/}\"" workspace.blood && [ -f "$p/package.blood" ]; then (cd "$p" && {{blood}} test) || exit 1; fi; done

build:
    {{blood}} build applemaild.main --release -o out/applemaild

# The invented Mail folder that the end-to-end tests run on, built again when its builder changed.
fixtures:
    #!/bin/sh
    made=tests/fixtures/out/expected.json
    if [ ! -f $made ] || [ tests/fixtures/build.py -nt $made ] || [ tests/fixtures/storelib.py -nt $made ]; then
        python3 tests/fixtures/build.py --out tests/fixtures/out
    fi

# The server against the invented mail: five parts beside each other, each on free ports.
[parallel]
e2e: e2e-routes e2e-sync e2e-live e2e-google e2e-writes

# Every route, every answer compared with expected.json.
e2e-routes: build fixtures
    python3 tests/e2e/run.py --binary out/applemaild --fixtures tests/fixtures/out

# The mail changing under the running server.
e2e-sync: build
    python3 tests/e2e/sync.py --binary out/applemaild

# /v1/events, dropped connections and a restart. One part alone: `python3 tests/e2e/live.py --part client`.
e2e-live: build fixtures
    python3 tests/e2e/live.py --binary out/applemaild

# New Gmail, with a pretend Google. One part alone: `python3 tests/e2e/google.py --part allow`.
e2e-google: build fixtures
    python3 tests/e2e/google.py --binary out/applemaild

# Tokens, reversible actions, drafts, sending and the MCP gate (no real mail touched).
e2e-writes: build fixtures
    python3 tests/e2e/writes.py --binary out/applemaild

# Changes and sending on the real Mail, in the one account named: `just e2e-writes-live me@example.com`.
# Not part of `all`, because it changes mail: it marks and moves one message of that account and
# puts it back, and sends one mail from the account to itself. Prints ids, counts and timings only.
e2e-writes-live account: build
    python3 tests/e2e/writes_live.py --binary out/applemaild --account {{account}}

# What state Mail is in for sending by script: running, hidden, stuck threads, the feature flag.
# Only looks, prints numbers only. What each line means: docs/troubleshooting.md.
doctor port="8025":
    sh tests/mail-doctor.sh {{port}}

# Rules that must hold on the real mailbox. Prints counts and timings only.
e2e-real: build
    python3 tests/e2e/real.py --binary out/applemaild

# Timings of this server and the others that bench/setup.sh installed, saved under bench/results.
# The search store must be built first (run the server once, or `out/applemaild index`).
bench label="run": build
    APPLEMAILD_TOKEN=$(out/applemaild token) python3 bench/harness.py --label {{label}} --url http://127.0.0.1:8765 --applemaild-cmd "out/applemaild --port 8765 --no-mail"

# How well the search finds the right message, on the invented mails alone (tuning half).
find: build
    python3 bench/find/make_db.py out/find.db
    python3 bench/find/run.py out/find.db bench/find/queries.jsonl --split dev
    python3 bench/find/run.py out/find.db bench/find/queries.jsonl --split dev --engines sqlite-now,sqlite-best-any,blood --rewritten bench/find/rewritten.jsonl

# Fails when anything that could change mail is in the code, or when the guard no longer sees it.
guard:
    python3 tests/guard.py
    python3 tests/guard_selftest.py

# Fails when the notes name a file or a recipe that is gone, or leave out a route or a tool.
docs:
    python3 tests/map_check.py

# Asks a server of its own, on a copy of the invented mail: `just try 'GET /v1/messages?limit=1'`.
# All of what it can do: `python3 tests/try.py --help`.
[positional-arguments]
try *steps: build fixtures
    python3 tests/try.py "$@"

# Starts the server on the real mailbox.
run: build
    out/applemaild
