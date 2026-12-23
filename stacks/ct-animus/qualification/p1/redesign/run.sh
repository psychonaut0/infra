#!/usr/bin/env bash
# Isolated synthetic qualification of the P1 sign-in (redesign of 2026-11-23, public access
# of 2026-12-23): the blueprint (../../../blueprints/alkion-lan.yaml), its rollback
# (../../../rollback/alkion-lan-20261223-rollback.yaml), the read-only drift check
# (../../../ops/check-alkion-lan-drift), and the way to the new Auth image and back.
#
# Everything runs on one fresh --internal Docker network: no published port,
# no egress, no shared volume, no Docker socket and no contact with any real
# instance. Users, passwords and TOTP keys are synthetic and generated per run
# into the private state directory, which is the only writable host mount.
#
#   T4_STATE=/private/dir ./run.sh up [new|old]           # on the new (default) or the old image
#   T4_STATE=... ./run.sh image new|old                   # recreate server and worker on that image
#   T4_STATE=... ./run.sh setting ADDRESS|none            # recreate both with ANIMUS_ACCOUNT_RETURN_ADDRESS
#   T4_STATE=... ./run.sh install base|forward|rollback   # hidden file + rename, as on CT117
#   T4_STATE=... ./run.sh apply base|forward|rollback     # install, then the explicit Apply task
#   T4_STATE=... ./run.sh wrong-way                       # `ak apply_blueprint`, which must not be used
#   T4_STATE=... ./run.sh seed PHASE                      # see seed.py
#   T4_STATE=... ./run.sh drift base|forward|rollback     # the drift check against that file
#   T4_STATE=... ./run.sh actor SET [SET ...]             # SETS: see actor.py SCENARIOS
#   T4_STATE=... ./run.sh parked SET COMMAND...           # SET parks on /signal/go around COMMAND
#   T4_STATE=... ./run.sh provenance                      # commit, clean tree and file hashes, now
#   T4_STATE=... ./run.sh down
#   T4_STATE=... ./run.sh campaign   # the full recorded sequence, results in $T4_STATE/results
#
# The campaign says "done" and ends with 0 only when every receipt is what
# ../expected/redesign.json expects (../check-receipts.py); anything else is a failure.
#
# The worker mounts $T4_STATE/bp read-only at /blueprints/ct-animus, the CT117 path, so
# the instance, its context, the watcher and the explicit Apply are Authentik's own.
# `up` copies the blueprint deployed before public access (git 153c1be) as "base".
# Optional: T4_PREFIX names the containers and the network, T4_SUBNET fixes its subnet.
# An image is identified by its user and by the three files the backport installs, because
# a rebuilt image has the same files but another ID.
set -euo pipefail
set +x
umask 077

HERE=$(cd "$(dirname "$0")" && pwd)
STACK=$(cd "$HERE/../../.." && pwd)
REPO=$(git -C "$STACK" rev-parse --show-toplevel)
AUTH_IMAGE=${AUTH_IMAGE:-local/animus-auth:2026.8.7-class-isolation-80cd4c66c08a}
OLD_AUTH_IMAGE=${OLD_AUTH_IMAGE:-local/animus-auth:2026.8.5-class-isolation-307b0103af3d}
AUTH_FILES=be970df1b989483cc8f7f2728a747afa493511550d19acc9569ec2494bf58828,55831a4c44802c7fd26a6fc18024f4f6cb52a5b458c119545c5afbed4a65bbce,80cd4c66c08a5cb41438a73241b518871f8d156e8bcff9aa141a84b9749ef722
OLD_AUTH_FILES=063d01051a97dbadb4235c573792c09b2fea965d8ebe251b0b04b3fd7307ca07,55831a4c44802c7fd26a6fc18024f4f6cb52a5b458c119545c5afbed4a65bbce,5c81b4823b1a74376d1c962297a34414f124dc4e78ddf18bdb1f66976ff7ed29
PG_IMAGE=postgres:17.11-bookworm@sha256:839fbb5a4942a7758dd93e18b42ea5649807491a0545b5eeeb8f0b8bb11857a5
STATE=${T4_STATE:?private state directory required}
[[ -d "$STATE" && ! -L "$STATE" && "$(stat -c %a "$STATE")" == 700 ]] || { echo "T4_STATE must be a private 0700 directory" >&2; exit 2; }
LOG_DRIVER=$([[ "${T4_DEBUG_LOGS:-}" == 1 ]] && echo json-file || echo none)
DRIFT="$STACK/ops/check-alkion-lan-drift"
CHECK="$STACK/qualification/p1/check-receipts.py"
PREFIX=${T4_PREFIX:-p1g}
[[ "$PREFIX" =~ ^[a-z0-9-]{1,20}$ ]] || { echo "bad T4_PREFIX" >&2; exit 2; }

