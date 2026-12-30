#!/usr/bin/env python3
"""Checks lib/mime against Python's email package on a real Apple Mail store.

    ./out/mime-scan ROOT shapes | python3 -I compare.py ROOT

The scan writes one line for each .emlx file: the structure it found and sums (length and
Adler-32) of what it decoded. This parses the same files with Python, makes the same line and
counts where the two differ. It prints counts only: no subject, address, file name or text.
With --where FIELD it also prints, for each file that differs in FIELD ("all" for any), its
name (a row number), the lengths on both sides and for a structure the part numbers and types.
With --names A,B only those files are read.
"""
import binascii
import email
import email.header
import email.utils
import os
import re
import sys
import zlib
from datetime import timezone
from email import policy

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "lib", "mime", "tools"))
from gen_charsets import SETS  # noqa: E402  the single-byte charsets mime knows

CODEC = {name: codec for codec, names in SETS for name in names}
UTF8 = {"utf8", "unicode11utf8"}
SPACE = str.maketrans("", "", " \t\r\n")


def squeeze(name):
    return re.sub(r"[-_:. \"']", "", (name or "").lower())


def decode_text(data, charset):
    """The rules of mime.decode_text, written with Python's codecs."""
    key = squeeze(charset)
    if key in UTF8:
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        return data.decode("utf-8", "replace")
    if key in ("utf16", "utf16be", "ucs2", "utf16le"):
        if data[:2] == b"\xff\xfe":
            return data[2:].decode("utf-16-le", "replace")
        if data[:2] == b"\xfe\xff":
            return data[2:].decode("utf-16-be", "replace")
        return data.decode("utf-16-le" if key == "utf16le" else "utf-16-be", "replace")
    if key in CODEC:
        return data.decode(CODEC[key], "replace")
    body = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


def total(data):
    return f"{len(data)}:{zlib.adler32(data)}"


def text_total(text):
    return total(text.translate(SPACE).encode("utf-8", "replace"))


def raw_bytes(value):
    """A header value as the bytes it had in the file."""
    if value is None:
        return None
    if isinstance(value, email.header.Header):
        # Python gives this for a header with raw 8-bit bytes, and the bytes are gone.
        return b"\xff"
    return str(value).encode("ascii", "surrogateescape")


def decode_words(value):
    """Encoded words by Python's rules, charsets by mime's."""
    raw = raw_bytes(value)
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None  # raw 8-bit bytes: Python has no answer to compare with
    try:
        chunks = email.header.decode_header(text)
    except Exception:
        return None
    out = []
    for data, charset in chunks:
        if isinstance(data, str):
            out.append(data)
        else:
            out.append(decode_text(data, charset))
    return "".join(out)


def date_of(value):
    if value is None:
        return 0
    try:
        when = email.utils.parsedate_to_datetime(str(value))
    except Exception:
        return 0
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    try:
        return int(when.timestamp())
    except Exception:
        return 0


def id_of(value):
    if value is None:
        return ""
    text = raw_bytes(value).decode("utf-8", "replace")
    found = re.search(r"<([^>]*)", text)
    if found:
        return found.group(1).strip()
    words = text.split()
    return words[0] if words else ""


def addresses(values):
    out = []
    for value in values or []:
        raw = raw_bytes(value)
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            return None
        text = re.sub(r"\r?\n", "", text)
        out.extend(pair for pair in email.utils.getaddresses([text], strict=False) if pair != ("", ""))
    return out


def number_parts(msg, leaf, container, out):
    kind = msg.get_content_type()
    cut = msg.get("X-Apple-Content-Length") is not None
    payload = msg.get_payload()
    if kind.startswith("multipart/") and isinstance(payload, list) and msg.get_boundary() is not None:
        out.append((container, kind, cut, None))
        for index, child in enumerate(payload, 1):
            number = f"{container}.{index}" if container else str(index)
            number_parts(child, number, number, out)
        return
    if kind.startswith("multipart/") and msg.get_boundary():
        # No boundary line was found. mime keeps an empty multipart, or shows the text.
        if not (payload or "").strip() if isinstance(payload, str) else not payload:
            out.append((container, kind, cut, None))
        else:
            out.append((leaf, "text/plain", cut, msg))
        return
    out.append((leaf, kind, cut, msg))
    encoding = str(msg.get("Content-Transfer-Encoding", "")).strip().lower()
    if kind in ("message/rfc822", "message/global") and not cut and encoding in ("", "7bit", "8bit", "binary"):
        if isinstance(payload, list) and payload and has_content(msg):
            number_parts(payload[0], leaf + ".1", leaf, out)


def has_content(msg):
    inner = msg.get_payload()[0]
    return bool(inner.keys()) or bool(inner.get_payload())


def python_line(name, raw):
    msg = email.message_from_bytes(raw, policy=policy.compat32)
    fields = {}
    fields["date"] = str(date_of(msg.get("Date")))
    subject = msg.get("Subject")
    decoded = "" if subject is None else decode_words(subject)
    fields["subject"] = None if decoded is None else text_total(decoded)
    fields["message_id"] = text_total(id_of(msg.get("Message-ID")))
    senders = addresses(msg.get_all("From", [])[:1])
    if senders is None:
        fields["from_count"] = fields["from_address"] = fields["from_name"] = None
    else:
        fields["from_count"] = str(len(senders))
        fields["from_address"] = text_total(senders[0][1]) if senders else "-"
        name_text = decode_words(senders[0][0]) if senders else ""
        fields["from_name"] = (None if name_text is None else text_total(name_text)) if senders else "-"
    for key, header in (("to_count", "To"), ("cc_count", "Cc")):
        found = addresses(msg.get_all(header, []))
        fields[key] = None if found is None else str(len(found))
    parts = []
    number_parts(msg, "1", "", parts)
    return fields, parts


