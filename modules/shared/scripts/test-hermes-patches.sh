#!/usr/bin/env bash
# Exercise every state of hermes-patches/apply.py against throwaway clones of the Hermes checkout.
set -euo pipefail
here=$(cd "$(dirname "$0")/../config/hermes-patches" && pwd)
src=${HERMES_SOURCE:-$HOME/.hermes/hermes-agent}
work=$(mktemp -d); trap 'rm -r "$work"' EXIT
fail=0

run() {  # run <case> <expected-state> <setup-fn>
  local dir="$work/$1"
  git clone -q --no-checkout "$src" "$dir" && git -C "$dir" checkout -q "$(git -C "$src" rev-parse HEAD)"
  git -C "$dir" -c user.name=t -c user.email=t@t commit -q --allow-empty -m base
  ( cd "$dir" && "$3" )
  local out; out=$(HERMES_CHECKOUT="$dir" python3 "$here/apply.py" 2>/dev/null | tail -1)
  if [[ "$out" == *": $2"* ]]; then echo "ok   $1 -> $2"; else echo "FAIL $1: wanted $2, got: $out"; fail=1; fi
}
commit() { git -c user.name=t -c user.email=t@t commit -qam "$1"; }
noop() { :; }
already() { git apply "$here/voice-reopen-mic-per-recording.patch"; }
upstream_fixed() { git apply "$here/voice-reopen-mic-per-recording.patch"; commit fixed; }
upstream_changed() { sed -i '' '/The stream stays open for the lifetime of the recorder/d' tools/voice_mode.py; commit changed; }
conflicting() { sed -i '' 's/wav_path = self._stop_capture()/wav_path = self._capture_done()/' tools/voice_mode.py; commit conflict; }

run fresh applied_now noop
run already applied already
run upstream upstream_has_it upstream_fixed
run changed upstream_changed upstream_changed
run conflict conflict conflicting
exit $fail
