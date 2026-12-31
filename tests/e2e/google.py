"""The ping from Google (`server/google.blood`), against a pretend Google on this Mac.

Nothing here talks to the real one, and Mail is never told anything: `checks` in /v1/health
counts how often it would have been. Without `--part` all parts run beside each other.
"""
import argparse, base64, hashlib, http.server, json, os, re, shutil, stat, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(__file__))
from client import Server, Checks, free_port, run_parts

p = argparse.ArgumentParser()
p.add_argument("--binary", default="out/applemaild"); p.add_argument("--fixtures", default="tests/fixtures/out"); p.add_argument("--port", default="0")
p.add_argument("--part", default="")
a = p.parse_args()
PARTS = ("allow", "new_mail", "many", "errors", "busy")
if not a.part: run_parts(__file__, PARTS, [f"--{k}={v}" for k, v in vars(a).items() if k != "part"])
work = tempfile.mkdtemp(prefix="applemaild-google-"); root = os.path.join(work, "mail"); data = os.path.join(work, "data"); shutil.copytree(a.fixtures, root)
SECRET, REFRESH = "SECRET-made-up", "REFRESH-made-up"
ADDRESS = next(x["user"] for x in json.load(open(root + "/expected.json"))["accounts"] if x["type"] == "gmail")


class G:
    """What the pretend Google holds, and what it was asked."""
    mails, log, mode, access, n, challenge = [], [], "ok", "ACCESS-0", 0, None


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    log_message = lambda *x: None

    def say(self, status, body):
        b = json.dumps(body).encode(); self.send_response(status); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}; G.log.append((self.path, form, time.time()))
        if self.path == "/revoke": return self.say(200, {})
        if G.mode == "revoked": return self.say(400, {"error": "invalid_grant"})
        if form.get("client_secret") != SECRET: return self.say(401, {"error": "invalid_client"})
        if form["grant_type"] == "authorization_code":
            proof = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
            if form["code"] != "CODE/+1" or proof != G.challenge: return self.say(400, {"error": "invalid_grant"})
        elif form["refresh_token"] != REFRESH: return self.say(400, {"error": "invalid_grant"})
        G.n += 1; G.access = f"ACCESS-{G.n}"
        self.say(200, {"access_token": G.access, "expires_in": 3599, "token_type": "Bearer", "scope": "x"} | ({"refresh_token": REFRESH} if form["grant_type"] == "authorization_code" else {}))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}; G.log.append((u.path, q, time.time()))
        if G.mode == "slow": time.sleep(5)
        if G.mode == "broken": return self.say(503, {"error": "busy"})
        if G.mode == "off": G.off = getattr(G, "off", 0) + 1; G.mode = "ok" if G.off >= 2 else "off"; return self.say(403, {"error": "not enabled"})
        if G.mode == "nonsense": return self.say(200, ["what"])
        if self.headers.get("Authorization") != f"Bearer {G.access}": return self.say(401, {"error": "bad token"})
        me = "/gmail/v1/users/me"
        if u.path == me + "/profile": return self.say(200, {"emailAddress": ADDRESS, "messagesTotal": 5, "historyId": str(1000 + len(G.mails))})
        if u.path == me + "/history":
            since = int(q["startHistoryId"]) - 1000
            if G.mode == "forgot": G.mode = "ok"; return self.say(404, {"error": "too old"})
            new = G.mails[max(since, 0):]
            return self.say(200, {"historyId": str(1000 + len(G.mails))} | ({"history": [{"messagesAdded": [{"message": {"id": m["id"]}}]} for m in new]} if new else {}))
        m = next((m for m in G.mails if u.path == f"{me}/messages/{m['id']}"), None)
        if not m: return self.say(404, {})
        self.say(200, {"internalDate": str(int(m["at"] * 1000)), "payload": {"headers": [{"name": "Message-Id", "value": m["message_id"]}]}})


google = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler); google.daemon_threads = True; threading.Thread(target=google.serve_forever, daemon=True).start()
BACK = free_port()
base = f"http://127.0.0.1:{google.server_port}"
FLAGS = ["--data", data, "--mail", os.path.join(root, "V10"), "--google-test", base, "--google-test-port", str(BACK)]
run = lambda *x: subprocess.run([a.binary, "google", *x, *FLAGS], capture_output=True, text=True, timeout=30)


