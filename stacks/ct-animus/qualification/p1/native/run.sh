#!/usr/bin/env bash
# Native sign-in qualification (Animus plan 2026-11-29 "Alkion native sign-in", tasks T1
# and T4) on the isolated P1 harness. The instance, its blueprints, the install path, the
# explicit Apply, the drift check and the teardown are exactly ../redesign/run.sh, which
# this script calls and never edits. It adds only:
#
#   T4_STATE=/private/dir ./run.sh up|install|apply|seed|drift|down   # ../redesign/run.sh
#   T4_STATE=... ./run.sh seed-native users|sessions   # seed_native.py via the same `ak shell`
#   T4_STATE=... ./run.sh native SET [SET ...]         # native.py; capture, redaction and gate
#   T4_STATE=... ./run.sh parked SET COMMAND...        # SET parks on /signal/go around COMMAND
#   T4_STATE=... NATIVE_PROBE=/private/probe ./run.sh probe CASE   # the compiled Dart probe
#   T4_STATE=... NATIVE_PROBE=... ./run.sh campaign    # the recorded T4 sequence; "done" and 0
#                                                      # only when ../check-receipts.py agrees
#
# Every container runs on the harness's --internal network as uid 1000 with the actor's
# flags: no published port, no egress, no Docker socket, only read-only mounts. The probe
# connects through wire.py (alias wire-relay), which records the header names the server
# actually receives. Raw captures, records, redacted captures, gate results, probe and
# wire records go to $NATIVE_OUT (default $T4_STATE/native-results): 0700 directories,
# 0600 files. Credentials reach the probe only on its stdin, never in argv or a file.
set -euo pipefail
set +x
umask 077

HERE=$(cd "$(dirname "$0")" && pwd)
REDESIGN=$(cd "$HERE/../redesign" && pwd)/run.sh
STACK=$(cd "$HERE/../../.." && pwd)
REPO=$(git -C "$STACK" rev-parse --show-toplevel)
export AUTH_IMAGE=${AUTH_IMAGE:-local/animus-auth:2026.8.7-class-isolation-80cd4c66c08a}
STATE=${T4_STATE:?private state directory required}
[[ -d "$STATE" && ! -L "$STATE" && "$(stat -c %a "$STATE")" == 700 ]] || { echo "T4_STATE must be a private 0700 directory" >&2; exit 2; }
OUT=${NATIVE_OUT:-$STATE/native-results}
# The reviewed probe: Alkion ff9d4d86, `dart compile exe tool/animus_native_signin_probe.dart`.
PROBE_SHA256=${NATIVE_PROBE_SHA256:-f96e008681d6e3fd5b30874bb9145ea806a57458eea49a089df819466fe857ed}

name() { cat "$STATE/nonce"; }

check_image() {
  # ../redesign/run.sh checked the files of the image when it started the server from it.
  [[ "$(docker image inspect --format '{{.Id}}' "$AUTH_IMAGE")" == "$(docker inspect --format '{{.Image}}' "$(name)-server")" ]] \
    || { echo "auth image identity mismatch" >&2; exit 2; }
}

provenance() {
  # The redesign `up` receipt plus the exact native harness files of this run.
  python3 - "$REPO" "$STACK" "$1" <<'PY'
import hashlib, json, subprocess, sys
repo, stack, up = sys.argv[1:4]
git = lambda *args: subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout.strip()
digest = lambda path: hashlib.sha256(open(stack + "/" + path, "rb").read()).hexdigest()
base = "qualification/p1/native/"
native = {"native_py_sha256": "native.py", "seed_native_sha256": "seed_native.py", "redact_py_sha256": "redact.py",
          "native_run_sha256": "run.sh", "wire_py_sha256": "wire.py", "probe_py_sha256": "probe.py",
          "trace_file_sha256": "happy.trace.json", "native_expected_sha256": "../expected/native.json"}
print(json.dumps({**json.loads(up or "{}"), "native_commit": git("rev-parse", "HEAD"),
                  "native_tree_clean": git("status", "--porcelain", "--", stack) == "",
                  **{key: digest(base + path) for key, path in native.items()}}, sort_keys=True))
PY
}

