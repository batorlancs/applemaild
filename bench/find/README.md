# Finding mails: a labelled test set

Measures how well a search answers "I remember an email about X, find it".

- `corpus.jsonl`: 261 mails of one invented person with a private mailbox and two consulting jobs,
  in English, German and Hungarian. Ids follow the date.
- `queries.jsonl`: 240 queries, 24 for each of ten types. `relevant` lists every mail that counts
  as a right answer, `note` says why.
- `check.py`: validates both files and prints the counts. Run it after every change.

| Type | The query |
| --- | --- |
| `exact` | words that stand in the mail |
| `sender` | a person or company, and the topic |
| `part` | part of a longer word or number |
| `form` | another form or spelling of the words: plural, case, suffix, no accents, ae for ä, ss for ß |
| `typo` | one or two typing mistakes |
| `synonym` | same language, no word shared with the mail |
| `meaning` | what the mail is about or what happened, few words shared |
| `cross` | in another language than the mail |
| `file` | the name or kind of an attachment |
| `mixed` | a long request, 8 to 20 words, with useless words in it |

## How it was made

A language model wrote the mails, the queries and the labels, blind to the search engines: it saw
neither their code nor any real mail. All people and companies are invented, and all addresses are
in domains reserved for examples. Many mails have near twins on purpose (monthly bills, parcel
notices, an offer and its report, a booking and its change), so the obvious words also lead to a
wrong mail.

Labels were completed by going through the corpus again, with a list of the closest other mails by
words for each query. Nobody else has checked them. If an engine finds a mail that is a right answer
and is not listed, correct the label for all engines, not for one.

## Rules

- **Never tune on `test`.** Choose weights, thresholds, word lists and models on `dev`, and run
  `test` only to report a result. Do not read its misses to improve an engine.
- No mail is relevant in both splits, but both search the same corpus.
- Report each type on its own. With 12 queries per type and split, one query is 8 points, so small
  differences mean nothing.