def announce(message_id, id_=None):
    G.mails.append({"id": id_ or f"{len(G.mails) + 1:016x}", "message_id": message_id, "at": time.time()}); return time.time()


def seen():
    return (srv.get("/v1/health").get("google") or [{}])[0]


def until(what, limit=8.0):
    end = time.time() + limit
    while time.time() < end:
        if what(): return True
        time.sleep(0.05)
    return False


def add(message_id):
    subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "../fixtures/mutate.py"), "--root", root, "add", "--account", ADDRESS, "--message-id", message_id], check=True, capture_output=True)

kept = os.path.join(data, "google", ADDRESS)


def start():
    return Server(a.binary, a.port, mail_root=os.path.join(root, "V10"), accounts=os.path.join(root, "Accounts4.sqlite"), extra=["--data", data, "--google-test", base])


def allowed():
    """A server with the account allowed already; the part `allow` tests how that comes about."""
    global srv
    os.makedirs(os.path.dirname(kept), mode=0o700)
    json.dump({"address": ADDRESS, "client_id": "id.apps.example", "client_secret": SECRET, "refresh_token": REFRESH}, open(kept, "w"))
    srv = start()
    c.ok("the server asks by itself", until(lambda: seen().get("state") == "ok"), str(seen()))


def allow():
    """Allowing an account: the browser goes to Google and comes back with a code. And forgetting it."""
    global srv
    keys = os.path.join(work, "client.json"); json.dump({"installed": {"client_id": "id.apps.example", "project_id": "x", "client_secret": SECRET, "redirect_uris": ["http://localhost"]}}, open(keys, "w"))
    c.eq("allow: a wrong file is refused", run("allow", root + "/expected.json").returncode, 1)
    job = subprocess.Popen([a.binary, "google", "allow", keys, ADDRESS, *FLAGS], stderr=subprocess.PIPE, text=True); url = ""
    while not url.startswith("http"): url = job.stderr.readline().strip()
    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}; G.challenge = q["code_challenge"]
    c.eq("allow: only the permission for headers is asked", q["scope"], "https://www.googleapis.com/auth/gmail.metadata")
    c.eq("allow: with a proof", (q["code_challenge_method"], len(q["code_challenge"])), ("S256", 43))
    c.ok("allow: back to this Mac only", q["redirect_uri"].startswith("http://127.0.0.1:"))
    back = lambda **x: urllib.request.urlopen(q["redirect_uri"] + "?" + urllib.parse.urlencode(x), timeout=5).read().decode()
    until(lambda: subprocess.run(["nc", "-z", "127.0.0.1", str(BACK)], capture_output=True).returncode == 0)
    c.ok("allow: a page with another state is not believed", "not opened by" in back(state="guess", code="EVIL") and job.poll() is None)
    G.mode = "off"  # the user has not switched the Gmail API on yet
    c.ok("allow: the right one is", "Done" in back(state=q["state"], code="CODE/+1")); c.eq("allow: it succeeds", job.wait(20), 0)
    c.eq("allow: it waited for the Gmail API", G.off, 2)
    c.eq("allow: kept so that only the user can read it", (stat.S_IMODE(os.stat(kept).st_mode), stat.S_IMODE(os.stat(os.path.dirname(kept)).st_mode)), (0o600, 0o700))
    c.eq("allow: listed", run("list").stdout.split(), [ADDRESS])
    srv = start()
    c.ok("the server starts asking by itself", until(lambda: seen().get("state") == "ok"), str(seen()))
    G.log.clear(); c.eq("forget", run("forget", ADDRESS).returncode, 0); c.eq("forget: Google is told", [x[1]["token"] for x in G.log if x[0] == "/revoke"], [REFRESH])
    c.ok("forget: the file is gone and the asking ends", not os.path.exists(kept) and until(lambda: not srv.get("/v1/health").get("google"), 8)); c.ok("the server is still running", srv.alive())


