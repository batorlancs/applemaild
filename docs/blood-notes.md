# Blood notes

What we learned the hard way. Add a line when something costs you more than ten minutes.

- Guides: `blood guide list`. The ones that matter here: `language`, `std`, `traps`,
  `ownership`, `effects`, `bytes`, `ffi`, `testing`, `concurrency`.
- Look a signature up instead of guessing: `blood show pkg.Type.fn --sig`, or
  `blood map --sig <pkg>`. Fetched packages are under `~/.cache/blood/v1/pkgs/`.
- New package: `blood new <dir> --name <name>` (add `--lib` for a library).
- Adding a dependency prints the capabilities it needs and changes nothing; run it again with
  `--caps A,B,C`, then `blood pkg lock`.
- Build: `blood build <pkg>.main -o out/<name>`. Tests go in `*_tests.blood`.
- No imports, no `as`, no `;`, no `/* */`. `let` is mutable. Parameters are read borrows
  unless `mut` or `move`, and the call site repeats the word. `.len()` is a call.
- Text from outside is bytes: collect in `std.bytes.Bytes`, then `to_str()?` or
  `std.text.from_utf8_lossy`. Slicing a `str` in the middle of a character traps.
- Integer conversions never trap, they wrap. Arithmetic overflow traps.
- `Vec.get`, `Map.get` clone. Use `get_view`, or index.
- Timing: `std.perf.now_ns()` needs no capability.
- `Bytes.push_byte` once per byte is slow, about 15 ns a byte in a release build. Find the
  end of the run and `push_bytes(d[a..b])` once: that alone made `htmltext` 4 times faster
  on real mail.
- A `const` is a `match` pattern only when it is one literal. A computed one is refused
  (`unsupported_pattern`): write the literal in the arm, with a comment.
- A `priv fn Type.method` is seen only in its own file, a `priv fn free()` in the whole
  package. Helpers shared by several `*_tests.blood` files must be free functions.
- A `.Path` dependency resolves only between members of one workspace ("declare both
  packages in a workspace at their common ancestor"). A program that uses `lib/*` needs it.
- `blood test` without `--release` can be far slower than any build: 400,000 named entities
  through `html.decode_entities_into` took 8.5 s there, 44 ms in a `--dev` build and 4 ms
  in release. A time limit in a test needs small input, and a timing needs `--release`.
- A character literal needs a typed slot: `b == '<'` works for `b: u8`, `"${'a'}"` does not.
- `std.bytes.Bytes.into_str_lossy(move b)` makes a `str` and cannot fail.
  `html.decode_entities_into(src, .Data, mut out)` takes bytes and leaves bad UTF-8 as it is.
- `blood lint` advice `unmarked_copy`: add `@derive(Copy)`, or list the type under `affine`
  in a `blood-lint.json` beside `package.blood`.
- `blood profile <pkg>.main --release --sample -- ARGS` names the hot functions. Leave file
  writes out of the run or `fcntl` is all it shows.
- In the agent shell `ls` is `eza`, and it hung in a new package folder. Use `/bin/ls`.
- `.Some(x)` with no expected type is refused (`dot_call`): give the `let` a type and write
  `Option.Some(x)` in the first branch of an `if`.
- `std.sys.Fs.list` gives `DirEntry { name, kind }`, not names. `str.find` raises `NotFound`:
  `s.find("-") ?? s.len()`.
- Wall-clock time is `std.time.wall_ns()` and needs `std.sys.Clock`; a `Stat` has `modified.ns`.
- Arithmetic that is meant to wrap (a hash) needs `@overflow(wrap)` on the function.
- A capability a function needs must be on every caller up to the `layer` header
  (`needs { ... }`), or the check names the first function that lacks it.
- `Process.run` waits for the child. To start something and not wait, run
  `/bin/sh -c '"$@" >/dev/null 2>&1 &' sh prog args` (see `lib/mailapp/ask.blood`).
- A linear or big value built for a `Shared` can be changed first: build it in a `let`, call
  its methods, then `Shared.new_mutex(move it)`.
- A workspace member is a real folder inside the workspace: `../x` and a symbolic link are
  refused, and `src` in `package.blood` cannot leave its package. A package outside the root
  workspace that needs a library copies it in and has its own `workspace.blood`
  (`experiments/mime-scan/run`).
- In a workspace `blood check` and `blood test` cover every member, so another package's
  error shows up in yours. One package: `blood check .` inside it, or `blood test lib/mime`.
- A call that returns a value cannot be the last expression of a block that returns nothing
  (`out.push_scalar(c)` returns a count): write `let _ = out.push_scalar(c)`.
- Field shorthand moves: `Part { charset }` with a read parameter `charset: str` is refused
  (`moved_read_param`). Write `charset: charset.clone()`.
- There is no random source for tests. `test "x" (seed: u64)` runs seeds 0 to 7 and
  `blood test --seeds 0:3000 -k x` many more; make the bytes with xorshift (shifts and xor do
  not trap). `dbg(x)` in a test shows with `--show-output`.
- `std.bytes.find(d, from, to, needle)` returns `to` when there is no match, and is fast
  enough (SIMD) to split multiparts at over 6 GB a second. A table is a plain
  `priv const T: [u16; 3712] = [...]`.
- `par_map` cannot run inside an `http.App` handler. `blood check` accepts it; the release build
  refuses it (`worker_violation`). A `fork` beside `serve_with` may use it.
- A worker beside the server: `scope { fork { work() }; serve(); ... }`. The fork's `Task` is
  linear (`Task.cancel(move t)`), a `CancelToken` cannot leave the scope, so tell the worker to
  stop with a flag in the shared struct. An `extern service` it uses must be `shareable`.
- Return a view of a parameter with `-> [u8] from { x }` and `x.blob[a..end]`.
- There is no `f32.total_cmp` and no `extend_from_slice`: sort `u64` keys made of
  `score.to_bits()` and the number, and push in a loop.
- `blood build` that is refused leaves the old program in place: read its last line before
  measuring anything.
- An `http.App` becomes a server with streams by wrapping it in an `http.Exchange` layer that
  hands everything else to `http.App.handle` (`server/live.blood`). `http.serve_exchange` also
  needs `http.WorkerLane.None` and `http.PipeLane.None` provided. The library's source is in
  `~/.cache/blood/v1/pkgs/`.
- `u64` subtraction traps below zero, in release builds too. Compare a time only with one taken
  before it: use the tick's own `now` for everything inside a tick.
