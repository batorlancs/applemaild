# htmltext

The HTML of an email as plain text, for the search index, for previews and for agents that
read mail as text. Pure: bytes in, text out, no file access. One dependency, Blood's `html`
package, for character references.

```
namespace htmltext
pub fn to_text(html: [u8]) -> str                        // never fails, never traps
pub fn to_text_with(html: [u8], opts: Options) -> str    // Options { links: bool = true }
pub fn preview(text: str, max_chars: u64) -> str         // one line, at most max_chars characters
```

`htmltext.to_text_with(html, links: false)` leaves the link addresses out. Use it for the
search index: in real mail the addresses are 80% of the text.

**The input must be UTF-8.** Convert other charsets first (that is `lib/mime`'s job); a byte
that is not UTF-8 becomes U+FFFD.

## What the text looks like

| HTML | Text |
| --- | --- |
| `script`, `style`, `title`, comments, `<!--[if mso]>...<![endif]-->`, text in `head` | dropped |
| `div`, `table`, `tr`, `ul` and the other blocks, `br` | a new line |
| `p`, `h1` to `h6`, `hr`, `blockquote`, `pre` | a blank line before and after |
| `<p class="MsoNormal">` (Outlook) | a new line only, as Outlook shows it |
| `li` | `- item`, two spaces deeper per nested list |
| `td`, `th` | a tab between cells that have text |
| `blockquote` | `> ` before each line, once per level |
| `pre` | line feeds and spaces kept |
| `<a href="https://x/">text</a>` | `text <https://x/>`; only `text` when the text is the address, the address is not http(s) or the link has no text |
| `<img alt="text">` | `text` |
| `&amp;`, `&#233;`, `&#xE9;` | decoded |
| zero-width characters, soft hyphens, U+034F, braille blanks, direction marks, tag characters | removed |
| non-breaking and other Unicode spaces | a space; runs collapse |

Never more than one blank line, no space at the end of a line, nothing but text at both ends.
A line that holds only `&nbsp;` counts as an empty line, which is how Outlook and layout
tables make one.

A zero-width joiner stays after an emoji, and a joiner or non-joiner after an Arabic or Indic
letter, where they shape the text.

## Broken markup

The reader never looks back, so time is linear in the input whatever it holds.

- A `<` that is not followed by a letter, `/`, `!` or `?` is text.
- `>` inside a quoted attribute value does not end the tag.
- A quote that never closes: the value ends at the next space or `>`, and the tag also ends
  at the next `<`. A browser would swallow the rest of the message.
- Input cut in the middle of a tag, comment, `script` or `style`: the text before it is kept.
- Unclosed elements need no closing: every tag acts on its own.

## What it does not do

- Text in elements hidden with `display:none` is kept. That is the preview line of a
  newsletter, which is wanted, but also the copy a message carries for small screens.
- Numbered lists get `- `, not numbers. Empty table cells leave no tab.
- `<a>` and `<span>` that CSS shows as blocks are still inline: `<a>One</a><a>Two</a>` is
  `OneTwo`, as a browser's own text copy gives it.

## Files

`lib.blood` the reader and the output rules, `tags.blood` what each element does,
`chars.blood` UTF-8 and which characters are invisible. Tests: `to_text_tests.blood` (one
test per rule, invented HTML), `preview_tests.blood`, `fuzz_tests.blood` (random bytes, every
cut of random pages, and that the content of `script`, `style`, `title` and comments never
reaches the text).

```
blood check && blood test          # 46 tests
blood test --release               # the same at -O3: use this to trust a timing
blood test -k "the tape" --fuzz 30s
```

## Measured (30 December 2026, M-series Mac, release build)

1,000 HTML bodies taken at random from the real mailbox, 50.4 MB: all converted, no trap,
median 0.024 ms a message, worst 0.20 ms, 1.7 GB/s over the whole sample. 3,000 cut or
corrupted copies of them: no trap. An invented 1 MB newsletter: 1.4 ms. Against a simple
Python stripper, 952 of 1,000 have the same words; the rest differ by words whose letters are
styled in parts, which the stripper splits.
