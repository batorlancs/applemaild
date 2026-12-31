# Search, and other servers

Measured on the owner's Mac (macOS 27.2, about 63,000 messages, 2 Gmail and 2 Exchange accounts) in
December 2026. Re-measure before relying on a fact after a macOS update. Add a new one here: one
fact, with how it was measured.

## Engines

- **Blood's `bsqlite` reads the index correctly** (same counts and newest row as the system
  SQLite, on a snapshot copy) but is slow on it: newest 50 with three joins took 141 ms cold
  and 48 ms warm; `count(*)` on messages 160 ms. It has no full-text search. Spike:
  `experiments/bsqlite-spike`. It was never pointed at the live file.
- **The system SQLite has FTS5** with the trigram tokenizer (substring search), version 3.54.

## Finding the right message

- **Order matters more than the engine.** SQLite with every word required and newest first finds
  20% of the labelled questions in the first 10; the same index with any word, best first, 52%.
- **Asking in several ways is worth more than a small language model.** An agent's phrasings
  took the ranked index from 63% to 82%; `multilingual-e5-small` took it to 64%.
- **The usual length penalty hides long mail.** An exact word in a 58 KB message came after 500
  others until a share of its worth was made independent of length.

## Other servers (their numbers, 73,000 messages, M4 Max)

List or fetch through Mail's index: 1 to 5 ms. Single message from its file: 1 to 3 ms.
Subject search: 3 to 12 ms. Full body search: 28 ms (imdinu, FTS5). AppleScript servers time
out on body search. Only imdinu indexes every body; one project missed a third of all mail by
skipping partial files. Source: imdinu.github.io/apple-mail-mcp/benchmarks.

## Outside Mail (context, not used by this phase)

- Exchange Web Services, which Mail uses for Exchange accounts, is shut down by Microsoft on
  1 April 2027; Apple says a macOS 27 update moves Mail to Graph. The store for those accounts
  may be rebuilt then.
