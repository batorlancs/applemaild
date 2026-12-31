# Marking and moving mail through Mail.app

Measured on the owner's Mac (macOS 27.2, about 63,000 messages, 2 Gmail and 2 Exchange accounts) in
December 2026. Re-measure before relying on a fact after a macOS update. Add a new one here: one
fact, with how it was measured.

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
- **A changing script needed no new permission** from the terminal that already had Automation
  permission for Mail from the attachment download.

Replies, forwards, names and files, measured the same day on the same account with builds of
the working tree that ran one variant of the send script each, sending to the account itself
and reading the result back over the API:

- **Once, a message taken out of Gmail's Trash stayed in Trash as well.** After `move` from
  Trash to All Mail the message was in All Mail (and later in the inbox) and a row with the
  same Message-ID and size was still in Trash 10 minutes later, under another id of the API.
  Seen in one of seven restores that day; the other six left nothing in Trash.
- **`osascript` takes `--` as the end of its options.** With `-e SCRIPT -- arg…` the script
  gets the same `argv` as without (sends went through with it). Without the `--`, a value
  after the script that starts with `-` is an option: `-e…` would be one more line of script.
- **AppleScript words that cannot be variables in this script**: `kind` and `files` ("Can't set
  kind to …", error -10006). The script's own are `how` and nothing called `files`.
