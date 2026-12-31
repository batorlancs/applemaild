# Sending through Mail.app

Measured on the owner's Mac (macOS 27.2, about 63,000 messages, 2 Gmail and 2 Exchange accounts) in
December 2026. Re-measure before relying on a fact after a macOS update. Add a new one here: one
fact, with how it was measured.

Measured on 30 December 2026 on a Gmail account kept for testing (18 messages), through a server
of the working tree, with `tests/e2e/writes_live.py` and by asking the API every 30 to 250 ms
after each change. macOS 27.2, Mail 16.0 (3901.200.71.1.16).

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
  made Mail not hidden again with all its windows on the display, and with Mail left opened
  each of three sends put its window there (measured as the part of each window inside the
  display, every 10 ms). So the state without any window comes only from starting Mail
  hidden, and is lost when Mail's window is shown once.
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
- **A mail Mail just sent can change its id once.** Seen once: the copy that showed first was
  gone a minute later and the mail was there under another id, with the Sent and Inbox labels.
  A test waits for both labels before it keeps an id.
