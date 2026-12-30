"""One adapter per server: how to start it, and which tool with which arguments does each
scenario. The harness (harness.py) does everything else.

A scenario an adapter does not list is reported as "not offered". Tool names and argument
names are checked against the server's own `tools/list` before anything is timed, so a
renamed tool shows up as an error and never as a fast no-op.

To add a server: write a class like the ones below and put it in SERVERS.
"""

import os
import re
import sqlite3
import time
from pathlib import Path

BENCH = Path(__file__).resolve().parent
COMPETITORS = BENCH / ".competitors"
MAIL_INDEX = Path.home() / "Library/Mail/V10/MailData/Envelope Index"

# Scenario names, in the order they run. "get" needs an id from "list".
SCENARIOS = ["cold_start", "accounts", "list", "get", "search_subject", "search_body"]
TITLES = {
    "cold_start": "Cold start (spawn to initialize)",
    "accounts": "List accounts",
    "list": "50 newest emails",
    "get": "One email by id, with body",
    "search_subject": "Search by subject",
    "search_body": "Search by body",
}

# Keys under which servers put their list of items, and their ids.
LIST_KEYS = ("emails", "messages", "results", "accounts", "items", "data", "matches")
ID_KEYS = ("id", "message_id", "email_id", "rowid")


def find_items(payload):
    """The list of items in a decoded answer, or None when there is none."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in LIST_KEYS:
            if isinstance(payload.get(key), list):
                return payload[key]
    return None


class Mcp:
    """A server that speaks MCP over stdio."""

    key = ""
    name = ""
    kind = "mcp"
    note = ""
    # Candidate commands, the first whose program exists is used.
    commands = []
    env = {}
    # What makes the server usable at all (a built index, say): a path that must exist.
    needs = None

    def command(self):
        for argv in self.commands:
            program = str(argv[0])
            if os.sep not in program or Path(program).exists():
                return [str(part) for part in argv]
        return None

    def version(self):
        file = COMPETITORS / self.key / "VERSION"
        return file.read_text().strip() if file.exists() else None

    def call(self, scenario, word, limit, ref):
        """(tool, arguments) for a scenario, or None when the server does not offer it.

        `ref` is what `reference()` returned for the first listed email.
        """
        return None

    def count(self, scenario, payload):
        """How many items an answer holds, or None when that cannot be told."""
        if scenario == "get":
            return 1 if payload else 0
        items = find_items(payload)
        return len(items) if items is not None else None

    def reference(self, payload):
        """What `call("get", ...)` needs to name the first email of a listing."""
        items = find_items(payload)
        if not items or not isinstance(items[0], dict):
            return None
        for key in ID_KEYS:
            if items[0].get(key) is not None:
                return {"id": items[0][key], "item": items[0]}
        return None

    def hidden_error(self, payload):
        """A failure dressed as a success, as a short reason without mail content."""
        if isinstance(payload, dict):
            if payload.get("success") is False or payload.get("ok") is False:
                return "payload says success is false"
            if payload.get("error"):
                return "payload has an error field"
            if payload.get("status") == "error":
                return "payload has status error"
        if isinstance(payload, str):
            head = re.sub(r"^\W+", "", payload[:200]).lower()
            if head.startswith(("error", "failed", "traceback", "exception")):
                return "text answer starts with an error word"
            if "execution error" in payload[:2000] or "Traceback (most recent" in payload:
                return "text answer holds a script error"
        return None


class Imdinu(Mcp):
    key = "imdinu"
    name = "imdinu/apple-mail-mcp"
    note = "Python. Own FTS5 index over every message body, built once by setup.sh."
    commands = [[COMPETITORS / "imdinu/.venv/bin/apple-mail-mcp", "serve", "--read-only"]]
    env = {"APPLE_MAIL_INDEX_PATH": str(COMPETITORS / "imdinu/index.db")}
    needs = COMPETITORS / "imdinu/index.db"

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "list_accounts", {}
        if scenario == "list":
            return "get_emails", {"limit": limit}
        if scenario == "get":
            return "get_email", {"message_id": ref["id"]}
        if scenario in ("search_subject", "search_body"):
            scope = "subject" if scenario == "search_subject" else "body"
            return "search", {"query": word, "scope": scope, "limit": limit}
        return None


class PatrickFreyer(Mcp):
    key = "patrickfreyer"
    name = "mcp-apple-mail (patrickfreyer)"
    note = "Python. Every call is an AppleScript round trip to Mail. Started with --read-only."
    commands = [
        [COMPETITORS / "patrickfreyer/.venv/bin/mcp-apple-mail", "--read-only"],
        # The owner's own setup: the same pinned version from uv's cache, never downloaded.
        ["uvx", "--offline", "mcp-apple-mail==3.3.0", "--read-only"],
    ]

    def version(self):
        return super().version() or "3.3.0 (uvx cache)"

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "list_accounts", {}
        if scenario == "list":
            # max_emails is per account, so this returns up to 50 for each account.
            return "list_inbox_emails", {"max_emails": limit, "output_format": "json"}
        if scenario == "get":
            item = ref["item"]
            arguments = {"message_id": str(ref["id"]), "output_format": "json"}
            for key in ("account", "mailbox"):
                if item.get(key):
                    arguments[key] = item[key]
            return "read_email", arguments
        if scenario in ("search_subject", "search_body"):
            field = "subject_keyword" if scenario == "search_subject" else "body_text"
            return "search_emails", {
                field: word,
                "mailbox": "All",
                "limit": limit,
                "output_format": "json",
            }
        return None


class BastianZim(Mcp):
    key = "bastianzim"
    name = "BastianZim/apple-mail-mcp"
    note = "Python. Reads Mail's index and the message files. Body search scans recent files."
    commands = [[COMPETITORS / "bastianzim/.venv/bin/python", "-m", "apple_mail_mcp.server"]]

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "list_accounts", {}
        if scenario == "list":
            return "search_emails", {"limit": limit}
        if scenario == "get":
            return "read_email", {"message_id": ref["id"]}
        if scenario == "search_subject":
            return "search_emails", {"subject": word, "limit": limit}
        if scenario == "search_body":
            return "search_emails", {"body": word, "limit": limit}
        return None


class Rusty(Mcp):
    key = "rusty"
    name = "rusty_apple_mail_mcp"
    note = "Rust. Reads Mail's index. No body search."
    commands = [[COMPETITORS / "rusty/src/target/release/rusty_apple_mail_mcp"]]

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "list_accounts", {"include_mailboxes": False}
        if scenario == "list":
            return "search_messages", {"limit": limit}
        if scenario == "get":
            return "get_message", {"message_id": str(ref["id"])}
        if scenario == "search_subject":
            return "search_messages", {"subject_query": word, "limit": limit}
        return None


class PlLyfx(Mcp):
    key = "pl-lyfx"
    name = "pl-lyfx/apple-mail-mcp"
    note = "Python, one file. Reads Mail's index. No listing, no fetch by id, no body search."
    commands = [
        [COMPETITORS / "pl-lyfx/.venv/bin/python", COMPETITORS / "pl-lyfx/src/apple_mail_mcp.py"]
    ]

    def call(self, scenario, word, limit, ref):
        if scenario == "accounts":
            return "mail_list_accounts", {}
        if scenario == "search_subject":
            return "mail_search_by_subject", {"subject_text": word}
        return None


class SqliteFloor:
    """Not a server: the same questions asked of Mail's index in this process, read-only,
    with the system SQLite. It shows what the index itself costs, with no protocol, no
    message file and no JSON around it. A server cannot be faster than this without a
    better index of its own.
    """

    key = "sqlite-floor"
    name = "SQLite floor (not a server)"
    kind = "floor"
    note = "Mail's index queried in-process, read-only. No protocol, no files."

    _rows = (
        "select m.rowid, s.subject, a.address, a.comment, m.date_received, m.read, "
        "m.flagged, mb.url from messages m "
        "join subjects s on s.rowid = m.subject "
        "left join addresses a on a.rowid = m.sender "
        "join mailboxes mb on mb.rowid = m.mailbox "
    )

    def version(self):
        return "SQLite " + sqlite3.sqlite_version

    def open(self):
        self.db = sqlite3.connect(f"file:{MAIL_INDEX}?mode=ro", uri=True)

    def close(self):
        self.db.close()

    def run(self, scenario, word, limit, ref):
        """(seconds, payload) or None when the index alone cannot answer."""
        if scenario == "accounts":
            sql, args = "select url from mailboxes", ()
        elif scenario == "list":
            sql, args = self._rows + "order by m.date_received desc limit ?", (limit,)
        elif scenario == "search_subject":
            sql = self._rows + "where s.subject like ? order by m.date_received desc limit ?"
            args = (f"%{word}%", limit)
        else:
            return None
        start = time.perf_counter()
        rows = self.db.execute(sql, args).fetchall()
        if scenario == "accounts":
            rows = sorted({url.split("/")[2] for (url,) in rows if url.count("/") >= 2})
        return time.perf_counter() - start, rows


# applemaild over HTTP. The routes are not final: change them here and nowhere else.
APPLEMAILD_ROUTES = {
    "accounts": "/v1/accounts",
    "list": "/v1/messages?limit={limit}",
    "get": "/v1/messages/{id}",
    "search_subject": "/v1/search?q={word}&in=subject",
    "search_body": "/v1/search?q={word}",
}
# Added to a search route for the one untimed call that asks for every match.
APPLEMAILD_LIMIT_PARAM = "&limit={limit}"
# A field that holds the number of all matches, when the answer has one.
APPLEMAILD_TOTAL_KEYS = ("total", "total_count", "count")


class Applemaild:
    key = "applemaild"
    name = "applemaild (HTTP)"
    kind = "http"
    note = "This project. Measured twice: a new connection per call, and one kept open."

    def path(self, scenario, word, limit, ref, every=False):
        template = APPLEMAILD_ROUTES.get(scenario)
        if template is None:
            return None
        if every and scenario.startswith("search"):
            template += APPLEMAILD_LIMIT_PARAM
        from urllib.parse import quote

        return template.format(
            limit=limit,
            word=quote(word or ""),
            id=quote(str(ref["id"]), safe="") if ref else "",
        )

    count = Mcp.count
    reference = Mcp.reference
    hidden_error = Mcp.hidden_error


SERVERS = [Imdinu(), BastianZim(), Rusty(), PlLyfx(), PatrickFreyer(), SqliteFloor()]
