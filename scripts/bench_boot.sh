#!/bin/sh
# Bounded boot-time benchmark wrapper. Runs make run-serial and prints timing.
set -eu
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo_root"
start=$(date +%s)
make run-serial >/dev/null 2>&1 || true
end=$(date +%s)
elapsed=$((end - start))
printf 'boot elapsed: %ss\n' "$elapsed"
printf '{"elapsed_seconds": %s}\n' "$elapsed" > bench/last.json