def new_mail():
    """Mail is told once Gmail shows a new mail to Mail, and again until it has it."""
    allowed()
    G.log.clear(); time.sleep(7); asks = [x for x in G.log if x[0].endswith("/history")]
    c.ok("it asks every 3 s and nothing else", 2 <= len(asks) <= 3 and len(G.log) == len(asks), str([x[0] for x in G.log]))
    c.eq("it asks only for mail added to the inbox", (asks[0][1]["labelId"], asks[0][1]["historyTypes"]), ("INBOX", "messageAdded"))
    c.eq("no new mail: Mail is not told anything", (seen()["checks"], seen()["arrived"]), (0, 0))
    t = announce("<one@ping.example>"); c.ok("new mail: Mail is told", until(lambda: seen()["checks"] == 1)); took = time.time() - t
    c.ok("new mail: not before 3 s, when Mail would find nothing, and within 6.5 s", 2.8 < took < 6.5, f"{took:.1f} s")
    c.ok("new mail: told again when it did not come", until(lambda: seen()["checks"] == 2)); c.ok("new mail: 6 s later", 5.5 < time.time() - t - took < 7.5)
    add("<one@ping.example>"); c.ok("new mail: noticed when it is there", until(lambda: seen()["arrived"] == 1)); time.sleep(7)
    c.eq("new mail: then it is left alone", seen()["checks"], 2)


def many():
    """What costs no check, many mails at once, and a strange answer."""
    allowed()
    add("<two@ping.example>"); time.sleep(1.5); announce("<two@ping.example>")
    c.ok("a mail that Mail already has costs no check", until(lambda: seen()["arrived"] == 1) and seen()["checks"] == 0, str(seen()))
    for n in range(12): announce(f"<many{n}@ping.example>")
    c.ok("twelve at once: one check", until(lambda: seen()["checks"] == 1)); time.sleep(2); c.eq("twelve at once: still one", seen()["checks"], 1)
    for n in range(12): add(f"<many{n}@ping.example>")
    c.ok("twelve at once: all there", until(lambda: seen()["arrived"] >= 6), str(seen()))
    G.log.clear(); announce("<evil@ping.example>", "../../../revoke?x="); time.sleep(4)
    c.eq("a strange number from Google is never used in an address", [x[0] for x in G.log if not x[0].endswith("/history")], [])


def nothing_told():
    c.eq("nothing of this told Mail anything", seen()["checks"], 0)
    said = json.dumps(srv.get("/v1/health")) + open(srv.log.name).read()
    c.ok("no key is in the log or in an answer", not re.search("SECRET|REFRESH|ACCESS", said))
    c.ok("the server is still running", srv.alive())


def errors():
    """Google misbehaves: a key that ran out, a lost place, nonsense, a permission taken back."""
    allowed()
    G.access = "changed"; c.ok("an access key that ran out is renewed", until(lambda: any(x[0] == "/token" for x in G.log), 12) and until(lambda: seen()["state"] == "ok", 12), str(seen()))
    G.mode = "forgot"; c.ok("too long away: it starts from now", until(lambda: G.mode == "ok", 12) and until(lambda: seen()["state"] == "ok", 12), str(seen()))
    G.mode = "nonsense"; c.ok("nonsense is survived", until(lambda: seen()["state"] != "ok", 10), str(seen())); G.mode = "ok"; c.ok("and over when Google is well", until(lambda: seen()["state"] == "ok", 15), str(seen()))
    G.access, G.mode = "changed", "revoked"; c.ok("a permission taken back is told", until(lambda: seen()["state"] == "allow it again", 15), str(seen()))
    nothing_told()


def busy():
    """A Google that is busy, then slow."""
    allowed()
    G.mode = "broken"; until(lambda: seen()["state"] == "error 503", 10); G.log.clear(); time.sleep(9)
    c.ok("a busy Google is asked less often", len(G.log) <= 2, str(len(G.log))); c.eq("and the reason is told", seen()["state"], "error 503"); G.mode = "slow"
    until(lambda: any(x[0].endswith("/history") for x in G.log), 40); c.ok("a slow Google does not slow the server", srv.time("/v1/messages?limit=50") < 5.0); G.mode = "ok"
    c.ok("well again", until(lambda: seen()["state"] == "ok", 30), str(seen()))
    nothing_told()


c = Checks(); srv = None
try:
    {"allow": allow, "new_mail": new_mail, "many": many, "errors": errors, "busy": busy}[a.part]()
finally:
    if srv: srv.stop()
    shutil.rmtree(work, ignore_errors=True)
c.done(f"google {a.part}")
