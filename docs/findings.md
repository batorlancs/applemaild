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

Replies, forwards, names and files, measured the same day on the same account with builds of
the working tree that ran one variant of the send script each, sending to the account itself
and reading the result back over the API:

- **Mail's scripted `reply` and `forward` work without a window** (`opening window false`), in
  0.6 to 1.3 s. The mail that arrives has `In-Reply-To` and `References` of the message (a
  forward has `References` only), Mail's index marks the message answered or forwarded, and the
  two are one conversation in Mail's index within a minute.
- **The recipients Mail picks can be replaced.** `delete every to recipient` (and cc, bcc) of
  the unsent reply, then `make new to recipient`: the mail went to the new ones only, and
  `count of to recipients` afterwards is the number that was made.
- **Setting `content` of a reply or forward replaces all of Mail's text**, its quotation of the
  message and, for a forward, the message's attachments (a forward with Mail's content kept
  arrived with both files, one with `content` set with none). Text put before Mail's own
  (`content` read and set back with more in front) arrived as an empty body. A paragraph
  inserted at the start (`make new paragraph at beginning of content`) lost Mail's quotation
  as well. So the server writes the whole text and attaches the files itself.
- **Every way of giving text as `content` is a quotation** (a signature is not: further down), for a reply and a forward as for a new mail, and
  also for a paragraph made with `make new paragraph`: `> ` before every line of the plain part.
- **`sender` takes a name.** Set to the bare address, the mail's From has no name; set to
  `Full Name <address>` with the account's `full name`, it has it.
