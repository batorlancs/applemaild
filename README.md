# applemaild

Your Apple Mail as a local API. One binary, written in [Blood](https://github.com/anomalyco/blood),
that reads what Mail has already synced to your Mac and serves it on `127.0.0.1`: REST for your
code, MCP for your agents.

**Read-only by default.** The default token can only read. Reversible actions (read/unread,
flag, move, archive, trash), drafts and sending are opt-in with stronger tokens, and MCP sending
is off unless you start the server with `--dangerously-allow-mcp-send`. It never writes to
Mail's files, and it never permanently deletes mail.

```mermaid
flowchart LR
    mail["Mail.app"] -->|writes| disk[("~/Library/Mail")]
    disk -->|"read-only"| serve["applemaild serve"]
    disk -->|"read-only"| index["applemaild index"]
    serve -->|"starts when mail changes"| index
    index -->|writes| store[("store.db (index + drafts)")]
    store --> serve
    serve -->|"actions + send (opt-in tokens)"| mail
    serve -->|"/v1 REST and events"| apps["your code"]
    serve -->|"/mcp"| agents["your agents"]
```

- `serve` keeps Mail's index in memory and answers every request.
- `index` parses the message files into `store.db`, for search, then exits. If a broken mail
  crashes it, the server stays up. Delete `store.db` and the index is built again (drafts kept
  there would be lost).
- Drafts live only in `store.db` until sent; actions and sending ask Mail.app on the real
  mailbox only, one at a time through a worker thread.

With 63,000 messages the index loads in about 65 ms, and a change in Mail is in the API about
0.3 s later.

## Run it

Needs macOS with Mail set up, Blood 0.0.26 and [just](https://github.com/casey/just).

```sh
just build
out/applemaild      # http://127.0.0.1:8025
```

The program that starts it, usually your terminal, needs **Full Disk Access** to read Mail's
folder. macOS also asks once whether it may control Mail: that is for checking for new mail,
downloading attachments, and (only with a stronger token) actions and sending. `--no-mail` turns
all of it off.

## Use it

Every request needs the token.

```sh
AUTH="Authorization: Bearer $(out/applemaild token)"

curl -H "$AUTH" '127.0.0.1:8025/v1/messages?limit=5&brief=1'    # newest mail
curl -H "$AUTH" '127.0.0.1:8025/v1/search?q=invoice'            # best match first
curl -N -H "$AUTH" '127.0.0.1:8025/v1/events'                   # changes as they happen
```

Claude Code:

```sh
claude mcp add --transport http applemaild http://127.0.0.1:8025/mcp --header "$AUTH"
```

A read token is enough for reads. Make stronger tokens when you need them; a running server
picks them up within seconds:

```sh
out/applemaild token --scope actions   # reversible actions + drafts (MCP included)
out/applemaild token --scope send      # also sending; MCP send only with the dangerous flag
```

Sending from MCP also requires starting the server with `--dangerously-allow-mcp-send`: agents
with a send token can then mail anyone without a human in between. Off by default; keep it off
unless you mean it.

A draft is a new message, a reply or a forward, with recipients by name and with files, and
goes out exactly as it stands when you send it. Changes and sending go through Mail.app's
scripting, which has limits of its own: on Gmail accounts a message cannot be archived, and
the text is plain (it arrives as written). Both are in
[docs/api.md](docs/api.md), with how they were measured in [docs/findings/](docs/findings/).

All routes, filters and tools: [docs/api.md](docs/api.md).

## What leaves your Mac

Nothing, by default. A draft does not leave your Mac until you send it with a send token; then
Mail sends it through your own mail account, and that copy is out of applemaild's hands. If you
allow a Gmail account, applemaild asks Google every 3 s whether there is new mail, because Gmail
tells Mail 20 to 35 s late. It can see labels and headers, not the text.
Setup: [docs/google.md](docs/google.md).

## Work on it

```sh
just quick          # while working: all but the tests that wait for real timers
just check-all      # checks, lint, unit tests, safety guard, end to end. Invented mail only
just all            # the same, and the rules on your real mailbox
./run               # build, install to ~/.local/bin, restart the LaunchAgent if there is one
```

`main` changes only through pull requests, tested on a Mac before they are opened: how that goes is in
[the `pr` skill](.claude/skills/pr/SKILL.md).

Start with [AGENTS.md](AGENTS.md), for people too. Then:
[architecture](docs/architecture.md) ·
[Mail's store](docs/mail-store.md) ·
[measurements](docs/findings/) ·
[when something is wrong](docs/troubleshooting.md) ·
[search](docs/search-engines.md) ·
[testing](docs/testing.md) ·
[benchmarks](bench/README.md)

## License

[MIT](LICENSE)
