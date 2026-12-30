#!/usr/bin/env bash
# Installs the other Apple Mail servers the harness measures, each in its own folder
# under bench/.competitors/ (git-ignored). Safe to run again: it updates what is there.
#
#   bench/setup.sh              install everything, build imdinu's index when missing
#   bench/setup.sh rusty        install one
#   bench/setup.sh --no-index   skip the index build
#
# Nothing is installed outside bench/.competitors/. imdinu's index (a copy of every
# message body) is kept there too, through APPLE_MAIL_INDEX_PATH.

set -uo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$here/.competitors"
mkdir -p "$root"

build_index=1
only=()
for arg in "$@"; do
  case "$arg" in
    --no-index) build_index=0 ;;
    *) only+=("$arg") ;;
  esac
done

installed=()
failed=()

wanted() {
  [ ${#only[@]} -eq 0 ] && return 0
  local name
  for name in "${only[@]}"; do [ "$name" = "$1" ] && return 0; done
  return 1
}

# clone <url> <dir>: a shallow clone, or a fast-forward of the one that is there.
clone() {
  if [ -d "$2/.git" ]; then
    git -C "$2" pull --quiet --ff-only
  else
    git clone --quiet --depth 1 "$1" "$2"
  fi
}

git_version() {
  printf 'git:%s (%s)\n' "$(git -C "$1" rev-parse --short HEAD)" \
    "$(git -C "$1" log -1 --format=%cs)"
}

pip_version() {
  "$1/bin/python" -c "import importlib.metadata as m, sys; print(m.version(sys.argv[1]))" "$2"
}

install_imdinu() {
  local dir="$root/imdinu"
  mkdir -p "$dir"
  uv venv --quiet --python 3.12 "$dir/.venv" --allow-existing || return 1
  uv pip install --quiet --python "$dir/.venv/bin/python" --upgrade apple-mail-mcp || return 1
  pip_version "$dir/.venv" apple-mail-mcp > "$dir/VERSION"

  [ "$build_index" -eq 1 ] || return 0
  if [ -s "$dir/index.db" ]; then
    echo "  index is already built: $dir/index.db"
    return 0
  fi
  echo "  building the index (once, reads every message file)..."
  local start end
  start=$(date +%s)
  # Its output names mailboxes: keep only the lines with counts.
  APPLE_MAIL_INDEX_PATH="$dir/index.db" "$dir/.venv/bin/apple-mail-mcp" index 2>&1 \
    | grep -E 'Indexed|Database size|Mailboxes:|Error|denied' || true
  end=$(date +%s)
  [ -s "$dir/index.db" ] || return 1
  {
    echo "seconds=$((end - start))"
    echo "bytes=$(stat -f %z "$dir/index.db")"
    echo "built=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "$dir/index-build.txt"
  cat "$dir/index-build.txt" | sed 's/^/  /'
}

install_patrickfreyer() {
  local dir="$root/patrickfreyer"
  mkdir -p "$dir"
  uv venv --quiet --python 3.12 "$dir/.venv" --allow-existing || return 1
  uv pip install --quiet --python "$dir/.venv/bin/python" "mcp-apple-mail==3.3.0" || return 1
  pip_version "$dir/.venv" mcp-apple-mail > "$dir/VERSION"
}

install_bastianzim() {
  local dir="$root/bastianzim"
  mkdir -p "$dir"
  clone https://github.com/BastianZim/apple-mail-mcp.git "$dir/src" || return 1
  uv venv --quiet --python 3.12 "$dir/.venv" --allow-existing || return 1
  uv pip install --quiet --python "$dir/.venv/bin/python" "$dir/src" || return 1
  git_version "$dir/src" > "$dir/VERSION"
}

install_rusty() {
  local dir="$root/rusty"
  mkdir -p "$dir"
  command -v cargo > /dev/null || { echo "  cargo is missing"; return 1; }
  clone https://github.com/like-a-freedom/rusty_apple_mail_mcp.git "$dir/src" || return 1
  (cd "$dir/src" && cargo build --release --quiet) || return 1
  git_version "$dir/src" > "$dir/VERSION"
}

install_pl_lyfx() {
  local dir="$root/pl-lyfx"
  mkdir -p "$dir"
  clone https://github.com/pl-lyfx/apple-mail-mcp.git "$dir/src" || return 1
  uv venv --quiet --python 3.12 "$dir/.venv" --allow-existing || return 1
  uv pip install --quiet --python "$dir/.venv/bin/python" mcp || return 1
  git_version "$dir/src" > "$dir/VERSION"
}

run() {
  wanted "$1" || return 0
  echo "==> $1"
  if "$2"; then
    installed+=("$1")
    echo "  ok: $(cat "$root/$1/VERSION" 2> /dev/null)"
  else
    failed+=("$1")
    echo "  FAILED"
  fi
}

run imdinu install_imdinu
run patrickfreyer install_patrickfreyer
run bastianzim install_bastianzim
run rusty install_rusty
run pl-lyfx install_pl_lyfx

echo
echo "installed: ${installed[*]:-none}"
echo "failed:    ${failed[*]:-none}"
[ ${#failed[@]} -eq 0 ]