- **A recipient takes a name** (`{name:…, address:…}`), also one with a comma in it.
- **Files attach from applemaild's folder, with no wait.** `make new attachment with properties
  {file name:POSIX file …} at after last paragraph`, then `send` at once: both files arrived
  whole (21 and 3,000 bytes), also with an empty body. No `delay` was needed.
- **A file Mail cannot read is left out without an error.** A path that does not exist: the
  script ended well, the mail went out without the file, and `osascript` wrote
  `sandbox_extension_issue_file failed` to its error output, which shows that it is `osascript`
  that hands Mail the right to read each file. So the files are checked before Mail is asked.
  Counting `attachments of content` in the script did not help: it gave 0 for files that arrived.
- **A script that fails after Mail made the message leaves a draft.** Stopped on purpose after
  `make new outgoing message` or `reply`, the unsent message was in the account's Drafts
  mailbox within 30 s (a new message at once). `delete` of the unsent message kept a reply out
  of Drafts and did not remove a new message from it.
  So everything that can be checked is checked before the message is made.
- **A message sent without a window is saved to Drafts afterwards, about every second time.**
  Mails sent one after another to the account itself, with the Drafts mailbox counted over
  the API every 0.4 s for 12 to 30 s after each. Made with `visible:false` (or `opening window
  false`), 7 of 15 sends left one more message in Drafts, with files (3 of 3) and without (4
  of 12). It shows 1.5 to 7 s after the send was asked, which is after the script ended (0.6
  to 1 s); it has a Message-ID of its own and a date 4 s after the sent mail's, and on Gmail
  it is in Drafts and in All Mail. The mail itself went out once every time. Waiting 6 s
  before `send` (2 of 5), waiting 8 s after it (1 of 5) and `close … saving no` after it (3
  of 6) did not help. Made with `visible:true` (a reply with `opening window true`), where
  Mail shows the message in a window for the half second until it is sent, 0 of 10 sends left
  one. So the scripts open the window.
- **Mail puts a window on the screen for every scripted send, whatever the script says.**
  Counted with `CGWindowListCopyWindowInfo` (windows of Mail that are on screen, every 10 ms)
  during sends to the account itself: a new message with `visible:true` had a window of
  735 x 922 points on screen for 425 to 480 ms, and a reply made with `opening window false`
  had one of the same size for 500 ms, from when it was sent. Mail was not brought to the
  front (`isActive` stayed false). With Mail hidden (`NSRunningApplication.hide`) the window
  came to the screen all the same, and one window of Mail stayed there with Mail still called
  hidden. quiet-mail, the owner's earlier client, sends the same two ways. The window is there
  from when the message is made, not from when it is sent: with the script stopped right
  after its first command and the message thrown away 1.5 s later, a reply made with
  `opening window false` and a new message with `visible:true` each had a window on screen
  for those 1.6 s, and a new message with `visible:false` had one for 370 ms (five runs, 30
  December 2026). quiet-mail's own script (no window asked, text as a signature) had one
  for 1.7 s.
- **A Mail that was started hidden puts no window on the screen.** Mail started by
  `open -g -j -b com.apple.mail` (what `--keep-mail-running` does) and not opened by anyone
  since: two messages made and thrown away, then one new mail and one reply really sent to
  the account itself, with the same counter: 0 windows of Mail on screen at any time in all
  four, nothing left in Drafts, both mails arrived (30 December 2026). Each still cost its
  thread. The window seen before was with a Mail whose own window had been opened, also
  when that Mail was hidden afterwards.
- **A Mail that was opened and hidden again shows itself at the next scripted send.** After
  `NSRunningApplication.unhide()` and `hide()` on the Mail above, a new mail sent by script
  made Mail not hidden again with all its windows on the display (the largest fully visible
  for 130 ms, measured as the part of each window inside the display every 10 ms, until the
  window manager had moved them away). With Mail left opened, the window of each of three
  sends was visible for 40 to 100 ms before the window manager, which has a rule sending
  every window of Mail to another workspace, had moved it. So the state without any window
  comes only from starting Mail hidden, and is lost when Mail's window is shown once.
- **The Shortcuts action "Send Email" is the same scripting.** Read in ActionKit (macOS
  27.2.1, disassembled from the shared cache): `WFSendEmailAppKitHelper` makes a
  `MailOutgoingMessage` through ScriptingBridge, sets recipients, sender and content, and
  calls `send`; nothing else. So a shortcut gets the same window and costs the same thread.
  The one sender on the Mac that makes no compose window is `com.apple.MailServiceAgent`
  (`MSClient sendMessageWithModel:`), which Mail's Siri action `SendMail` calls; it asks for
  the entitlement `com.apple.private.mailservice.delivery`, which only Apple's programs
  have, and Mail.app is not among them. For a reply it takes the recipients from the
  original by itself. Whether `SendMail` works from a shortcut was not run.
- **A message made without a window is never let go**, as others found too
  (sweetrb/apple-mail-mcp, issue 312 and pull request 338, October 2026): it stays in Mail's
  `outgoing messages` until Mail quits, whatever is done to it (`close`, `delete`, made
  visible later), and is saved to Drafts again. A reply or a forward made without a window is
  let go. So: `visible:true` for a new message, `opening window false` for the other two;
  with these, 0 of 13 new mails and 0 of 12 replies and forwards left anything in Drafts
  (watched 12 to 45 s each).
- **Text given as a one-time signature is not turned into a quotation.** Three mails whose
  text was set with `make new signature` and `set message signature of` the message (as
  quiet-mail does), with no `content`, arrived with the text as written in the plain part, no
  `> `. In a reply made that way the text stood above Mail's own quotation of the message.
- **applemaild gives the text as such a signature, and it arrives as written.** The script
  makes the message without `content` (for a reply or a forward it sets `content` to "",
  which takes Mail's own quotation out), makes a signature with the text, sets it as the
  `message signature`, sends, and deletes the signature. Measured on mails to the account
  itself, the plain part read from Mail's file and compared with the draft line by line: a
  new mail (8 lines, with two spaces in a row, a tab and an indented line), a reply with
  the message quoted by applemaild (31 lines, the 20 quoted ones with one `> ` and none with
  two) and a new mail of 295 000 characters (4008 lines) were the same as the draft; the
  reply had its In-Reply-To. With no wait between setting the signature and `send` it was
  the same (3 of 3), so the script's wait of 1 s is margin only. `content` of the message
  stays empty with the signature set, so a script cannot see the text in the message: the
  script checks that the message has the signature, by name. No signature was left in Mail
  after any send (`count of signatures` 0). A file of the draft, attached to `content`,
  comes before the text: the plain part then starts with an empty line, a line with the one
  character U+FFFC and an empty line (31 December 2026, Mail hidden since its start).
- **Every message made by script costs Mail one thread for good, and at about 60 Mail answers
  no script any more.** `sample Mail 1` after a fresh start of Mail showed 0 threads of the
  queue `ComposeBackEnd_Scripting._workQueue`; after 3 scripted sends 3, after 2 replies more
  5, after 3 sends with a window 8, after 2 replies with a window 10; later the same day 5
sends cost 8 and 2 cost 4, so it is one or two a message. It is the same with no `content`
set at all and with the text given as a signature. Each waits in
  `-[EFFuture result:]` and never ends; marks and moves leave none. Before that start, at 61 of
  them (macOS gives one program 64 such threads), every script timed out: a send, a reply and
  also a plain `set flagged status`, with Mail running and idle (0 % CPU) and its main thread
  waiting for events as usual. After the next start of Mail it happened at 38 of them, about
  30 messages in an hour: the number is not fixed, and it is the threads Mail has in all that
  run out. Only starting Mail again frees them, and applemaild never does that. What the
  scripts then say was seen that second time, in the live test: the first job waited its 30 s
  and ended `unknown`, and every one after it ended `failed` after 8 s with error 1021
  (`askFirst`), a send among them; nothing was sent or changed. About the stuck threads
  nothing was found on the web (December 2026).
- **The thread is lost when the message is made, not when it is sent, and no script can
  avoid it.** Measured: the script stopped after its first command (`reply`, `make` with a
  window, `make` without one) and the message deleted left one stuck thread each time, the
  same as a full send; nine such threads were still there 40 minutes later. Why, read in the
  Mail program (build 3901.200.71.1.16, `otool` and Mail's own log): every new compose
  window, also one a person opens, tells Siri about the new draft
  (`donateCreateDraftIntentWithComposeBackEnd:`, behind the system feature flag
  `Mail/Linwood` and nothing else). That asks for the draft's text
  (`getMessageTextAndQuotedAttachmentsCIDsWithCompletion:`), which waits for the editor's
  answer with no time limit, and for a message made by script the answer never comes: in two
  samples the stuck threads were as many as the messages made (33 of 33, 9 of 9). Whether a
  window a person opens loses one too was not measured. With the flag turned off in
  `/Library/Preferences/FeatureFlags/Domain/Mail.plist` (`Linwood`, `Enabled` false, readable
  by all) and Mail started again, without a restart of the Mac, nothing changed: four
  messages made, four threads stuck at the same place.
- **With the feature flag `Mail/Linwood` off and the Mac restarted, no thread is lost.**
  `sudo defaults write /Library/Preferences/FeatureFlags/Domain/Mail.plist Linwood -dict
  Enabled -bool false`, `sudo chmod -R a+rX /Library/Preferences/FeatureFlags` (sudo makes
  the folder for root only), then a restart of the Mac; a restart of Mail alone is not
  enough. After it: six mails sent by script to the account itself (three new, two replies,
  one forward), and `sample Mail 1` showed 0 threads on the compose queue and 0 in
  `-[EFFuture result:]`, after each one and 30 s after the last (31 December 2026, macOS
  27.2.1, System Integrity Protection on). All six arrived, and with Mail hidden since its
  start none put a window on the screen. What else the flag turns off in Mail (it is the
  one for Siri and Shortcuts knowing about drafts) was not looked at. To undo: `sudo
  defaults delete /Library/Preferences/FeatureFlags/Domain/Mail.plist Linwood` and a restart.
- **The second time Mail stopped, its database was locked against itself.** In the sample
  of that Mail, eight threads waited for the one connection that may write, and the thread
  holding it (`IMAPPersistLabelChangesOperation`, writing Gmail labels that had changed)
  was waiting for it a second time. Scripts stopped because the main thread needs that
  connection to set a flag. 21 of 22 such label writes that hour had gone through; why this
  one did not is not known, nor whether the 51 blocked threads of that moment had a part in it.
- **A mail Mail has just sent is one row, then two, then one.** Asked every second after a
  send to the account itself: the mail showed under one id with the Sent label, a few seconds
  later also under a second id with the Sent and Inbox labels, and then the first was gone
  (404) and the second had its row. A client should take the id of a sent mail only once it
  has stopped changing; the live test waits until the list has been the same for 15 s.
- **Once, a message taken out of Gmail's Trash stayed in Trash as well.** After `move` from
  Trash to All Mail the message was in All Mail (and later in the inbox) and a row with the
  same Message-ID and size was still in Trash 10 minutes later, under another id of the API.
  Seen in one of seven restores that day; the other six left nothing in Trash.
- **`osascript` takes `--` as the end of its options.** With `-e SCRIPT -- arg…` the script
  gets the same `argv` as without (sends went through with it). Without the `--`, a value
  after the script that starts with `-` is an option: `-e…` would be one more line of script.
- **AppleScript words that cannot be variables in this script**: `kind` and `files` ("Can't set
  kind to …", error -10006). The script's own are `how` and nothing called `files`.
- **A mail Mail just sent can change its id once.** Seen once: the copy that showed first was
  gone a minute later and the mail was there under another id, with the Sent and Inbox labels.
  A test waits for both labels before it keeps an id.
