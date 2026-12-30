#!/usr/bin/env python3
"""Validate corpus.jsonl and queries.jsonl. Exit code 1 and a list of offenders on failure."""
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
LANGS = ("en", "de", "hu")
TYPES = ("exact", "sender", "part", "form", "typo", "synonym", "meaning", "cross", "file", "mixed")
MAIL_KEYS = {"id", "lang", "from_name", "from_address", "to", "date", "subject", "body", "files", "kind"}
QUERY_KEYS = {"id", "type", "lang", "q", "relevant", "split", "note"}
KIND_WORDS = {
    "excel": ("xlsx", "xls", "csv"), "tabelle": ("xlsx", "xls", "csv"), "spreadsheet": ("xlsx", "xls", "csv"),
    "foto": ("jpg", "jpeg", "png"), "photo": ("jpg", "jpeg", "png"), "photos": ("jpg", "jpeg", "png", "zip"),
}

errors = []


def fail(where, what):
    errors.append(f"{where}: {what}")


def load(name):
    rows = []
    for number, line in enumerate((HERE / name).read_text(encoding="utf-8").splitlines(), 1):
        try:
            rows.append(json.loads(line))
        except ValueError as error:
            fail(f"{name}:{number}", f"not JSON ({error})")
    return rows


def fold(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def words(text, folded=True):
    text = fold(text) if folded else unicodedata.normalize("NFC", text.lower())
    return re.findall(r"[^\W_]+", text)


def mail_text(mail):
    return "\n".join([mail["from_name"], mail["from_address"], *mail["to"],
                      mail["subject"], mail["body"], *mail["files"]])


def distance(a, b):
    """Edit distance where swapping two neighbours counts as one."""
    rows = [list(range(len(b) + 1))]
    for i in range(1, len(a) + 1):
        row = [i]
        for j in range(1, len(b) + 1):
            best = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                best = min(best, rows[i - 2][j - 2] + 1)
            row.append(best)
        rows.append(row)
    return rows[-1][-1]


def stem(word):
    """Rough: umlauts written as ae/oe/ue become the bare vowel, then the first four letters."""
    return re.sub(r"([aou])e", r"\1", word)[:4]


def shared(query_words, mail_words):
    """Query words of 4+ letters that stand in the mail or share a 5-letter prefix with it."""
    whole = {w for w in mail_words if len(w) >= 4}
    prefixes = {w[:5] for w in mail_words if len(w) >= 5}
    return [w for w in query_words if len(w) >= 4 and (w in whole or (len(w) >= 5 and w[:5] in prefixes))]


def check_mail(mail):
    where = mail.get("id", "?")
    if set(mail) != MAIL_KEYS:
        return fail(where, f"wrong keys {sorted(set(mail) ^ MAIL_KEYS)}")
    if mail["lang"] not in LANGS:
        fail(where, f"lang {mail['lang']}")
    if not re.fullmatch(r"202[3-6]-\d\d-\d\dT\d\d:\d\d:\d\dZ", mail["date"]):
        fail(where, f"date {mail['date']}")
    if "@" not in mail["from_address"] or not mail["to"]:
        fail(where, "sender or recipient missing")
    text = mail_text(mail)
    for domain in re.findall(r"@([\w.-]+\w)", text) + re.findall(r"(?:https?://|www\.)([\w.-]+\w)", text):
        if not re.fullmatch(r"(.+\.)?example(\.(com|org|net))?", domain.lower()):
            fail(where, f"domain {domain} is not reserved for examples")
    return None


def check_query(query, mails, everything):
    where = f"{query['id']} {query['type']} \"{query['q']}\""
    kind = query["type"]
    asked = words(query["q"])
    found = [mails[i] for i in query["relevant"]]
    whole = [set(words(mail_text(m))) for m in found]

    if kind == "exact" and not any(set(asked) <= w for w in whole):
        fail(where, f"not in the mail: {sorted(set(asked) - whole[0])}")
    elif kind == "sender":
        if not any(set(asked) & set(words(m["from_name"] + " " + m["from_address"])) for m in found):
            fail(where, "no word of the query is in From")
    elif kind == "part":
        for w in asked:
            if any(w in mail_words for mail_words in whole):
                fail(where, f"{w} is a whole word of a relevant mail")
        if not any(all(any(w in x and w != x for x in mail_words) for w in asked) for mail_words in whole):
            fail(where, "not inside longer words of one relevant mail")
    elif kind == "form":
        literal = [set(words(mail_text(m), folded=False)) for m in found]
        for mail, mail_words in zip(found, literal):
            other = [w for w in words(query["q"], folded=False) if w not in mail_words]
            if not other:
                fail(where, f"every word stands in {mail['id']} as typed")
        stems = {stem(x) for mail_words in whole for x in mail_words}
        inside = " ".join(stem_text for mail_words in whole for stem_text in mail_words)
        for w in asked:
            if len(w) >= 4 and stem(w) not in stems and stem(w) not in inside:
                fail(where, f"{w} is no form of a word in the mail")
    elif kind == "typo":
        known = set().union(*whole)
        wrong = [w for w in asked if w not in known]
        if not wrong:
            fail(where, "no word with a mistake")
        for w in wrong:
            if w in everything:
                fail(where, f"{w} is a word elsewhere in the corpus")
            if min(distance(w, x) for x in known) > 2:
                fail(where, f"{w} is more than two mistakes away from any word of the mail")
    elif kind == "synonym":
        for mail, mail_words in zip(found, whole):
            for w in shared(asked, mail_words):
                fail(where, f"{w} is shared with {mail['id']}")
    elif kind == "meaning":
        for mail, mail_words in zip(found, whole):
            long_words = [w for w in asked if len(w) >= 4]
            hits = shared(asked, mail_words)
            if len(hits) * 2 > len(long_words):
                fail(where, f"over half of the words are in {mail['id']}: {hits}")
    elif kind == "cross":
        for mail in found:
            if mail["lang"] == query["lang"]:
                fail(where, f"{mail['id']} has the language of the query")
    elif kind == "file":
        for mail in found:
            names = fold(" ".join(mail["files"]))
            if not any(w in names or any(e in names for e in KIND_WORDS.get(w, ())) for w in asked if len(w) > 1):
                fail(where, f"no word fits an attachment of {mail['id']}")
    elif kind == "mixed" and not 8 <= len(query["q"].split()) <= 20:
        fail(where, "not 8 to 20 words")


def main():
    corpus, queries = load("corpus.jsonl"), load("queries.jsonl")
    for name, rows in (("corpus", corpus), ("queries", queries)):
        for key, count in Counter(r.get("id") for r in rows).items():
            if count > 1:
                fail(name, f"id {key} used {count} times")
    for text, count in Counter((q["q"], q["lang"]) for q in queries).items():
        if count > 1:
            fail("queries", f"{text} asked {count} times")
    for mail in corpus:
        check_mail(mail)

    mails = {m["id"]: m for m in corpus}
    everything = {w for m in corpus for w in words(mail_text(m))}
    for query in queries:
        if set(query) != QUERY_KEYS or query["type"] not in TYPES or query["lang"] not in LANGS \
                or query["split"] not in ("dev", "test") or not query["note"]:
            fail(query.get("id", "?"), "wrong keys or values")
        elif not 1 <= len(set(query["relevant"])) == len(query["relevant"]) <= 5:
            fail(query["id"], "relevant must hold 1 to 5 different mails")
        elif set(query["relevant"]) - set(mails):
            fail(query["id"], f"unknown mails {sorted(set(query['relevant']) - set(mails))}")
        else:
            check_query(query, mails, everything)

    print(f"{len(corpus)} mails:", dict(Counter(m["lang"] for m in corpus)))
    print(f"{len(queries)} queries:", dict(Counter(q["lang"] for q in queries)),
          dict(Counter(q["split"] for q in queries)))
    print(f"\n{'type':10}{'dev':>5}{'test':>5}   " + "".join(f"{lang + ' dev/test':>13}" for lang in LANGS))
    for kind in TYPES:
        count = Counter((q["split"], q["lang"]) for q in queries if q["type"] == kind)
        split = {s: sum(count[s, lang] for lang in LANGS) for s in ("dev", "test")}
        if abs(split["dev"] - split["test"]) > 1 or sum(split.values()) < 20:
            fail(kind, f"uneven or too few: {split}")
        cells = "".join(f"{str(count['dev', lang]) + '/' + str(count['test', lang]):>13}" for lang in LANGS)
        print(f"{kind:10}{split['dev']:5}{split['test']:5}   {cells}")
    used = {s: {i for q in queries if q["split"] == s for i in q["relevant"]} for s in ("dev", "test")}
    print(f"\nrelevant mails: {len(used['dev'])} dev, {len(used['test'])} test, "
          f"{len(used['dev'] & used['test'])} in both")

    if errors:
        print(f"\n{len(errors)} problems:")
        for error in errors:
            print(" ", error)
        return 1
    print("\nok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