name() { cat "$STATE/nonce"; }

source_file() {
  case "$1" in
    base) echo "$STATE/alkion-lan.base.yaml" ;;
    forward) echo "$STACK/blueprints/alkion-lan.yaml" ;;
    rollback) echo "$STACK/rollback/alkion-lan-20261223-rollback.yaml" ;;
    edited) echo "$STATE/alkion-lan.edited.yaml" ;;
    *) echo "unknown blueprint $1" >&2; exit 2 ;;
  esac
}

auth_env() {
  local pg_password secret setting
  setting=$(cat "$STATE/setting")
  pg_password=$(cat "$STATE/pg-password")
  secret=$(cat "$STATE/secret-key")
  printf '%s\n' "AUTHENTIK_POSTGRESQL__HOST=t4-pg" "AUTHENTIK_POSTGRESQL__NAME=authentik" \
    "AUTHENTIK_POSTGRESQL__USER=authentik" "AUTHENTIK_POSTGRESQL__PASSWORD=$pg_password" \
    "AUTHENTIK_SECRET_KEY=$secret" "AUTHENTIK_LISTEN__HTTP=0.0.0.0:9000" \
    "AUTHENTIK_WEB__BASE_URL=http://auth.lan" "AUTHENTIK_ERROR_REPORTING__ENABLED=false" \
    "AUTHENTIK_DISABLE_UPDATE_CHECK=true" "AUTHENTIK_DISABLE_STARTUP_ANALYTICS=true" "ANIMUS_ACCOUNT_RETURN_ADDRESS=$setting" > "$STATE/auth.env"
}

image() { if [[ "$1" == old ]]; then echo "$OLD_AUTH_IMAGE"; else echo "$AUTH_IMAGE"; fi; }

check_image() {
  local files expected=$AUTH_FILES
  if [[ "$1" == old ]]; then expected=$OLD_AUTH_FILES; fi
  [[ "$(docker image inspect --format '{{.Config.User}}' "$(image "$1")")" == 1000 ]] \
    || { echo "auth image identity mismatch" >&2; exit 2; }
  files=$(docker run --rm --network none --user 1000:1000 --log-driver none --entrypoint sha256sum "$(image "$1")" \
    /authentik/stages/authenticator_validate/challenge.py /authentik/stages/authenticator_validate/stage.py \
    /usr/local/share/animus-authentik-backport/PROVENANCE.json | cut -d' ' -f1 | paste -sd,)
  [[ "$files" == "$expected" ]] || { echo "auth image identity mismatch" >&2; exit 2; }
}

start_auth() {
  # Server and worker on the image named in $STATE/image, with the setting in $STATE/setting.
  local n common tag
  n=$(name); tag=$(image "$(cat "$STATE/image")")
  auth_env
  common=(--network "$n" --user 1000:1000 --log-driver "$LOG_DRIVER" --env-file "$STATE/auth.env" --shm-size 512m
          -v "$HERE:/t4:ro")
  docker run -d --name "$n-worker" "${common[@]}" -v "$STATE:/state" -v "$STATE/bp:/blueprints/ct-animus:ro" "$tag" worker >/dev/null
  docker run -d --name "$n-server" --network-alias auth-server "${common[@]}" "$tag" server >/dev/null
  for _ in $(seq 120); do
    [[ "$(seed ready)" == '{"ready": true}' ]] && docker exec "$n-server" ak healthcheck >/dev/null 2>&1 && return 0
    sleep 5
  done
  return 1
}

