#!/bin/bash
# Every test of the gate, side by side: about three minutes. Needs Docker, no root.
# Touches only containers and networks named after the prefix, in 10.233.0.0/16
# or the range whose first two numbers are given.
#   gate/check-all.sh [prefix] [first two numbers]
set -uo pipefail
cd "$(dirname "$0")" || exit 1
prefix=${1:-animus-check} net=${2:-10.233}
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT
own=(unshare --user --map-root-user --net)
declare -A jobs
start() { local name=$1; shift; "$@" > "$logs/$name" 2>&1 & jobs[$name]=$!; }
start gate python3 check-gate.py --prefix "$prefix-g" --range "$net.0.0/18"
start login python3 check-login.py --prefix "$prefix-l" --range "$net.64.0/18"
start names python3 check-names.py --prefix "$prefix-n" --range "$net.128.0/18"
start door env CHECK_PREFIX="$prefix-d" CHECK_RANGE="$net.200" "${own[@]}" python3 check-door.py
start rule "${own[@]}" python3 check-tunnel-rule.py
failed=0
for name in gate login names door rule; do
  if wait "${jobs[$name]}"; then echo "== $name: passed"; else echo "== $name: FAILED"; failed=1; fi
  cat "$logs/$name"
done
exit "$failed"
