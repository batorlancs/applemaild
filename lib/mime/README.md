# mime

Reads mail (RFC 5322 and MIME) from bytes. Pure: no files, no services, no dependency but
`std`. Nothing in it fails or traps on any input; a broken message gives what could be read.

`parse` copies no body. It records where each part's body is in the source, and one part is
decoded when it is asked for.

## Interface

```
namespace mime

pub struct Addr { name: str, address: str }
pub struct Part {
    number: str        // IMAP part number = Apple Mail's Attachments/<rowid>/<number> folder
    kind: str          // "text/plain": lower case, no parameters
    charset: str       // lower case, "" when absent
    name: str          // file name, decoded (RFC 2047, RFC 2231 with continuations), "" when none
    content_id: str    // without < >
    disposition: str   // "attachment", "inline" or ""
    encoding: str      // transfer encoding, lower case, "" when absent
    body_from: u64     // the body in the source, still encoded
    body_to: u64
    cut_out: bool      // has X-Apple-Content-Length: Apple Mail took the body out
    cut_len: u64       // that header's value
    multipart: bool
    depth: u8
}
pub struct Message {
    subject: str, from: Vec<Addr>, to: Vec<Addr>, cc: Vec<Addr>, bcc: Vec<Addr>, reply_to: Vec<Addr>
    date: i64              // Unix seconds, 0 when unknown
    message_id: str        // without < >
    in_reply_to: str
    references: Vec<str>
    headers_to: u64        // where the body starts
    parts: Vec<Part>       // flat, depth first, multiparts and leaves
}

pub fn parse(src: [u8]) -> Message
pub fn header(src: [u8], m: Message, name: str) -> Option<str>          // unfolded and decoded
pub fn header_raw(src: [u8], m: Message, name: str) -> Option<Vec<u8>>  // unfolded only
pub fn body_bytes(src: [u8], p: Part) -> Vec<u8>   // base64 and quoted-printable decoded
pub fn body_len(src: [u8], p: Part) -> u64         // body_bytes(src, p).len() without making the bytes
pub fn cut_size(p: Part) -> u64                    // about the file size of a cut-out part, from cut_len
pub fn body_text(src: [u8], p: Part) -> str        // body_bytes, then the part's charset to UTF-8
pub fn text_part(m: Message) -> Option<u64>        // index of the text/plain to show
pub fn html_part(m: Message) -> Option<u64>        // index of the text/html to show
pub fn attachments(m: Message) -> Vec<u64>         // indices of the parts that are files
pub fn emlx_message(file: [u8]) -> Option<(u64, u64)>  // the message inside an .emlx file
pub fn decode_words(raw: [u8]) -> str              // RFC 2047 encoded words
pub fn parse_addresses(value: str) -> Vec<Addr>
pub fn parse_date(value: str) -> i64
pub fn decode_text(bytes: [u8], charset: str) -> str   // bytes in a charset to UTF-8
pub fn charset_known(charset: str) -> bool
pub fn text_fits(bytes: [u8], charset: str) -> bool    // every byte means something in it
```

`header_raw`, `body_len`, `cut_size`, `decode_text`, `charset_known` and `text_fits` were added to the
planned interface; nothing else differs from it.

## Things to know

- **Part numbers.** A message that is not multipart has one part, "1". The parts of a
  multipart are "1", "2", ..., and inside part 2 "2.1", "2.2". The outermost multipart itself
  has "". A forwarded message (`message/rfc822`) at "3" holds "3.1" when it is not multipart
  and "3.1", "3.2", ... when it is; its multipart is listed with the number "3" again, one
  level deeper. A forwarded message that was cut out, or that is base64, is one leaf.
- **Where the headers end.** At the empty line, or, when there is none, at the first line
  that is no header field (Exchange keeps calendar messages like that). Python's parser does
  the same.
- **A cut-out part** keeps its headers and has an empty body. Its file is at
  `Attachments/<rowid>/<number>/<name>` when Mail has downloaded it. `cut_len` is the length
  the body had in the message, still encoded (base64 for nearly all), not the size of the
  file: `cut_size` works the file size out of it.
- **Shown text.** `text_part` and `html_part` skip attachments, cut-out parts and whatever is
  inside a forwarded message, and prefer a part with a body and without a file name. A second
  unnamed text part (a mailing list footer) is neither the shown text nor an attachment.
- **`attachments`** lists every other leaf that has a file name, says "attachment", was cut out
  or is not `text/*`. Pictures used by the HTML are in it: they have a `content_id`.
- **`name` is what the sender wrote.** It may hold `/` or `..`. Clean it before it becomes a path.
- **Charsets.** UTF-8, US-ASCII, UTF-16 and 29 single-byte charsets (ISO-8859-x,
  windows-125x, KOI8, Mac Roman, three DOS code pages). ISO-8859-1 is read as windows-1252, as
  browsers do. Text in a charset that is not known (GB2312, Shift_JIS, ...), or in none, is
  taken as UTF-8 when it is valid UTF-8 and as windows-1252 when it is not. Bytes that mean
  nothing become U+FFFD. The tables are generated: `python3 tools/gen_charsets.py > charset_tables.blood`.
- **`parse_addresses` wants the undecoded value** (`header_raw`), because a decoded name may
  hold a comma. `Message.from`, `to`, `cc`, `bcc` and `reply_to` are already done that way.
  A comment beside a name stays with it ("Ada Example (Sales)"), as mail programs show it;
  in "ada@example.org (Ada Example)" the comment is the name. When a program has put name and
  address together into encoded words, the value is decoded first and split after.
- **Encoded words** are decoded also where the RFC would not: folded in the middle, with
  spaces inside, inside quotes. Python leaves those as they are.
- **Base64** goes on after padding in the middle of a body (some programs encode in pieces);
  Python stops there.
- **Quoted-printable** drops white space at the end of an encoded line, as RFC 2045 says
  (Python's decoder keeps it).
- **Not done:** `format=flowed`, uuencode, multi-byte charsets other than UTF-8 and UTF-16,
  a charset named only in the HTML's `<meta>`, S/MIME and PGP.

## Files

| File | What |
| --- | --- |
| `lib.blood` | the types, `parse`, splitting multiparts, which part is shown, `.emlx` |
| `fields.blood` | header fields, parameters, RFC 2231 |
| `codec.blood` | base64, quoted-printable, `body_bytes`, `body_text` |
| `charset.blood`, `charset_tables.blood` | charsets to UTF-8 |
| `words.blood` | RFC 2047 encoded words |
| `address.blood`, `date.blood` | address lists, the Date header |
| `bench.blood` | benchmarks |
| `*_tests.blood` | tests, on invented messages only |

## Test

```
blood check
blood test                                   # all tests; seeded ones run seeds 0 to 7
blood test --seeds 0:3000 -k "never traps"   # a longer fuzz run, about a minute
blood bench
```

On real mail: `experiments/mime-scan/run` parses every message of the Mail store and prints
counts and timings, and `experiments/mime-scan/compare.py` checks the result against Python's
`email` package. Both print counts only.