restart_auth() {
  docker rm -f -v "$(name)-server" "$(name)-worker" >/dev/null
  start_auth || { echo '{"restarted": false}'; exit 1; }
  printf '{"restarted": true, "image": "%s", "setting": "%s"}\n' "$(cat "$STATE/image")" "$(cat "$STATE/setting")"
}

provenance() {
  # Exact inputs of this run: commit, clean tree, and the blueprint, rollback, drift and harness files.
  python3 - "$REPO" "$STACK" "$(docker image inspect --format '{{.Id}}' "$(image "$(cat "$STATE/image")")")" "$(cat "$STATE/image")" <<'PY'
import hashlib, json, subprocess, sys
repo, stack, image, which = sys.argv[1:5]
git = lambda *args: subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout.strip()
digest = lambda path: hashlib.sha256(open(stack + "/" + path, "rb").read()).hexdigest()
files = {"blueprint_sha256": "blueprints/alkion-lan.yaml", "rollback_sha256": "rollback/alkion-lan-20261223-rollback.yaml",
         "drift_sha256": "ops/check-alkion-lan-drift", "actor_sha256": "qualification/p1/redesign/actor.py",
         "seed_sha256": "qualification/p1/redesign/seed.py", "run_sha256": "qualification/p1/redesign/run.sh",
         "check_sha256": "qualification/p1/check-receipts.py", "expected_sha256": "qualification/p1/expected/redesign.json"}
print(json.dumps({"up": True, "commit": git("rev-parse", "HEAD"),
                  "tree_clean": git("status", "--porcelain", "--", stack) == "", "auth_image_id": image, "auth_image": which,
                  **{key: digest(path) for key, path in files.items()}}, sort_keys=True))
PY
}

seed() {
  docker exec -e T4_PHASE="$1" "$(name)-worker" ak shell -c "exec(open('/t4/seed.py').read())" 2>/dev/null \
    | sed -n 's/^T4RESULT //p'
}

install_blueprint() {
  # The CT117 install path (spec decision 8): a hidden file in the same directory with
  # the live file's mode, checked as read by the worker, then renamed into place. The
  # watcher sees created/modified events only, so the rename itself applies nothing.
  local src bp live mode host worker
  src=$(source_file "$1"); bp="$STATE/bp"; live="$bp/alkion-lan.yaml"
  mode=644; [[ -f "$live" ]] && mode=$(stat -c %a "$live")
  install -m "$mode" "$src" "$bp/.alkion-lan.yaml.new"
  host=$(sha512sum < "$bp/.alkion-lan.yaml.new" | cut -d' ' -f1)
  worker=$(docker exec "$(name)-worker" sha512sum /blueprints/ct-animus/.alkion-lan.yaml.new | cut -d' ' -f1)
  mv -f "$bp/.alkion-lan.yaml.new" "$live"
  printf '{"installed": "%s", "mode": "%s", "worker_reads_same_bytes": %s, "only_file": %s}\n' "$1" "$(stat -c %a "$live")" \
    "$([[ "$host" == "$worker" ]] && echo true || echo false)" \
    "$([[ "$(ls -A "$bp")" == alkion-lan.yaml ]] && echo true || echo false)"
}

