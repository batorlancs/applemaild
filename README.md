# applemaild

Your Apple Mail as a local API. One binary, written in [Blood](https://github.com/anomalyco/blood),
that reads what Mail has already synced to your Mac and serves it on `127.0.0.1`: REST for your
code, MCP for your agents.

**Read-only.** It cannot send, move, delete or mark mail, and it never writes to Mail's files.

```mermaid
flowchart LR
    mail["Mail.app"] -->|writes| disk[("~/Library/Mail")]
    disk -->|"read-only"| serve["applemaild serve"]
    disk -->|"read-only"| index["applemaild index"]
    serve -->|"starts when mail changes"| index
    index -->|writes| store[("store.db")]
    store --> serve
    serve -->|"/v1 REST and events"| apps["your code"]
    serve -->|"/mcp"| agents["your agents"]
```

- `serve` keeps Mail's index in memory and answers every request.
- `index` parses the message files into `store.db`, for search, then exits. If a broken mail
  crashes it, the server stays up. Delete `store.db` and it is built again.

With 63,000 messages the index loads in about 65 ms, and a change in Mail is in the API about
0.3 s later.

## Run it

Needs macOS with Mail set up, Blood 0.0.26 and [just](https://github.com/casey/just).

```sh
just build
out/applemaild      # http://127.0.0.1:8025
```

The program that starts it, usually your terminal, needs **Full Disk Access** to read Mail's
folder. macOS also asks once whether it may control Mail: that is for checking for new mail and
for downloading attachments. `--no-mail` turns both off.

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

All routes, filters and tools: [docs/api.md](docs/api.md).

## What leaves your Mac

Nothing, by default. If you allow a Gmail account, applemaild asks Google every 3 s whether there
is new mail, because Gmail tells Mail 20 to 35 s late. It can see labels and headers, not the text.
Setup: [docs/google.md](docs/google.md).

## Work on it

```sh
just check-all      # checks, unit tests, read-only guard, end to end. Invented mail only
just all            # the same, and the rules on your real mailbox
./run               # build, install to ~/.local/bin, restart the LaunchAgent if there is one
```

`main` changes only through pull requests, tested on a Mac before they are opened: how that goes is in
[AGENTS.md](AGENTS.md#shipping-a-change).

Start with [AGENTS.md](AGENTS.md), for people too. Then:
[architecture](docs/architecture.md) ·
[Mail's store](docs/mail-store.md) ·
[measurements](docs/findings.md) ·
[search](docs/search-engines.md) ·
[testing](docs/testing.md) ·
[benchmarks](bench/README.md)

## License

[MIT](LICENSE)