seed_native() {
  docker exec -e T4_PHASE="$1" "$(name)-worker" ak shell -c "$(cat "$HERE/seed_native.py")" 2>/dev/null \
    | sed -n 's/^T4RESULT //p'
}

native() {
  check_image
  [[ -f "$STATE/native-users.json" ]] || { echo "run seed-native users first" >&2; exit 2; }
  install -d -m 0700 "$OUT"
  # Global, not local: the EXIT trap runs after this function has returned.
  native_tmp=$(mktemp "$STATE/.native.XXXXXX")
  trap 'rm -f "${native_tmp:-}"' EXIT  # also when split exits 1 (a gate finding)
  docker run --rm --network "$(name)" --user 1000:1000 --log-driver none --cap-drop ALL \
    --security-opt no-new-privileges --entrypoint python \
    -v "$HERE:/t4n:ro" -v "$STATE/native-users.json:/state/native-users.json:ro" -v "$STATE/signal:/signal:ro" \
    "$AUTH_IMAGE" -I /t4n/native.py "$@" \
    | sed -n 's/^T4NATIVE //p' > "$native_tmp"
  python3 -I "$HERE/redact.py" split "$native_tmp" "$OUT"
}

probe() {
  # The Dart probe (spec decision 2), behind the wire relay; one case per call.
  local pcase=$1 n relay digest
  local probe_bin=${NATIVE_PROBE:?NATIVE_PROBE: the compiled probe binary}
  check_image
  [[ -f "$probe_bin" && -f "$STATE/native-users.json" ]] || { echo "probe binary and native users required" >&2; exit 2; }
  digest=$(sha256sum < "$probe_bin" | cut -d' ' -f1)
  [[ "$digest" == "$PROBE_SHA256" ]] || { echo "probe binary sha256 mismatch" >&2; exit 2; }
  install -d -m 0700 "$OUT" "$OUT/probe"
  n=$(name)
  docker rm -f "$n-relay" >/dev/null 2>&1 || true
  docker run --rm --name "$n-relay" --network "$n" --network-alias wire-relay --user 1000:1000 --log-driver none \
    --cap-drop ALL --security-opt no-new-privileges --entrypoint python -v "$HERE:/t4n:ro" "$AUTH_IMAGE" -I /t4n/wire.py > "$OUT/probe/$pcase.wire.raw" &
  relay=$!
  for _ in $(seq 60); do grep -q '"ready": true' "$OUT/probe/$pcase.wire.raw" 2>/dev/null && break; sleep 1; done
  python3 -I "$HERE/probe.py" input "$pcase" "$STATE/native-users.json" \
    | docker run --rm -i --network "$n" --user 1000:1000 --log-driver none --cap-drop ALL \
        --security-opt no-new-privileges --entrypoint /probe \
        -v "$probe_bin:/probe:ro" "$AUTH_IMAGE" \
    | sed -n 's/^ALKIONPROBE //p' > "$OUT/probe/$pcase.probe.json" || true
  sleep 1
  docker rm -f "$n-relay" >/dev/null 2>&1 || true
  wait "$relay" 2>/dev/null || true
  python3 -I "$HERE/probe.py" summary "$pcase" "$OUT/probe" "$digest" "$HERE/happy.trace.json"
}

must() {
  # A step the rest of the campaign builds on: without its result, stop here.
  grep -qF -- "$2" "$1" || { echo "{\"campaign\": \"stopped: $(basename "$1")\"}"; exit 1; }
}

