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

## Changing mail through Mail.app

Measured on 30 December 2026 on a Gmail account kept for testing (18 messages), through a server
of the working tree, with `tests/e2e/writes_live.py` and by asking the API every 30 to 250 ms
after each change. macOS 27.2, Mail 16.0 (3901.200.71.1.16).

- **A mark is quick.** `set read status` or `set flagged status` over AppleScript takes 0.1 to
  0.25 s, and the change is in Mail's index, and so in the API, 0.3 to 0.7 s after the script
  ended. The message is never missing in between.
- **A move gives the message a new row.** Into Trash, out of Trash, and each move Mail makes up
  itself changed `messages.ROWID` (122050 to 122051 to 122052); a move from All Mail into the
  inbox did not. The id made from the Message-ID header stayed every time. A script that names
  the old row right after a move fails with -1719 (`Invalid index`), not -1728, and has changed
  nothing; the new row is in the index within a second.
- **Gmail: Mail's scripting adds a label and cannot take one off.** `move` from All Mail to INBOX
  lasted (watched 150 s and 240 s). `move` of the same message from INBOX to All Mail took the
  inbox label off in Mail's index at once, and the label was back after 2.3 s in one run and
  after 207 s in another: when Mail next heard from Gmail. `set mailbox of` for the same did
  nothing at all (watched 330 s). So archive cannot be done on Gmail this way.
- **Gmail: out of Trash, straight into the inbox does not last.** `move` from Trash to INBOX
  showed the message in the inbox, and after 36 s and 86 s in two runs of three it was in All
  Mail with no inbox label. Into Trash lasted (watched 150 s).
- **Gmail: a label put on a message fresh out of Trash is dropped.** Trash to All Mail, and 6 s
  later All Mail to INBOX: Mail said done both times, and its own `server_labels` table had the
  inbox label after 0.7 s and lost it after 47 s. The same with 180 s between the two moves
  kept the label (watched 300 s). Trash to All Mail itself lasted (watched 180 s). The server
  therefore refuses a move for 3 minutes after it took a message out of Trash (`too_soon`).
- **Mail keeps what it still has to tell the server in its index.** `local_message_actions`
  (`source_mailbox`, `destination_mailbox`, `action_type`: 6 a move, 4 a label change) with
  `action_messages` and `action_labels` hold a change from when the script asks until the server
  took it, 0.6 to 2.6 s here; `server_messages` and `server_labels` are what Mail last heard
  from the server. A move from All Mail to INBOX on Gmail is a label change there, not a move.
  Read with `sqlite3` on the index, read-only, every 50 ms during the moves.
- **What Mail shows first is its own guess.** After a move Mail writes what it expects to its
  index at once and corrects it when Gmail answers, between 2 s and 3.5 minutes later. A test
  of a move must watch for minutes, not seconds.
- **Sending takes Mail 0.5 to 2 s** (`make new outgoing message`, `send`). The copy was in Sent
  13 to 15 s later, and the same mail, sent to its own address, carried the inbox label after
  75 s without the ping from Google.
- **Mail turns scripted text into a quotation.** `content` of a new outgoing message arrives in
  `<blockquote type="cite">` inside a `div` of class `Apple-Mail-URLShareWrapperClass`, styled
  to look like plain text, and the plain-text part of the same mail has `> ` before every
  line. Four ways gave the same mail: `content` at creation or set afterwards, the message
  visible or not, and the hidden `html content`. Known since macOS 14 (Apple's developer forum,
  thread 738842); no way around it in AppleScript was found.
- **An unknown sender would go out from the default account.** Mail takes any text as `sender`.
  The send script therefore first looks for an account that is switched on and has the address
  (`email addresses of account`); with an address that no account has, it ended with its own
  error and no mail was made (checked: the account's message count did not move).
- **A changing script needed no new permission** from the terminal that already had Automation
  permission for Mail from the attachment download.
