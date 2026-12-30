# When something is wrong

Start here when sending, actions or Mail itself misbehave. First run the check, then find the
symptom below. The measurements behind every line are in `docs/findings.md`.

```
just doctor        looks at the server, Mail, its stuck threads and the feature flag
```

It only looks: it runs no script in Mail, sends nothing and prints numbers only. `ok` lines are
fine, `note` lines explain a limit that is in force, `WRONG` lines need something done (exit 1).

## What an agent may and may not do here

- **Never quit or restart Mail**, and never set or remove the feature flag: both are the
  owner's to do. Say what `just doctor` shows and which command below the owner should run.
- Never test sending on any account but the one the owner named for it, in the same task.
- Counts, ids and timings only in what you print: no subjects, addresses or text of mail.

## Symptoms

| What is seen | What it is | What to do |
| --- | --- | --- |
| A job ends `failed` with "Mail does not answer scripts", or the first one ends `unknown` after 30 s; actions and file downloads fail the same way | Mail has run out of threads, or its database is locked. `just doctor` shows many stuck compose threads, or threads waiting for the database | The owner quits Mail and opens it again (`killall Mail`; with `--keep-mail-running` applemaild starts it again, hidden, within 30 s). Nothing was sent or changed by the failed jobs. Then see "The lost thread" |
| `just doctor` shows stuck compose threads growing by one per send | The lost thread: the feature flag is not off, or the Mac was not restarted since it was set, or the flag file is readable by root only | "The lost thread" below |
| A window of Mail flashes on screen at every send | Mail's own window has been opened since Mail started. `just doctor` says "Mail is not hidden" | The owner quits Mail and lets applemaild start it (`--keep-mail-running`), and does not open Mail's window. See "The window" |
| A job ends `failed` with "Mail is not running" | It is not running | Open Mail, or start applemaild with `--keep-mail-running` |
| The text of a sent mail has `> ` before every line in its plain part | The text went to Mail as `content`, which Mail sends as a quotation | It must go as the one-time signature (`SEND_MAIL` in `server/mailapp.blood`); `just guard` fails when it does not |
| A signature called "applemaild: the text of one mail" is in Mail's settings | A send was cut off between making and deleting it | Harmless: the next send deletes it, or delete it by hand |
| A mail just sent shows under one id, then two, then another one | Gmail files a sent mail twice for a moment | Take the id only when the list has stopped changing (15 s) |
| A copy of a sent mail is left in Mail's Drafts | A new message was made without a window (`visible:false`) | The script must make new messages with `visible:true`; `just guard` holds the script to its three allowed forms |
| A send fails with "the sender was not taken" or "the recipients are not the draft's" | Mail did not take the draft's sender or recipients; nothing was sent | Check the draft's `from` is an address of an account in Mail |

## The lost thread

Every message Mail makes for a script (a new mail, a reply, a forward, also one that is thrown
away unsent) can cost Mail one thread for good. Mail tells Siri about each new draft, that asks
the editor for the draft's text and waits with no time limit, and for a scripted message the
answer never comes. macOS gives a program 64 such threads, so after 30 to 60 messages Mail
answers no script at all. No change to the script avoids it: the thread is lost when the
message is made, not when it is sent.

What stops it is turning off the system feature flag behind that step. The owner runs:

```
sudo defaults write /Library/Preferences/FeatureFlags/Domain/Mail.plist Linwood -dict Enabled -bool false
sudo chmod -R a+rX /Library/Preferences/FeatureFlags
```

and **restarts the Mac**. A restart of Mail alone is not enough, and without the `chmod` the
folder is for root only and Mail cannot read it. Measured after that: six scripted sends, no
stuck thread (31 December 2026, macOS 27.2.1). A system update may undo it: `just doctor`
after an update tells.

To undo: `sudo defaults delete /Library/Preferences/FeatureFlags/Domain/Mail.plist Linwood`
and a restart. What else the flag turns off in Mail was not looked at; it is the one for Siri
and Shortcuts knowing about drafts.

To count the stuck threads by hand: `sample Mail 1` and count the threads whose queue is
`ComposeBackEnd_Scripting._workQueue` and that wait in `-[EFFuture result:]`.

## The window

Mail builds a real compose window for every scripted message, whatever the script asks for:
`visible:false`, `opening window false` and hiding Mail afterwards do not prevent it. The
Shortcuts action "Send Email" is the same scripting and shows the same window.

A Mail that applemaild started hidden (`--keep-mail-running`, `open -g -j`) and that nobody
has opened since puts no window on the screen: ten messages made, eight of them sent, none seen. So the client's user
should not need Mail's own window. Once it has been opened, a window is on screen for about
half a second at each send until Mail is quit and started hidden again. Hiding an opened Mail
does not bring that back: the next scripted send shows all of Mail's windows again.

On the owner's Mac the window manager (Spaceman) sends every window of Mail to workspace 9
(the rule for `com.apple.mail` in its `config.toml`, kept in the dotfiles), and the menu bar
(macbar, `Config.workspaceHiddenApps`) leaves Mail's windows out, so a workspace that holds
only Mail is not listed. That shortens the flash of an opened Mail, it does not remove it:
Spaceman moves a window after it has appeared, and the window of a send was visible on the
workspace in front for 40 to 130 ms (five sends, 31 December 2026). Only a Mail that was
started hidden shows nothing at all (0 ms, sixteen sends).

## The database lock

Once, Mail stopped with 51 blocked threads because its database was locked against itself
while it wrote Gmail label changes. Scripts then time out the same way as with the lost
thread, and Mail records no new mail on any account. `just doctor` shows it as threads waiting
for the database. Only quitting and opening Mail cures it; why it happened is not known.
