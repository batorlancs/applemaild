---
name: verify
description: See a change of applemaild work - start the real server on invented mail, ask it over HTTP or MCP, change the mail under it, and keep what it answered. Use after changing behaviour, before saying it works, and when looking into what a route or tool really does.
---

# Verify

Tests say that nothing known broke. This shows that the thing you changed does what was asked.

1. Find the feature in [features.md](features.md): its route or tool, its files, its tests.
2. Ask the server, with the steps a client would take:

   ```
   just try 'GET /v1/messages?limit=2' 'GET /v1/messages/{last.messages.0.id}'
   just try --scope actions 'POST /v1/drafts {"to":"a@b.example","subject":"x"}' 'GET /v1/drafts/{last.id}'
   just try 'MAIL add --subject Hello' 'EVENTS 2' 'MCP mail_search {"q":"Hello"}'
   ```

   `python3 tests/try.py --help` lists the kinds of step. It runs on a copy of the invented mail and
   can never reach the real mailbox, so its output may be shown.
3. Try what should be refused as well: a weaker `--scope`, a wrong `rev`, an id that is not there.
4. Add `--save NAME` to keep steps and answers in `out/evidence/NAME.md`, for the pull request.
5. What you had to look at by hand and no test covers becomes a test, in the file the map names.

On invented mail an action or a send ends at `not_real_mailbox`: Mail is never asked. What comes
after that is `server/send_tests.blood`, with a pretend Mail. Whether the real Mail does it is the
`live-test` skill, which only the user starts.
