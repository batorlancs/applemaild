# bench

Times real calls against Apple Mail servers on this Mac's real mailbox: the other MCP servers
as the baseline, and applemaild over HTTP. Python, standard library only.

It is read-only. It calls only the tools named in `adapters.py`, refuses any tool whose name
looks like a write, and starts a server in its read-only mode when it has one. Nothing from a
message is printed or saved: timings, counts and sizes only.

## Setup

```
bench/setup.sh             # installs the other servers under bench/.competitors/ (git-ignored)
bench/setup.sh rusty       # one of them
bench/setup.sh --no-index  # without building imdinu's index
python3 bench/harness.py --list
```

`setup.sh` puts every server in its own folder with its own venv or build, and nothing outside
`bench/.competitors/`. imdinu's server needs an index of every message body, built once (it
reads every message file); it is kept in `bench/.competitors/imdinu/index.db` and the time it
took in `index-build.txt` beside it. Delete `bench/.competitors/` to remove all of it.

`mcp-apple-mail` also runs without setup when uv has version 3.3.0 in its cache
(`uvx --offline`, the way the owner's Claude Code starts it).

## Run

```
python3 bench/harness.py                                   # every installed server
python3 bench/harness.py --servers rusty,imdinu --label after-x
python3 bench/harness.py --only-applemaild --url http://127.0.0.1:8765 --label fts
python3 bench/harness.py --only-applemaild --url http://127.0.0.1:8765 \
    --applemaild-cmd "server/applemaild --port 8765"       # also measures its cold start
python3 bench/selftest.py                                  # checks the harness, needs no Mail
```

A run writes `results/<date>-<time>-<label>.json` and the same table as `.md`, and prints the
table. `--no-save` only prints. Mail must be running for the AppleScript servers, and a run
with `mcp-apple-mail` in it takes about ten minutes, nearly all of it waiting for that server.
Run nothing else heavy meanwhile: the fast servers answer in fractions of a millisecond.

## Compare

```
python3 bench/compare.py results/OLD.json results/NEW.json
python3 bench/compare.py --latest --server applemaild-keep
```

Prints old and new medians and the change in percent. A change that is inside the spread of
the runs is marked "noise".

## Scenarios

| Key | What is timed |
| --- | --- |
| `cold_start` | starting the process until it answers `initialize` (HTTP: until the first 200) |
| `accounts` | list the accounts |
| `list` | the 50 newest emails |
| `get` | one email by id with its body; the id is the first one of the server's own listing |
| `search_subject:<word>` | search in subjects, 50 results |
| `search_body:<word>` | search in bodies, 50 results |

The words are `meeting`, `invoice` and `update` (`--words` changes them; `--pick-words` counts
candidates in the subjects of Mail's index and prints the counts only).

## Method

- One **probe** call first. When it takes over 10 seconds the scenario is skipped, with the time
  it took. When it has not answered after 60 seconds the server is stopped and started again.
- **After a call was given up on**, Mail can stay slow for a while (measured: a 5.7 s subject
  search took 29 s right after an abandoned body search). So the harness then repeats the
  cheap accounts call until it is quick again, and records the wait as `busy_after_s`. For the
  same reason the timed searches of every word run before the calls that ask for every match.
- Then **5 warm-up** calls and **10 measured** ones on the same process. The table shows the
  **median**, with p5 and p95, in milliseconds. `cold_start` starts a new process every time.
- The clock runs from writing the request to the arrival of the complete answer. Decoding the
  answer is outside it. The harness itself costs about 0.03 ms per MCP call and 0.2 ms per HTTP
  call (see `selftest.py`).
- **Every answer is checked**: a JSON-RPC error, `isError`, a `success: false` or an error text
  inside a success, an empty listing and a tool or argument the server does not have are all
  errors, not timings.
- **Counts are recorded** to check the servers against each other: the items each answer held,
  and for a search one more untimed call that asks for up to 5000 matches. The table puts the
  count of matching rows in Mail's own index next to them for subject searches.
- applemaild is measured twice, as `applemaild-new` (a new connection per call, set-up inside
  the clock) and `applemaild-keep` (one connection kept open).
- `sqlite-floor` is not a server: it asks Mail's index the same questions in-process. It shows
  what the index alone costs.

## Adding a server

Add a class to `adapters.py` and put it in `SERVERS`:

```python
class Mine(Mcp):
    key = "mine"
    name = "my server"
    commands = [[COMPETITORS / "mine/bin/server", "--read-only"]]

    def call(self, scenario, word, limit, ref):
        if scenario == "list":
            return "list_emails", {"limit": limit}
        if scenario == "get":
            return "get_email", {"id": ref["id"]}
        return None   # not offered
```

Add its install to `setup.sh`, then run `python3 bench/harness.py --servers mine --shape
--no-save`: `--shape` prints the structure of each answer with the values removed, which is
enough to see whether `count` and `reference` need overriding.

applemaild's routes are in `APPLEMAILD_ROUTES` in `adapters.py`, and nowhere else.

## Files

```
harness.py   the runner: MCP and HTTP clients, the method, the table
adapters.py  one class per server, and applemaild's routes
compare.py   two result files side by side
setup.sh     installs the other servers
selftest.py  runs the harness against selftest_server.py, a stand-in with invented mail
results/     one .json and one .md per run
```