def strict_quoted_printable(part):
    """Quoted-printable as RFC 2045 has it: white space at the end of an encoded line was
    added on the way and is dropped. Python's decoder keeps it."""
    payload = part.get_payload()
    if not isinstance(payload, str):
        return b""
    raw = payload.encode("ascii", "surrogateescape")
    raw = re.sub(rb"[ \t]+(\r?\n)", rb"\1", raw)
    raw = re.sub(rb"[ \t]+\Z", b"", raw)
    return binascii.a2b_qp(raw)


def part_bytes(part):
    data = part.get_payload(decode=True)
    return b"" if data is None else data


# Python's parser needs many times a message's size in memory: one message of 4 GB is enough
# to stall a 16 GB machine. Files above this are counted and left out.
LARGEST = 20 * 1024 * 1024

FIELDS = ["date", "subject", "message_id", "from_count", "from_address", "from_name", "to_count", "cc_count"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    where = None
    if "--where" in sys.argv:
        where = sys.argv[sys.argv.index("--where") + 1]
        args = [a for a in args if a != where]
    only = None
    if "--names" in sys.argv:
        chosen = sys.argv[sys.argv.index("--names") + 1]
        args = [a for a in args if a != chosen]
        only = set(chosen.split(","))
    root = args[0] if args else os.path.expanduser("~/Library/Mail/V10")

    blood = {}
    for line in sys.stdin.buffer:
        cells = line.rstrip(b"\n").decode("utf-8", "replace").split("\t")
        blood[cells[0]] = cells
    counts = {}

    def count(key, name=None, note=""):
        counts[key] = counts.get(key, 0) + 1
        if where and name and (key.startswith(where) or where == "all"):
            print(f"{key}\t{name}\t{note}")

    for folder, _, names in os.walk(root):
        if os.path.basename(folder) != "Messages":
            continue
        for name in names:
            if not name.endswith(".emlx") or (only is not None and name not in only):
                continue
            path = os.path.join(folder, name)
            if os.path.getsize(path) > LARGEST:
                count("files too large for Python's parser, not compared")
                continue
            with open(path, "rb") as handle:
                data = handle.read()
            newline = data.find(b"\n")
            try:
                length = int(data[:newline].strip())
            except ValueError:
                count("files without a byte count line")
                continue
            raw = data[newline + 1:newline + 1 + length]
            cells = blood.get(name)
            if cells is None:
                count("files the scan did not report")
                continue
            count("files compared")
            fields, parts = python_line(name, raw)
            at = 1
            mine = {}
            mine["date"] = cells[1]
            mine["subject"] = cells[2]
            mine["message_id"] = cells[3]
            mine["from_count"] = cells[4]
            mine["from_address"] = cells[5]
            mine["from_name"] = cells[6]
            mine["to_count"] = cells[7]
            mine["cc_count"] = cells[8]
            for key in FIELDS:
                if fields[key] is None:
                    count(f"{key}: not compared (raw 8-bit header)")
                elif fields[key] == mine[key]:
                    count(f"{key}: same")
                else:
                    count(f"{key}: DIFFERENT", name, f"mime {mine[key]} python {fields[key]}")
            shown = [(cells[9], cells[10]), (cells[11], cells[12])]
            rest = cells[13:]
            theirs = [(rest[i], rest[i + 1]) for i in range(0, len(rest) - 1, 2)]
            ours = [(f"{number} {kind}{'!' if cut else ''}", part) for number, kind, cut, part in parts]
            if [a for a, _ in theirs] != [a for a, _ in ours]:
                count("structure: DIFFERENT", name, f"mime {[a for a, _ in theirs]} python {[a for a, _ in ours]}")
                continue
            count("structure: same")
            by_number = {}
            for (label, sums), (_, part) in zip(theirs, ours):
                if part is None or " message/" in label:
                    continue
                by_number.setdefault(label.split(" ")[0], part)
                data = part_bytes(part)
                encoding = str(part.get("Content-Transfer-Encoding", "")).strip().lower() or "none"
                if total(data) == sums:
                    count("part bodies: same")
                elif encoding == "quoted-printable" and total(strict_quoted_printable(part)) == sums:
                    count("part bodies: same once Python drops white space at line ends, as RFC 2045 says")
                else:
                    count(f"part bodies: DIFFERENT ({encoding})", name, f"{label} mime {sums.split(':')[0]} python {len(data)}")
            for label, (number, sums) in zip(("text", "html"), shown):
                if number == "-":
                    continue
                part = by_number.get(number)
                if part is None:
                    count(f"shown {label}: part not found", name)
                    continue
                charset = part.get_param("charset")
                if isinstance(charset, tuple):
                    charset = charset[2]
                text = decode_text(part_bytes(part), str(charset or "").split()[0] if charset else "")
                if text_total(text) == sums:
                    count(f"shown {label}: same")
                else:
                    count(f"shown {label}: DIFFERENT", name, f"mime {sums} python {text_total(text)} charset {charset}")
    for key in sorted(counts):
        print(f"{counts[key]:8d}  {key}")


if __name__ == "__main__":
    main()
