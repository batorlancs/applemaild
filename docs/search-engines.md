# Search engines

`/v1/search` and `mail_search` answer from the **ranked index in Blood** (`in=best`, the
default). SQLite's full-text index answers the exact modes. This note says why, and what was
tried. The figures were measured on 30 December 2026 on an Apple M4.

## Does it find the mail

The right message is among the first 10 answers, in percent. `As typed` is the question as a
person types it; `agent` is the same question asked in several ways at once (4.2 on average),
written by a language model that saw no answers. 120 questions about 261 invented mails, hidden
among 63,171 real ones; and 200 questions made of words from real messages.

| Engine | As typed | Agent | Real mail | Median, as typed |
| --- | --- | --- | --- | --- |
| Phrase scan, the rule of mcp-apple-mail 3.3.0 | 8 | 25 | not comparable | 151 ms |
| Scan for all words | 31 | 48 | 60 | 213 ms |
| SQLite, all words, newest first (the default before) | 20 | 49 | 42 | 0.11 ms |
| SQLite, all words, best first | 28 | | | 0.14 ms |
| SQLite, any word, best first | 52 | 73 | 72 | 1.6 ms, slowest tenth 89 ms |
| Blood, whole words | 51 | | | 0.05 ms |
| Blood, and other forms | 58 | | | 0.12 ms |
| **Blood, and parts of words and typing mistakes (in use)** | **63** | **82** | **83** | **0.5 ms**, agent 1.9 ms |
| Language model alone (`multilingual-e5-small`) | 45 | | | |
| Blood and the language model | 64 | 81 | | |

By kind of question, the engine in use, as typed / agent: exact 100/100, sender 100/100, part
75/83, form 92/92, typo 100/100, synonym 0/50, meaning 8/25, other language 0/75, file 100/100,
long request 58/92.

Read them with care:

- 120 questions give about 9 points of doubt either way, and one kind has 12 questions, so one
  question there is 8 points.
- The scans are Python copies of a rule, not the servers themselves; their times are the copy's.
- The real-mail questions are words taken from the message, in no order, so a phrase search
  cannot find them and synonyms are not tested.
- Weights were chosen on the other half of the questions. The `test` half was run three times
  while the engine was finished, and nothing was chosen from it.

## How the ranked index works

`server/find.blood`. For each word, the messages that have it, each with a worth from 0 to 255
worked out when the index is built: subject 3, people and file names 2.5, text 1, quoted text
0.3, less in a long message, but 15% of a word's worth is for having it at all. A word of the
question may mean: itself, the same word in a loose spelling (0.95), another ending, a longer
word that holds it, or a word one or two slips away when mail hardly knows it. A list of the
words by each pair of letters makes that quick: only the words with the rarest pair are looked
at. That took an agent's question from 16 to 3 ms with the same
answers. The ways of asking are
scored apart; a message counts with its best way and a third of the others.

Index: 1.33 million words, 12 million entries, built in 0.8 s. The server takes about 560 MB of
memory with it, on this mailbox.

## What was left out, and why

- **The language model.** Alone it finds less than the word index, and it adds nothing to an
  agent that asks in several ways. It would also need every message computed first (about 13
  minutes here on the GPU). A larger model may do better; only this small one was tried.
- **A table of similar words** made from that model (`experiments/meaning/static.py`): 32% on
  the tuning half.
- **SQLite trigram index**: any 3 letters in a row, but 782 MB on disk and 52 s to build. The
  ranked index finds parts of words without it.
- **The first word index in Blood** (`server/wordindex.blood`): whole words, no order. Taken out
  of the program; commit `d474cfb` has it.

## Reproduce

```
just find                                                   on the invented mails alone
python3 bench/find/make_db.py SCRATCH/big.db --store STORE  hides them in real mail
python3 bench/find/run.py SCRATCH/big.db bench/find/queries.jsonl --split test [--rewritten bench/find/rewritten.jsonl]
python3 experiments/meaning/hybrid.py SCRATCH/big.db SCRATCH --split test
```

Results: `bench/find/results/`. The scratch database and vectors hold or come from real mail:
delete them afterwards.
