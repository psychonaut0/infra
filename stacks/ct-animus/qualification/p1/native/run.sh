#!/usr/bin/env bash
# Native sign-in spike (Animus plan 2026-11-29 "Alkion native sign-in", task T1) on the
# isolated P1 harness. The instance, its blueprints, the install path, the explicit Apply,
# the drift check and the teardown are exactly ../redesign/run.sh, which this script calls
# and never edits. It adds only:
#
#   T4_STATE=/private/dir ./run.sh up|install|apply|seed|drift|down   # ../redesign/run.sh
#   T4_STATE=... ./run.sh seed-native users|sessions   # seed_native.py via the same `ak shell`
#   T4_STATE=... ./run.sh native SET [SET ...]         # native.py; capture, redaction and gate
#   T4_STATE=... ./run.sh probe                        # reserved for plan T4 (the Dart probe)
#   T4_STATE=... ./run.sh campaign                     # the recorded T1 sequence
#
# The mimic runs in a throwaway container on the harness's --internal network with the
# same flags as the redesign actor: no published port, no egress, no Docker socket, only
# read-only mounts. Raw captures, records, redacted captures and gate results go to
# $NATIVE_OUT (default $T4_STATE/native-results), 0700 directories and 0600 files.
set -euo pipefail
set +x
umask 077

HERE=$(cd "$(dirname "$0")" && pwd)
REDESIGN=$(cd "$HERE/../redesign" && pwd)/run.sh
STACK=$(cd "$HERE/../../.." && pwd)
REPO=$(git -C "$STACK" rev-parse --show-toplevel)
AUTH_IMAGE=${AUTH_IMAGE:-local/animus-auth:2026.8.5-class-isolation-307b0103af3d}
AUTH_IMAGE_ID=${AUTH_IMAGE_ID:-sha256:a662172cf4530a83982dfdea9ce5e41aebb66b9d7ade9e90cf22394e0724c38a}
STATE=${T4_STATE:?private state directory required}
[[ -d "$STATE" && ! -L "$STATE" && "$(stat -c %a "$STATE")" == 700 ]] || { echo "T4_STATE must be a private 0700 directory" >&2; exit 2; }
OUT=${NATIVE_OUT:-$STATE/native-results}

name() { cat "$STATE/nonce"; }

provenance() {
  # The redesign `up` receipt plus the exact native harness files of this run.
  python3 - "$REPO" "$STACK" "$1" <<'PY'
import hashlib, json, subprocess, sys
repo, stack, up = sys.argv[1:4]
git = lambda *args: subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout.strip()
digest = lambda path: hashlib.sha256(open(stack + "/" + path, "rb").read()).hexdigest()
native = {"native_py_sha256": "qualification/p1/native/native.py", "seed_native_sha256": "qualification/p1/native/seed_native.py",
          "redact_py_sha256": "qualification/p1/native/redact.py", "native_run_sha256": "qualification/p1/native/run.sh"}
print(json.dumps({**json.loads(up or "{}"), "native_commit": git("rev-parse", "HEAD"),
                  "native_tree_clean": git("status", "--porcelain", "--", stack) == "",
                  **{key: digest(path) for key, path in native.items()}}, sort_keys=True))
PY
}

seed_native() {
  docker exec -e T4_PHASE="$1" "$(name)-worker" ak shell -c "$(cat "$HERE/seed_native.py")" 2>/dev/null \
    | sed -n 's/^T4RESULT //p'
}

native() {
  [[ "$(docker image inspect --format '{{.Id}}' "$AUTH_IMAGE")" == "$AUTH_IMAGE_ID" ]] \
    || { echo "auth image identity mismatch" >&2; exit 2; }
  [[ -f "$STATE/native-users.json" ]] || { echo "run seed-native users first" >&2; exit 2; }
  install -d -m 0700 "$OUT"
  local tmp
  tmp=$(mktemp "$STATE/.native.XXXXXX")
  docker run --rm --network "$(name)" --user 1000:1000 --log-driver none --entrypoint python \
    -v "$HERE:/t4n:ro" -v "$STATE/native-users.json:/state/native-users.json:ro" "$AUTH_IMAGE" -I /t4n/native.py "$@" \
    | sed -n 's/^T4NATIVE //p' > "$tmp"
  python3 -I "$HERE/redact.py" split "$tmp" "$OUT"
  rm -f "$tmp"
}

case "${1:-}" in
  up)
    "$REDESIGN" up > "$STATE/.up.json" || { cat "$STATE/.up.json"; rm -f "$STATE/.up.json"; exit 1; }
    provenance "$(cat "$STATE/.up.json")"; rm -f "$STATE/.up.json" ;;
  install|apply|seed|drift) "$REDESIGN" "$@" ;;
  seed-native) seed_native "${2:?phase}" ;;
  native) shift; native "$@" ;;
  probe)
    echo '{"probe": "reserved for plan T4: the compiled Dart probe; not implemented in T1"}' >&2; exit 2 ;;
  campaign)
    steps="$OUT/steps"; install -d -m 0700 "$OUT" "$steps"
    "$0" up > "$steps/00-up.json"
    i=0
    # The deployed CT117 path, as in the redesign campaign: c693d82 discovered and given
    # the owner-commissioning context, then the forward file installed and applied.
    for step in "install base" "seed instance" "apply forward" "drift forward" "seed-native users"; do
      i=$((i + 1)); "$0" $step > "$steps/$(printf %02d $i)-${step// /-}.json"
    done
    # Over 300 s by waiting (the harness's own approach), in parallel with the rest.
    "$0" native notice-over-300s > "$steps/10-native-notice-over-300s.json" &
    slow=$!
    "$0" native happy wrong-password wrong-code notice-outside-group no-device inactive > "$steps/11-native-forward.json"
    wait "$slow"
    "$0" seed-native sessions > "$steps/12-native-sessions.json"
    # The rollback's first Prompt, then forward again with a drift PASS.
    "$0" apply rollback > "$steps/20-apply-rollback.json"
    "$0" drift rollback > "$steps/21-drift-rollback.json"
    "$0" native rollback-first-prompt > "$steps/22-native-rollback.json"
    "$0" apply forward > "$steps/23-apply-forward.json"
    "$0" drift forward > "$steps/24-drift-reforward.json"
    "$0" native reforward > "$steps/25-native-reforward.json"
    "$0" seed-native sessions > "$steps/26-native-sessions.json"
    python3 -I "$HERE/redact.py" summary "$OUT" > "$OUT/summary.json"
    cat "$OUT/summary.json"
    echo '{"campaign": "done"}' ;;
  down)
    n=$(cat "$STATE/nonce" 2>/dev/null || true)
    "$REDESIGN" down > /dev/null
    rm -f "$STATE/native-users.json"
    left=0
    if [[ -n "$n" ]]; then
      left=$(( $(docker ps -a --filter "name=^$n-" --format '{{.Names}}' | wc -l) + $(docker network ls --filter "name=^$n\$" --format '{{.Name}}' | wc -l) ))
    fi
    echo "{\"down\": true, \"native_users_removed\": $([[ -e "$STATE/native-users.json" ]] && echo false || echo true), \"harness_objects_left\": $left}" ;;
  *) echo "usage: T4_STATE=dir $0 up|install|apply|seed|drift|seed-native|native|probe|campaign|down" >&2; exit 2 ;;
esac
