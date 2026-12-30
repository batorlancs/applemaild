# mime-scan

Proof of `lib/mime` on the real Mail store. Reads only, prints counts and timings only.

```
./run                 # builds, parses every .emlx under ~/Library/Mail/V10, prints the counts
./out/mime-scan ~/Library/Mail/V10 shapes | python3 -I compare.py ~/Library/Mail/V10
```

- `main.blood`: the scan. Exit code 0 means no trap in any file; a trap is 101.
- `compare.py`: parses the same files with Python's `email` package and counts where the two
  differ (structure, headers, decoded bodies, by length and Adler-32). About five minutes.
  `--where all` names the files (row numbers) that differ.
- `run` copies `lib/mime` into `vendor/` first, and `workspace.blood` here names that copy:
  this package is not a member of the root workspace. As a member it would need neither.