case "${1:-}" in
  up)
    "$REDESIGN" up > "$STATE/.up.json" || { cat "$STATE/.up.json"; rm -f "$STATE/.up.json"; exit 1; }
    provenance "$(cat "$STATE/.up.json")"; rm -f "$STATE/.up.json" ;;
  install|apply|seed|drift) "$REDESIGN" "$@" ;;
  seed-native) seed_native "${2:?phase}" ;;
  native) shift; native "$@" ;;
  probe) probe "${2:?case: happy|wrong-password|rollback}" ;;
  parked)
    # One native set parks after an accepted answer until /signal/go exists; meanwhile
    # one command runs (a deactivation through ../redesign/run.sh seed).
    set_name=${2:?set}; shift 2
    rm -f "$STATE/signal/go"
    "$0" native "$set_name" > "$STATE/.parked.json" &
    pid=$!
    sleep 45  # long enough to reach the parking point
    "$@" > "$STATE/.parked-action.json"
    touch "$STATE/signal/go"
    wait "$pid"
    python3 -c 'import json, sys; print(json.dumps({"action": json.loads(open(sys.argv[1]).read() or "{}"), "native": json.loads(open(sys.argv[2]).read() or "{}")}, sort_keys=True))' \
      "$STATE/.parked-action.json" "$STATE/.parked.json"
    rm -f "$STATE/.parked.json" "$STATE/.parked-action.json" "$STATE/signal/go" ;;
  campaign)
    steps="$OUT/steps"; install -d -m 0700 "$OUT" "$steps"
    "$0" up > "$steps/00-up.json"
    i=0
    # The deployed CT117 path, as in the redesign campaign: the deployed file discovered and given
    # the owner-commissioning context, then the forward file installed and applied.
    for step in "install base" "seed instance" "apply forward" "drift forward" "seed-native users"; do
      i=$((i + 1)); "$0" $step > "$steps/$(printf %02d $i)-${step// /-}.json"
    done
    must "$steps/04-drift-forward.json" '"pass": true'
    # Over 300 s by waiting (the harness's own approach), in parallel with the rest.
    slow=()
    # A stopped campaign stops its background sets too (their containers go with `down`).
    trap 'for pid in "${slow[@]}"; do kill "$pid" 2>/dev/null || true; done' EXIT
    for set in notice-over-300s over-300s-after-code over-300s-on-screen-1; do
      "$0" native "$set" > "$steps/10-native-$set.json" &
      slow+=("$!")
    done
    "$0" native happy wrong-password wrong-code notice-outside-group no-device inactive unknown-user superuser \
      query-dropped-code-post query-dropped-code-post-restored query-dropped-from-code-post \
      second-authorize-mutated-state second-authorize-mutated-challenge replays eleventh-try > "$steps/11-native-forward.json"
    "$0" native first-authorize-prompt-none first-authorize-no-prompt first-authorize-response-type-token \
      first-authorize-scope-without-openid first-authorize-plain-pkce first-authorize-response-mode-fragment \
      first-authorize-unregistered-redirect > "$steps/12-native-first-authorize.json"
    "$0" parked deactivated-after-password "$REDESIGN" seed deactivate:nat-deact-pw > "$steps/13-parked-deactivated-after-password.json"
    "$0" parked deactivated-after-code "$REDESIGN" seed deactivate:nat-deact-code > "$steps/14-parked-deactivated-after-code.json"
    "$0" probe happy > "$steps/15-probe-happy.json"
    "$0" probe wrong-password > "$steps/16-probe-wrong-password.json"
    for step in 15-probe-happy 16-probe-wrong-password; do must "$steps/$step.json" '"outcome": "code"'; done
    for pid in "${slow[@]}"; do wait "$pid" || { echo '{"campaign": "stopped: a slow native set failed"}'; exit 1; }; done
    "$0" seed-native sessions > "$steps/17-native-sessions.json"
    # Client traces (spec decision 10); each exits non-zero, and stops the campaign, when unequal.
    python3 -I "$HERE/redact.py" trace "$HERE/happy.trace.json" "$OUT/records/happy.json" > "$steps/18a-trace-mimic-happy.json"
    python3 -I "$HERE/redact.py" trace "$HERE/happy.trace.json" "$OUT/probe/happy.probe.json" > "$steps/18b-trace-probe-happy.json"
    python3 -I "$HERE/redact.py" trace "$OUT/records/wrong-password.json" "$OUT/probe/wrong-password.probe.json" \
      > "$steps/18c-trace-wrong-password-mimic-probe.json"
    "$0" drift forward > "$steps/19-drift-forward.json"
    must "$steps/19-drift-forward.json" '"pass": true'
    # The rollback to the file deployed before public access: the same two screens, drift PASS.
    "$0" apply rollback > "$steps/20-apply-rollback.json"
    "$0" drift rollback > "$steps/21-drift-rollback.json"
    must "$steps/21-drift-rollback.json" '"pass": true'
    "$0" native rollback > "$steps/22-native-rollback.json"
    "$0" probe rollback > "$steps/23-probe-rollback.json"
    must "$steps/22-native-rollback.json" '"outcome": {"kind": "code"}'
    must "$steps/23-probe-rollback.json" '"outcome": "code"'
    python3 -I "$HERE/redact.py" trace "$OUT/records/rollback.json" "$OUT/probe/rollback.probe.json" \
      > "$steps/23b-trace-rollback-mimic-probe.json"
    # Forward again: 2 screens again, drift PASS with the same pins.
    "$0" apply forward > "$steps/24-apply-forward.json"
    "$0" drift forward > "$steps/25-drift-reforward.json"
    must "$steps/25-drift-reforward.json" '"pass": true'
    "$0" native reforward > "$steps/26-native-reforward.json"
    must "$steps/26-native-reforward.json" '"outcome": {"kind": "code"}'
    python3 -I "$HERE/redact.py" trace "$HERE/happy.trace.json" "$OUT/records/reforward.json" > "$steps/26b-trace-mimic-reforward.json"
    "$0" seed-native sessions > "$steps/27-native-sessions.json"
    provenance "$("$REDESIGN" provenance)" > "$steps/28-end.json"  # the same commit and files as at the start
    # Writes SHA256SUMS (every receipt so far) and summary.json; exits non-zero on a finding.
    python3 -I "$HERE/redact.py" summary "$OUT"
    # Every receipt as ../expected/native.json expects it, or the campaign has failed.
    python3 -I "$HERE/../check-receipts.py" native "$OUT" || { echo '{"campaign": "failed"}'; exit 1; }
    echo '{"campaign": "done"}' ;;
  down)
    n=$(cat "$STATE/nonce" 2>/dev/null || true)
    volumes=()
    if [[ -n "$n" ]]; then
      # Every container on the harness network (Postgres, the Auth server and worker, the
      # relay, and unnamed mimic or probe containers a stopped campaign left running), with
      # its anonymous volumes (-v: the Postgres image declares one), so the network can go
      # too. The named volumes they mount are recorded first and counted below.
      mapfile -t ids < <(docker ps -aq --filter "network=$n")
      if (( ${#ids[@]} )); then
        mapfile -t volumes < <(docker inspect --format '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}' \
          "${ids[@]}" 2>/dev/null | sed '/^$/d')
        docker rm -f -v "${ids[@]}" >/dev/null 2>&1 || true
      fi
    fi
    "$REDESIGN" down > /dev/null
    rm -f "$STATE/native-users.json"
    left=0
    if [[ -n "$n" ]]; then
      left=$(( $(docker ps -a --filter "name=^$n-" --format '{{.Names}}' | wc -l) \
             + $(docker ps -aq --filter "network=$n" 2>/dev/null | wc -l) \
             + $(docker network ls --filter "name=^$n\$" --format '{{.Name}}' | wc -l) ))
      for volume in "${volumes[@]}"; do
        if docker volume inspect "$volume" >/dev/null 2>&1; then left=$((left + 1)); fi
      done
    fi
    result="{\"down\": true, \"native_users_removed\": $([[ -e "$STATE/native-users.json" ]] && echo false || echo true), \"harness_volumes_checked\": ${#volumes[@]}, \"harness_objects_left\": $left}"
    if [[ -d "$OUT" ]]; then printf '%s\n' "$result" > "$OUT/down.json"; fi  # after SHA256SUMS; hash it separately
    echo "$result" ;;
  *) echo "usage: T4_STATE=dir $0 up|install|apply|seed|drift|seed-native|native|parked|probe|campaign|down" >&2; exit 2 ;;
esac
