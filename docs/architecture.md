# Architecture

Two programs from one binary, and three places data lives.

```
Mail.app ──writes──▶ ~/Library/Mail/V10 (index + message files)      never written by us
                          │ read-only
        ┌─────────────────┴──────────────────┐
  applemaild serve                      applemaild index
  picture of the index in memory        reads message files, writes the store
  HTTP + MCP on 127.0.0.1               started by serve when mail changes, then exits
        └──────────reads──▶ store.db ◀──writes──┘      ~/Library/Application Support/applemaild
```

## The files of `server/`

In reading order:

| File | Holds |
| --- | --- |
| `main.blood` | arguments, `serve`, `index`, the threads |
| `snapshot.blood` | Mail's index loaded into memory, ids, mailbox roles |
| `state.blood` | what the server holds; when to load again, what changed (`diff`), what is asked of Mail unprompted |
| `door.blood` | who may ask: the token, the host name, no web pages |
| `api.blood` | the routes and what answers each, lists of messages and conversations |
| `filter.blood` | the query string: which messages match, what an id names, where a page starts |
| `render.blood`, `json.blood` | the JSON of a message, a conversation, a mailbox, changes, health; small JSON writers |
| `message.blood`, `paths.blood` | one message: its file, text, files |
| `live.blood` | `/v1/events`, and the tick that follows Mail and tells the listeners |
| `wal.blood` | tells Mail's own notes from a write that matters, by the pages in the write-ahead log |
| `store.blood` | applemaild's own store and the indexer |
| `datadir.blood` | the rest of applemaild's own folder: the token, Google's permission, copies of files |
| `find.blood`, `findserve.blood` | the ranked search: its index and matching; the worker that builds it, and its answer |
| `search.blood`, `text.blood` | exact search over the store, snippets; folding, hashing, query values |
| `mcp.blood` | the same reads as MCP tools |
| `mailapp.blood` | the only file that talks to Mail.app |
| `google.blood`, `googleallow.blood` | asks Google whether there is new Gmail, and the command that allows it (`google.md`) |
| `findlab.blood` | `try-find`: runs the ranked search for `bench/find` |

## serve

- **The picture** (`server/snapshot.blood`): every row of Mail's index that a list needs, as
  parallel lists, newest first. Loading all of it takes about 65 ms for 63,000 messages, so a
  change is handled by loading again and comparing, not by patching.
- **One thread answers.** The HTTP server calls `State.refresh` five times a second. It looks at the size
  and time of Mail's index files; once they have been quiet for one look, or busy for 2 s, it
  loads a new picture, compares it with the old one (`diff`), and adds the differences to the
  change list under a new revision. A request waits at most one load.
- **The door** (`server/door.blood`) is asked before the router: a request without the token, under
  another host name or from a web page learns nothing, not even which routes there are.
- **Lists and subject search** never touch a disk: they walk the lists in memory. A search word
  is checked once against each distinct subject and address, then messages are filtered by number.
- **One message** (`server/message.blood`): the file is found from the mailbox and the row number
  (`server/paths.blood`), read, parsed by `lib/mime`, and its HTML turned to text by `lib/htmltext`.
- **Ranked search** (`server/find.blood`, `server/findserve.blood`): an index in memory over
  subject, people, file names and text. A second thread builds it on all cores (0.8 s for 63,000
  messages) and hands it over; requests use the old one until then. It is built again when mail
  or the store changes, for at most a fifth of the time. See `docs/search-engines.md`.
- **Exact search** (`server/search.blood`): SQLite FTS5 in the store gives row numbers; the picture
  filters and orders them; snippets are cut from the stored text.
- **Live updates** (`server/live.blood`): the tick that follows Mail also tells the listeners of
  `/v1/events`. Requests and ticks share one thread, so a client that connects cannot miss a
  change between its first event and the next. A client that does not read is cut off at 1 MB.
- **Mail.app** (`server/mailapp.blood`): the only file that talks to it. Start hidden, check for
  new mail, save one attachment. Only for the real mailbox, never for a folder given with `--mail`.

## index

`index_once` in `server/store.blood`. Loads the picture, asks the store what it has read, and
reads what is new or changed: a message with no row, a partial file that became whole, a file
that arrived. Files are read and parsed on all cores (`par_map`), written in one thread. The
text is stored as it is; the full-text index gets the folded text (lower case, no accents), so
it matches the way subject search does. Before a batch the row numbers are written to `meta`;
a run that dies leaves them there and the next run reads them one at a time and marks the one
that kills it, so one bad message cannot stop the index for good.

## Why it is built this way

- **System SQLite, not Blood's `bsqlite`**: 10 times faster on Mail's index and it has FTS5.
  And only one engine should ever touch Mail's live files.
- **A second process for indexing**: parsing mail is the risky part, and a trap in Blood ends the
  process. The server stays up; the indexer is restarted by the next change.
- **Ids from the Message-ID header**: Mail's row numbers are not stable, and its Exchange store
  will be rebuilt when Microsoft retires EWS in 2027.
- **The store is an index, not a copy**: Mail stays the one place mail lives. Delete `store.db`
  and it is rebuilt in about 15 s.

## Staying in step with Mail

- **Mail's index changed** (size or time of the file or its `-wal`): load again once it is
  quiet for one tick, or after 2 s of writing, and never more often than ten times the cost of
  a load. A change is in the API about 0.3 s after Mail commits it.
- **The store changed** (the indexer wrote): take the attachment counts from it again.
- **Mail wrote, but nothing is new**: it does so about once a second while it checks for mail.
  `server/wal.blood` reads in SQLite's write-ahead log which pages were written. Only Mail's own
  notes (`properties`, counters in `mailboxes`): nothing to do. Anything else, or not certain:
  `index_print` looks at every message in 25 ms, and only when that differs the index is loaded.
  This took the server from 5.5% to 0.4% of one core with a check every 5 s.
- **Loading** reads the whole index in one transaction. Mail writes while the server reads; with
  one transaction per query a new message came without its subject, or crashed the load.
- **A new message has no file yet, or a partial one**: look once a second for up to 10 minutes,
  and record a change when it comes. Mail often lists a message before its text is there.
- **Every `--check-every` seconds** (1800): ask Mail to check for new mail in every account, when
  Mail runs. Only a safety net: Mail hears of new mail by itself (IMAP IDLE, Exchange's own
  push). Do not make this short. At every check Mail reads the state of every message of a Gmail
  account again: 3.6 MB and 4 s of processor time for 47,000 messages. Every 5 s passes Google's
  2,500 MB a day in a few hours, and even every 2 minutes comes to 2,600 MB; Google then locks
  the account out for 1 to 24 hours. `POST /v1/refresh` does it now.
- **How fast new mail comes** (measured 2026-12-30): Gmail tells Mail 19 to 35 s after it has the
  mail, and Mail has it within 1 s after that. A restart of Mail changes nothing. A check finds a
  mail in 4 to 7 s in a small account. `docs/google.md` is the way around it.
- **A file Mail has not downloaded is asked for**: Mail is told to save the message's
  attachments, which downloads them into Mail's own store; the server then serves from there.
