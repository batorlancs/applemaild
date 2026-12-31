# Feature map

What applemaild does, how to reach it, where it lives and what tests it. `just docs` fails when a
route or a tool is missing here, or a file named here is gone. Code is in `server/` and tests in
`tests/e2e/` unless a path says otherwise.

| Feature | Reached by | Code | Tests |
| --- | --- | --- | --- |
| Health and refresh | `GET /v1/health`, `POST /v1/refresh`, `mail_status` | `render.blood`, `state.blood` | `run.py`, `live.py` |
| Accounts and mailboxes | `GET /v1/accounts`, `GET /v1/mailboxes`, `mail_folders` | `snapshot.blood`, `render.blood` | `run.py` |
| Message lists, filters, pages | `GET /v1/messages`, `mail_list` | `api.blood`, `filter.blood` | `run.py` |
| One message, its text and files | `GET /v1/messages/{id}`, `GET /v1/messages/{id}/raw`, `GET /v1/messages/{id}/files/{part}`, `mail_read`, `mail_file` | `message.blood`, `paths.blood`, `lib/mime/lib.blood`, `lib/htmltext/lib.blood` | `run.py`, `lib/mime/parse_tests.blood`, `lib/htmltext/to_text_tests.blood` |
| Conversations | `GET /v1/conversations`, `GET /v1/conversations/{id}`, `GET /v1/messages/{id}/conversation`, `mail_conversation` | `api.blood`, `render.blood` | `run.py` |
| Search, best match | `GET /v1/search`, `mail_search` | `find.blood`, `findserve.blood` | `run.py`, `server/find_tests.blood`, `just find` |
| Search, exact (`in=`) | `GET /v1/search` | `search.blood`, `text.blood`, `store.blood` | `run.py`, `server/search_tests.blood` |
| Following Mail, changes | `GET /v1/changes`, `GET /v1/events` | `live.blood`, `state.blood`, `wal.blood` | `live.py`, `sync.py`, `server/live_tests.blood` |
| The indexer | `applemaild index` | `store.blood` | `sync.py`, `run.py` |
| Tokens and who may ask | every route, `applemaild token` | `door.blood`, `datadir.blood` | `writes.py`, `server/door_tests.blood` |
| Marks, Trash, moves | `POST /v1/actions`, `mail_action` | `actions.blood`, `jobs.blood`, `worker.blood`, `lib/mailapp/change.blood` | `writes.py`, `server/actions_tests.blood`, `server/jobs_tests.blood` |
| Jobs | `GET /v1/jobs/{id}`, `mail_job` | `jobs.blood`, `worker.blood` | `server/jobs_tests.blood`, `server/send_tests.blood` |
| Drafts | `GET /v1/drafts`, `POST /v1/drafts`, `GET /v1/drafts/{id}`, `PATCH /v1/drafts/{id}`, `DELETE /v1/drafts/{id}`, `mail_drafts`, `mail_draft`, `mail_draft_new`, `mail_draft_edit`, `mail_draft_delete` | `draftroutes.blood`, `drafts.blood`, `draftstore.blood` | `writes.py`, `server/drafts_tests.blood` |
| Replies and forwards | `POST /v1/drafts` with `kind` | `answers.blood`, `recipients.blood` | `writes.py`, `server/answers_tests.blood`, `server/recipients_tests.blood` |
| Files of a draft | `POST /v1/drafts/{id}/files`, `GET /v1/drafts/{id}/files/{file}`, `DELETE /v1/drafts/{id}/files/{file}` | `draftroutes.blood`, `datadir.blood` | `writes.py` |
| Sending | `POST /v1/drafts/{id}/send`, `mail_send_draft` | `draftroutes.blood`, `worker.blood`, `lib/mailapp/change.blood` | `writes.py`, `server/send_tests.blood`, `lib/mailapp/change_tests.blood`, `tests/e2e/writes_live.py` (by hand) |
| MCP | `POST /mcp`, `GET /mcp` | `mcp.blood` | `run.py`, `writes.py` |
| New Gmail within seconds | `applemaild google` | `google.blood`, `googleallow.blood` | `google.py` |