drift() {
  # Read-only drift check of the live instance against one blueprint file; one JSON line.
  # Pinned like the CT117 timer: only the reviewed files (base, forward, rollback) pass;
  # "edited" (forward plus one unreviewed line) never does, even once applied.
  local file output status pin pins=()
  file=$(source_file "$1")
  for pin in base forward rollback; do pins+=(--expect-sha512 "$(sha512sum < "$(source_file "$pin")" | cut -d' ' -f1)"); done
  set +e
  output=$(python3 -I "$DRIFT" --db-container "$(name)-pg" --blueprint "$file" "${pins[@]}" \
    --setting-from "$(name)-server" --setting-from "$(name)-worker" --json)
  status=$?
  set -e
  python3 -c 'import json, sys; d = json.loads(sys.argv[1] or "{}"); d["exit"] = int(sys.argv[2]); d["against"] = sys.argv[3]; print(json.dumps(d, sort_keys=True))' \
    "$output" "$status" "$1"
}

must() {
  # A step the rest of the campaign builds on: without its result, stop here.
  grep -qF -- "$2" "$1" || { echo "{\"campaign\": \"stopped: $(basename "$1")\"}"; exit 1; }
}

case "${1:-}" in
  up)
    [[ ! -e "$STATE/nonce" ]] || { echo "state already in use" >&2; exit 2; }
    [[ "${2:-new}" == new || "${2:-new}" == old ]] || { echo "unknown image $2" >&2; exit 2; }
    check_image "${2:-new}"
    docker image inspect "$PG_IMAGE" >/dev/null
    echo "$PREFIX-$(python3 -c 'import secrets; print(secrets.token_hex(4))')" > "$STATE/nonce"
    python3 -c 'import secrets; print(secrets.token_hex(32))' > "$STATE/pg-password"
    python3 -c 'import secrets; print(secrets.token_urlsafe(64))' > "$STATE/secret-key"
    git -C "$REPO" show 153c1be:stacks/ct-animus/blueprints/alkion-lan.yaml > "$STATE/alkion-lan.base.yaml"
    { cat "$STACK/blueprints/alkion-lan.yaml"; echo "# p1g: an edit nobody reviewed"; } > "$STATE/alkion-lan.edited.yaml"
    chmod 0644 "$STATE/alkion-lan.base.yaml" "$STATE/alkion-lan.edited.yaml"
    install -d -m 0755 "$STATE/bp" "$STATE/signal"
    echo "${2:-new}" > "$STATE/image"; echo > "$STATE/setting"
    n=$(name)
    docker network create --internal ${T4_SUBNET:+--subnet "$T4_SUBNET"} "$n" >/dev/null
    printf 'POSTGRES_PASSWORD=%s\nPOSTGRES_USER=authentik\nPOSTGRES_DB=authentik\n' "$(cat "$STATE/pg-password")" > "$STATE/pg.env"
    docker run -d --name "$n-pg" --network "$n" --network-alias t4-pg --log-driver none \
      --env-file "$STATE/pg.env" "$PG_IMAGE" >/dev/null
    for _ in $(seq 60); do docker exec "$n-pg" pg_isready -U authentik -d authentik >/dev/null 2>&1 && break; sleep 2; done
    start_auth && { provenance; exit 0; }
    echo '{"up": false}'; exit 1 ;;
  image)
    [[ "${2:-}" == new || "${2:-}" == old ]] || { echo "unknown image" >&2; exit 2; }
    check_image "$2"; echo "$2" > "$STATE/image"; restart_auth ;;
  setting)
    if [[ "${2:?address or none}" == none ]]; then echo; else echo "$2"; fi > "$STATE/setting"; restart_auth ;;
  wrong-way)
    # Applies the same file but knows nothing of the instance's stored context.
    if docker exec "$(name)-worker" ak apply_blueprint ct-animus/alkion-lan.yaml >/dev/null 2>&1; then
      echo '{"ak_apply_blueprint": "succeeded"}'; else echo '{"ak_apply_blueprint": "failed"}'; fi ;;
  install) install_blueprint "${2:?blueprint}" ;;
  apply) install_blueprint "${2:?blueprint}" > "$STATE/install.json"; seed apply | python3 -c \
    'import json, sys; d = json.loads(sys.stdin.read() or "{}"); d["install"] = json.load(open(sys.argv[1])); print(json.dumps(d, sort_keys=True))' \
    "$STATE/install.json"; rm -f "$STATE/install.json" ;;
  seed) seed "${2:?phase}" ;;
  drift) drift "${2:?blueprint}" ;;
  provenance) provenance ;;
  actor)
    shift
    inputs=(-v "$STATE/users.json:/state/users.json:ro" -v "$STATE/signal:/signal:ro")
    for f in forged-login forged-full; do if [[ -f "$STATE/$f" ]]; then inputs+=(-v "$STATE/$f:/state/$f:ro"); fi; done
    docker run --rm --network "$(name)" --user 1000:1000 --log-driver none --entrypoint python \
      -v "$HERE:/t4:ro" "${inputs[@]}" "$(image "$(cat "$STATE/image")")" -I /t4/actor.py "$@" \
      | sed -n 's/^T4ACTOR //p' ;;
  parked)
    # One actor set parks mid-ceremony until /signal/go exists; meanwhile one command runs.
    set_name=${2:?set}; shift 2
    rm -f "$STATE/signal/go"
    "$0" actor "$set_name" > "$STATE/parked.json" &
    pid=$!
    sleep 90  # long enough to reach the parking point, including one TOTP time step
    "$@" > "$STATE/parked-action.json"
    touch "$STATE/signal/go"
    wait "$pid"
    python3 -c 'import json, sys; print(json.dumps({"action": json.loads(open(sys.argv[1]).read() or "{}"), "actor": json.loads(open(sys.argv[2]).read() or "{}")}, sort_keys=True))' \
      "$STATE/parked-action.json" "$STATE/parked.json"
    rm -f "$STATE/parked.json" "$STATE/parked-action.json" "$STATE/signal/go" ;;
  campaign)
    out="$STATE/results"; mkdir -m 700 "$out"
    hub=https://hub.example.org/account/callback; other=https://other.example.org/account/callback
    "$0" up old > "$out/00-up.json"
    i=0
    # The deployed state first, exactly as on CT117: instance discovered with an empty
    # context, then the owner-commissioning context, then the drift baseline. Then the new
    # image under the deployed setup, then the new setup.
    for step in "install base" "seed instance" "seed users" "actor deployed" "drift base" "seed inventory" \
                "image new" "actor deployed" "drift base" \
                "install forward" "seed rename-probe" "seed apply" "apply forward" "drift forward" "seed inventory"; do
      i=$((i + 1)); "$0" $step > "$out/$(printf %02d $i)-${step// /-}.json"
    done
    for step in 05-drift-base 09-drift-base 14-drift-forward; do must "$out/$step.json" '"pass": true'; done
    # The website's return address (ops/README.md "Return address"). Not set: refused. In
    # the provider's list alone: refused and reported. Set but not applied: refused and
    # reported. Applied by the task: works. Applied the wrong way: the sign-in is closed.
    i=0
    for step in "actor account" "seed add-redirect:$hub" "actor account" "drift forward" "seed apply" "drift forward" \
                "setting $hub" "actor account" "drift forward" "seed apply" "actor account" "drift forward" \
                "seed add-redirect:$other" "actor account" "drift forward" "seed apply" "drift forward" \
                "wrong-way" "actor account" "drift forward" "seed apply" "actor account" "drift forward" \
                "setting http://hub.example.org/account/callback" "seed apply" "actor account" "drift forward" \
                "setting $hub" "seed apply" "drift forward"; do
      i=$((i + 1)); tag=${step%%:*}; "$0" $step > "$out/19-$(printf %02d $i)-${tag// /-}.json"
    done
    for step in 06 12 17 23 30; do must "$out/19-$step-drift-forward.json" '"pass": true'; done
    # A stopped campaign stops its background sets too (their containers go with `down`).
    slow=()
    trap 'for pid in "${slow[@]}"; do kill "$pid" 2>/dev/null || true; done' EXIT
    for set in slow-password slow-after-totp slow-on-page slow-stale slow-other-stale; do
      "$0" actor "$set" > "$out/20-$set.json" &
      slow+=("$!")
    done
    "$0" actor main > "$out/21-main.json"
    "$0" actor negatives > "$out/22-negatives.json"
    "$0" seed forge:login > "$out/23-forge-login.json"
    "$0" seed forge:full > "$out/24-forge-full.json"
    "$0" actor forged > "$out/25-actor-forged.json"
    "$0" actor single-use > "$out/26-single-use.json"
    "$0" actor refresh > "$out/27-refresh.json"
    "$0" seed redirector > "$out/28-seed-redirector.json"
    "$0" actor redirected > "$out/29-redirected.json"
    "$0" parked deactivate-mid "$0" seed deactivate:p1g-deact,p1g-deact-b > "$out/30-deactivated-mid-ceremony.json"
    "$0" seed logins:p1g-deact,p1g-deact-b > "$out/30b-deactivated-logins.json"
    # The guess limit. Whether a password was looked at is read from Authentik's own events.
    "$0" actor limit > "$out/30c-limit.json"
    "$0" seed failed-logins > "$out/30d-limit-failed-logins.json"
    i=0
    for step in "actor limit-window-fill" "seed age-slots:600:10" "actor limit-window-closed" "seed age-slots:901:3" \
                "actor limit-window-three" "seed age-slots:901:10" "actor limit-window-open" \
                "seed age-slots:901:10" "actor limit-window-burst" "seed age-slots:901:10" "actor limit-window-burst" \
                "seed age-slots:901:5" "actor limit-window-burst" "seed failed-logins" "actor names"; do
      i=$((i + 1)); "$0" $step > "$out/30e-$(printf %02d $i)-${step//[ :]/-}.json"
    done
    for pid in "${slow[@]}"; do wait "$pid" || { echo '{"campaign": "stopped: a slow set failed"}'; exit 1; }; done
    # What an admin adds beside the blueprint would be public at once: reported by name.
    i=0
    for step in "seed further:add" "drift forward" "seed further:remove" "drift forward"; do
      i=$((i + 1)); "$0" $step > "$out/30f-$(printf %02d $i)-${step//[ :]/-}.json"
    done
    must "$out/30f-04-drift-forward.json" '"pass": true'
    # User switching: point the brand at the Alkion flow (a misconfiguration the drift
    # check must flag), run the switch, restore and check again.
    "$0" seed brand:switch-add > "$out/31-seed-brand-switch-add.json"
    "$0" drift forward > "$out/32-drift-brand-switch-add.json"
    "$0" actor user-switch-add > "$out/33-user-switch-add.json"
    "$0" seed brand:switch-target > "$out/34-seed-brand-switch-target.json"
    "$0" drift forward > "$out/35-drift-brand-switch-target.json"
    "$0" actor user-switch-target > "$out/36-user-switch-target.json"
    "$0" seed brand:restore > "$out/37-seed-brand-restore.json"
    "$0" drift forward > "$out/38-drift-brand-restored.json"
    # An edited live file that the worker applied matches itself: only the pin catches it.
    "$0" apply edited > "$out/39a-apply-edited.json"
    "$0" drift edited > "$out/39b-drift-edited-applied.json"
    "$0" apply forward > "$out/39c-apply-forward.json"
    "$0" drift forward > "$out/39d-drift-forward.json"
    must "$out/39d-drift-forward.json" '"pass": true'
    n=40
    for fault in inject:animus-lan-entry-gate inject:animus-lan-login-gate inject:animus-lan-denied-notice \
                 inject:animus-lan-application inject:animus-lan-pkce negate:animus-lan-login-gate \
                 negate:animus-lan-entry-gate inject:animus-lan-code-page negate:animus-lan-code-page; do
      tag=${fault//:/-}
      "$0" seed "$fault" > "$out/$n-seed-$tag.json"
      "$0" actor "fault-${fault%%:*}-${fault#*:animus-lan-}" > "$out/$((n + 1))-actor-$tag.json"
      "$0" drift forward > "$out/$((n + 2))-drift-$tag.json"
      "$0" seed apply > "$out/$((n + 3))-restore-$tag.json"
      n=$((n + 4))
    done
    # Recorded residual cases (spec decision 6): each must be flagged by the drift check.
    n=80
    for residual in entry-disabled login-disabled login-deleted login-reeval-off login-any-extra \
                    application-disabled application-deleted application-any; do
      "$0" seed "residual:$residual" > "$out/$n-seed-residual-$residual.json"
      "$0" actor "residual-$residual" > "$out/$((n + 1))-actor-residual-$residual.json"
      "$0" drift forward > "$out/$((n + 2))-drift-residual-$residual.json"
      "$0" seed "unresidual:$residual" > "$out/$((n + 3))-restore-residual-$residual.json"
      "$0" drift forward > "$out/$((n + 4))-drift-restored-$residual.json"
      n=$((n + 5))
    done
    "$0" actor restored > "$out/120-actor-restored.json"
    "$0" seed sessions > "$out/121-sessions.json"
    # Rollback chain (B5), with a ceremony open across each apply.
    "$0" parked across-rollback "$0" apply rollback > "$out/130-across-rollback.json"
    "$0" apply rollback > "$out/131-apply-rollback-again.json"
    "$0" drift rollback > "$out/132-drift-rollback.json"
    must "$out/132-drift-rollback.json" '"pass": true'
    # Exactly the deployed state: against the deployed file the only expected difference
    # is the file hash (the instance last applied the rollback file).
    "$0" drift base > "$out/132b-drift-rollback-against-base.json"
    "$0" seed inventory > "$out/133-inventory-rollback.json"
    "$0" actor rollback > "$out/134-actor-rollback.json"
    # All the way back: no setting, the old image; then forward again with both.
    "$0" setting none > "$out/134b-setting-none.json"
    "$0" image old > "$out/134c-image-old.json"
    "$0" drift rollback > "$out/134d-drift-rollback-old-image.json"
    must "$out/134d-drift-rollback-old-image.json" '"pass": true'
    "$0" actor rollback > "$out/134e-actor-rollback-old-image.json"
    "$0" image new > "$out/134f-image-new.json"
    "$0" setting "$hub" > "$out/134g-setting.json"
    "$0" parked across-apply "$0" apply forward > "$out/135-across-apply.json"
    "$0" apply forward > "$out/136-apply-forward-again.json"
    "$0" drift forward > "$out/137-drift-reforward.json"
    must "$out/137-drift-reforward.json" '"pass": true'
    "$0" actor reforward account > "$out/138-actor-reforward.json"
    "$0" seed inventory > "$out/139-inventory-reforward.json"
    provenance > "$out/140-end.json"  # the same commit and files as at the start
    python3 -I "$CHECK" redesign "$out" || { echo '{"campaign": "failed"}'; exit 1; }
    echo '{"campaign": "done"}' ;;
  down)
    n=$(name)
    docker rm -f -v "$n-server" "$n-worker" "$n-pg" >/dev/null 2>&1 || true
    docker network rm "$n" >/dev/null 2>&1 || true
    rm -f "$STATE/nonce" "$STATE/pg-password" "$STATE/secret-key" "$STATE/auth.env" "$STATE/pg.env" "$STATE/users.json" "$STATE/forged-login" "$STATE/forged-full" \
      "$STATE/image" "$STATE/setting"
    echo '{"down": true}' ;;
  *) echo "usage: T4_STATE=dir $0 up|image|setting|wrong-way|install|apply|seed|drift|provenance|actor|parked|campaign|down" >&2; exit 2 ;;
esac
