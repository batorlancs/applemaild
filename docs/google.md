# New Gmail at once

Gmail tells Mail of new mail 20 to 35 s late, and nothing in Mail or on the Mac changes that. A
check of the whole account finds the mail at once, but Mail then reads the state of every message
again (3.6 MB for 47,000 messages), so it cannot check all the time.

`server/google.blood` asks Google itself, every 3 s and in a few bytes: "was a mail added to the
inbox since change N?" Only when one was, Mail is told to check that one account. The mail still
comes from Mail. Without this set up everything works as before, only later.

Measured with the real Google on 2026-12-30: at Gmail 14:26:15, in Mail 14:26:19.8, on the server
14:26:20.1, text there 14:26:21.0.
Three accounts at the same moment, one check each: in Mail 3 s (47,000 messages), 4 s (3,600) and
6 s (18) after Gmail had the mail.

## Setting it up, once per account

Signed in to Google in the browser **as that Gmail account**:

1. Open <https://console.cloud.google.com/auth/overview/personal>. Make a project, any name. As
   application type choose **Desktop app**, accept the terms, **Continue**, **Download JSON**.
   Google shows the key only this once.
2. `applemaild google allow ~/Downloads/client_secret_....json name@gmail.com`, and **Allow** on
   the page that opens.
3. **Enable** on the next page that opens (the Gmail API of that project). The command waits five
   minutes for it. If that was too short, run it again with the same file.

The downloaded file can be deleted after that. `gcloud` cannot make this kind of key. A command
that leads through all of it was in the first commit and was taken out, to be its own thing later.

Personal mode is for one account: the one that made the project. Another account needs its own.
Its permission does not run out after 7 days, as one in "Testing" does.

`applemaild google list` shows the accounts, `applemaild google forget ADDRESS` ends it and gives
the permission back. `/v1/health` has a `google` list: `state` is `ok` or what is wrong, `arrived`
the mails that came this way, `checks` how often Mail was told today.

## What it can and cannot do

- The permission is `gmail.metadata`: labels and headers (subject, sender). Google gives no text
  and no attachment for it, and accepts no change. `tests/guard.sh` fails on any other.
- What Google gave is in `google/<address>` in applemaild's own folder, readable only by the user.
- It asks only googleapis.com, and nothing leaves the Mac but the question.

## Why it waits 3 s

For the first moment after a mail arrives, Gmail does not show it to Mail. Mail that looks too
early finds nothing, and in the one time measured it then had the mail only after 73 s. So Mail is
told 3 s after the arrival, and again every 6 s until the mail is in its index, five times at
most. After 400 checks of an account in a day (1.4 GB for 47,000 messages; Google allows 2.5) the
rest comes by Gmail's own late notice.
