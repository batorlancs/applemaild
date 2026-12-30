# Findings

Facts measured on the owner's Mac (macOS 27.2, about 63,000 messages, 2 Gmail and 2 Exchange
accounts) in December 2026. Each says how it was learned. Re-measure before relying on one
after a macOS update.

## Mail's store

- **Where.** `~/Library/Mail/V10/`. `MailData/Envelope Index` is a SQLite file in WAL mode
  (147 MB); each account is a folder named by its UUID; messages are
  `<mailbox>.mbox/<uuid>/Data/<d>/<d>/Messages/<rowid>.emlx` or `<rowid>.partial.emlx`.
  Reading needs Full Disk Access.
- **emlx.** First line: the byte count of the message. Then that many bytes of RFC 822. Then
  a plist with flags. Mail renames `N.partial.emlx` to `N.emlx` when the rest arrives.
- **Partial files are the majority** (36,917 of 63,183). In a 4,000 sample 99% hold their
  text. About 84% have nothing cut out (text and HTML parts only). About 16% have attachments
  cut out: the part keeps its headers, has no body, and carries `X-Apple-Content-Length`.
- **Cut-out attachments** live beside the message in `.../Attachments/<rowid>/<part>/<file>`,
  where `<part>` is the MIME part number, dotted when nested (`2`, `2.2`, `1.16`).
- **Missing attachments are a Gmail matter.** Exchange accounts: 0 missing of 3,022. Gmail:
  2,325 not on disk. Measured by looking for the Attachments folder of every marked message.
- **Mail downloads on demand.** AppleScript `save <mail attachment> in <file>` on an
  attachment whose `downloaded` is false made Mail fetch it (249 KB) and keep it in its store.
- **Gmail keeps one file per message** in `[Gmail].mbox/All Mail.mbox`; labels are rows in the
  `labels` table. Folder names are localized (`Összes levél`, `Piszkozatok`).
  Server count for All Mail equals files on disk (50,172), so Mail holds all of it.
- **Index tables that matter:** `messages` (rowid, mailbox, subject, sender, summary,
  date_received, date_sent, read, flagged, deleted, flags, size, conversation_id,
  global_message_id), `subjects`, `addresses` (address, comment = display name), `recipients`
  (message, address, type, position), `summaries`, `mailboxes` (url, counts), `labels`,
  `attachments` (message, attachment_id, name), `message_global_data` (message_id_header).
  Dates are Unix seconds. A mailbox url is `imap://<account uuid>/<percent-encoded path>` or
  `ews://<account uuid>/<path>`.
- **Account names** are not in the index. They are in `~/Library/Accounts/Accounts4.sqlite`
  (`ZACCOUNT`, `ZACCOUNTTYPE`), also read-only.
- **Mail renumbers a conversation** when it files a reply, and one Gmail message can have
  several rows. Ids given to clients must come from the Message-ID header, not from row numbers.

- **`Re:` is not in `subjects`.** `messages.subject_prefix` holds `Re: `, `Fwd: ` and the like;
  the subject a person sees is prefix + subject. Found by the invented-mail test.
- **The `attachments` table is not a count of attachments.** It has a row for a part Mail cut
  out, and usually none for an attachment inside a whole `.emlx` (7 of 10 sampled). An exact
  count needs the message parsed; the indexer keeps it in the store.
- **Mail's name for an attachment can differ from the message's.** One had 30 letters in its
  MIME header and 34 in AppleScript's `name of` (an extension added). Picking an attachment
  by name over AppleScript misses; saving all of a message's attachments does not.
- **A downloaded attachment lands in Mail's own store.** After `save` over AppleScript the file
  is in `Attachments/<rowid>/<part>/` and stays. Measured on Gmail: 3 s for 13 KB when Mail is
  idle, 29 s while other AppleScript clients kept Mail busy (Mail answers scripts one at a time).
- **Gmail folder roles are in `<account>/.mboxCache.plist`** (`IMAPMailboxAttributes`: 1024 All,
  4096 Drafts, 32768 Sent, 16384 Junk, 65536 Trash, 131072 Important, 8192 Starred). Not used
  yet: roles are read from folder names.

## applemaild on this mailbox (63,174 messages)

- **Loading the whole index into memory:** 65 ms warm, 80 to 160 ms while Mail writes, up to
  3.5 s cold on a busy machine. Raw scan of the `messages` rows alone: 11 ms.
- **Indexing every message** (4.2 GB of files, 10 cores): 14 s, peak memory 153 MB, no trap.
  Before the indexer was limited to the first 32 MB of a file, one 522 MB message took the
  peak to 1.4 GB.
  26,257 whole and 36,917 partial files; text from plain parts 48,176, from HTML 14,838, none
  160. Store: 480 MB (282 MB of text). A run with nothing to do: 0.3 s.
- **Mail writes its index often while it syncs** (every 1 to 2 s): reloads are spaced ten
  load-times apart.
- **Requests** (release build, one kept-open connection): 50 newest 0.11 ms; one message with
  text 0.12 ms; subject search 0.75 ms; search everywhere 1.1 to 1.9 ms; an MCP tool call
  costs the same as its route. A list entry is 485 bytes, a brief one 190.
- **What made search fast.** Subjects packed into one buffer and searched in one pass instead
  of one `contains` per subject: 1.3 to 0.75 ms. Snippets found with an ASCII case-insensitive
  search before falling back to folding the text: 50 snippets went from 3.2 ms to 0.3 ms.
- **AppleScript servers hold Mail up.** After an abandoned slow call from mcp-apple-mail, Mail
  answered other scripts slowly for 40 to 50 s. Do not benchmark while one runs.

## Freshness

- **Mail must be running to fetch.** Messages that reached the server between 12:22 and 21:33
  were written to disk seconds after Mail was opened at 22:59; the `maild` service had been up
  for 36 minutes and fetched nothing. Mail holds the IMAP and Exchange connections, `maild` none.
- **Change signal.** Mail writes `Envelope Index-wal` when anything changes. quiet-mail (the
  owner's earlier client) treated a check as done once the index was quiet for 2 seconds.
- **Starting Mail hidden** works with `open -g -j -b com.apple.mail`; `check for new mail`
  over AppleScript forces a fetch.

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

## Very large messages and cut-out sizes

- **Mail stores messages of several GB.** This mailbox has one of 4.2 GB and one of 0.5 GB,
  together more than half of all bytes. Nothing may read a message file without a limit: the
  indexer reads the first 32 MB, the server reads whole files up to 256 MB.
- **`X-Apple-Content-Length` is not the file size** of a cut-out part. It is the encoded
  length (base64 for 9,962 of 9,991 files here). `mime.cut_size` gives the file size to within
  2 bytes for 96% of them; the exact size is known only once the file is on disk.
- **Part numbers match Mail's folders.** Of 10,070 `Attachments/<rowid>/<number>` folders,
  9,991 are named after a cut-out part and 77 after a part still in the file; 2 look stale.
  Numbers of parts inside a forwarded message that Mail did not cut out are not proven on disk.
- **Checked against Python's `email`** on 63,182 real files (`experiments/mime-scan/compare.py`):
  structure, dates, ids and shown text are the same everywhere. It found three bugs, now
  fixed: a boundary written in pieces (`boundary*0=`), no empty line after the headers
  (Exchange calendar mail), and a nameless header line.
