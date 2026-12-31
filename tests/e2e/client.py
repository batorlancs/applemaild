"""Starts applemaild for a test and talks to it. Standard library only."""
import http.client, json, os, signal, socket, statistics, subprocess, sys, tempfile, time, urllib.parse


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    def __init__(self, binary, port, mail_root=None, accounts=None, extra=()):
        """Port 0 takes a free one, so that tests can run beside each other."""
        self.port = int(port) or free_port()
        args = [binary, "--port", str(self.port)]
        if mail_root:
            args += ["--mail", mail_root]
        if accounts:
            args += ["--accounts", accounts]
        args += list(extra)
        folder = args[args.index("--data") + 1] if "--data" in args else os.path.expanduser("~/Library/Application Support/applemaild")
        self.token_file = os.path.join(folder, "token")
        self.token = None
        self.log = open(os.path.join(tempfile.gettempdir(), f"applemaild-test-{self.port}.log"), "w")
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT)
        self.conn = None
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"applemaild exited at start, see {self.log.name}")
            try:
                if self.get("/v1/health")["status"] == "ok":
                    return
            except OSError:
                self.conn = None
                time.sleep(0.05)
        self.stop()
        raise SystemExit("applemaild did not answer within 20 s")

    def raw(self, path, method="GET", body=None, headers=None):
        """(status, headers, bytes) over one kept-open connection, with the server's token."""
        if not self.token and os.path.exists(self.token_file):
            self.token = open(self.token_file).read().strip()
        headers = {"Authorization": f"Bearer {self.token}", **(headers or {})}
        headers = {k: v for k, v in headers.items() if v is not None}
        for attempt in (0, 1):
            try:
                if self.conn is None:
                    self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
                self.conn.request(method, path, body=body, headers=headers)
                r = self.conn.getresponse()
                return r.status, dict(r.getheaders()), r.read()
            except (http.client.HTTPException, OSError):
                self.conn = None
                if attempt:
                    raise

    def get(self, url, **params):
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        status, _, body = self.raw(url)
        data = json.loads(body) if body else {}
        if status != 200:
            raise HttpError(status, data)
        return data

    def status(self, path):
        return self.raw(path)[0]

    def time(self, path, runs=30, warm=5):
        """Median milliseconds of a GET, after warm-up runs."""
        for _ in range(warm):
            self.raw(path)
        took = []
        for _ in range(runs):
            a = time.perf_counter_ns()
            self.raw(path)
            took.append((time.perf_counter_ns() - a) / 1e6)
        return statistics.median(took)

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()


class EventStream:
    """An open `/v1/events` stream; `wait` gives the next event of one name, or None."""

    def __init__(self, port, tok):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.s.sendall(f"GET /v1/events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {tok}\r\nAccept: text/event-stream\r\n\r\n".encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            self.buf += self.s.recv(65536)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        self.status = int(head.split()[1])
        self.seen = []

    def read(self, limit):
        """Reads for up to `limit` seconds and keeps every event in `seen`."""
        end = time.time() + limit
        while True:
            text = self.buf.replace(b"\r\n", b"\n")
            while b"\n\n" in text:
                block, text = text.split(b"\n\n", 1)
                self.buf = text
                f = {}
                for line in block.decode().split("\n"):
                    if line.startswith(":"):
                        continue
                    k, _, v = line.partition(":")
                    f[k] = f.get(k, "") + v.removeprefix(" ")
                if "data" in f:
                    self.seen.append((f.get("event"), f.get("id"), json.loads(f["data"])))
            left = end - time.time()
            if left <= 0:
                return
            self.s.settimeout(left)
            try:
                d = self.s.recv(65536)
            except (TimeoutError, socket.timeout, OSError):
                return
            if not d:
                return
            self.buf += d

    def wait(self, name, wanted, limit=3.0):
        """The first event called `name` whose data fits `wanted`, within `limit` seconds."""
        end = time.time() + limit
        at = 0
        while True:
            while at < len(self.seen):
                event, _, d = self.seen[at]
                at += 1
                if event == name and all(d.get(k) == v for k, v in wanted.items()):
                    return d
            if time.time() >= end:
                return None
            self.read(0.2)

    def close(self):
        self.s.close()


class HttpError(Exception):
    def __init__(self, status, data):
        super().__init__(f"HTTP {status}: {data}")
        self.status, self.data = status, data


class Checks:
    """Counts passes and failures; a failure says what was expected, never mail content."""

    def __init__(self):
        self.passed, self.failed = 0, []

    def eq(self, name, got, want):
        if got == want:
            self.passed += 1
        else:
            self.failed.append(f"{name}: got {got!r}, want {want!r}")
            print(f"  FAIL {name}: got {got!r}, want {want!r}")

    def ok(self, name, condition, detail=""):
        if condition:
            self.passed += 1
        else:
            self.failed.append(f"{name} {detail}")
            print(f"  FAIL {name} {detail}")

    def done(self, title):
        print(f"{title}: {self.passed} passed, {len(self.failed)} failed")
        sys.exit(1 if self.failed else 0)


def run_parts(script, parts, args):
    """Runs the parts of a test beside each other, each a process with a server and a folder of
    its own, and ends with 1 when one failed. A part waits for real timers most of its time, so
    this takes as long as the slowest and not as long as all."""
    began = time.time()
    procs = [(n, subprocess.Popen([sys.executable, script, "--part", n, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)) for n in parts]
    failed = []
    for n, proc in procs:
        said = proc.communicate()[0]
        print(said, end="", flush=True)
        if proc.returncode: failed.append(n)
    print(f"{os.path.basename(script)}: {len(parts)} parts in {time.time() - began:.0f} s" + (f", FAILED: {', '.join(failed)} (one alone: --part {failed[0]})" if failed else ""))
    sys.exit(1 if failed else 0)


def all_pages(server, url, list_key, **params):
    """Every item of a paged list, following `next`."""
    items, before = [], None
    while True:
        page = server.get(url, before=before, **params)
        items += page[list_key]
        before = page.get("next")
        if not before:
            return items
