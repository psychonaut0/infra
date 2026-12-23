# Guarded lifecycle and fleet monitoring

Source tooling only; installation and real-data opening require separate reviewed
operator evidence. All CT commands below assume the root management session.
Keep account records, actual command packets and evidence in private custody.

## Installation prerequisites

Install the reviewed `bundle.py`, `lifecycle.py`, `compose.py`, `capture.py`,
`restore.py`, `restic-copy.py` and `monitor.py` together in
`/usr/local/lib/animus-backup/`, root-owned0755; no test files, bytecode or spool.
Install `animus-stack.service` in `/etc/systemd/system/`; retain the existing
ingress guard and its Docker dependency. Before enabling the unit, verify API,
Auth server and worker all have `restart: "no"`, including existing containers.
Databases retain `unless-stopped`. Never use `infra restart/deploy ct-animus`,
Portainer restart or raw Compose to start response owners past this guard.

The separately reviewed private backend adapter must be installed root-owned0700
at `/usr/local/libexec/animus-recovery-check`. It accepts an expected canonical G
plus newline on stdin and the exact application database container ID as
`--container ID --project NAME`, each bound to the reviewed inventory. Its only success response is JSON
`{"matched":true,"state":"closed"}` or `{"matched":true,"state":"open"}`.
Missing/malformed/mismatched/query-failed status blocks startup. The public infra
repository contains no backend storage contract or adapter implementation.
Bind its reviewed source hash in the private installation packet and retain it
independently so a recovery does not depend on an automatically restored script.

Independent root-private control lives under `/etc/animus-control/`, outside
automatic backup restoration. `recovery.env` has the exact three assignments
described in [backup](../backup/README.md). `startup-hold` prevents every supported
response-owner start. `stop-intent` records a stop that overlapped capture or an
uncertain lifecycle failure; capture never clears it. Do not restore these files
from stack.env or take predecessor G as boot authority.

Install `/etc/animus-control/operations` as UID/GID65532 mode0700 for the operator
container's private bind mount at `/run/animus-operations`. Keep independent
root-private originals of declarations/receipts outside that directory. The
operator service carries the same exact trust/G and read-only strong-policy file
as the API but its migration DB role; it does not listen or automatically adopt/open
control. Validate both mounts with `check-config.py` before commissioning. Retain
the actual privately qualified policy/hash with the private configuration inventory;
file/mount checks do not parse its proof contents or replace supported private
API/CLI strong-auth qualification. Recovery control still has exactly three keys.

## Initial adoption and routine commands

Before installing/enabling the unit, stop response owners and retain startup-hold.
After private configuration/image validation, only these ordinary operator
Compose forms are supported:

```sh
/usr/local/lib/animus-backup/compose.py up -d app-postgres auth-postgres
/usr/local/lib/animus-backup/compose.py --profile operator run --rm migrate
```

The second form runs schema migration only. Typed recovery commands can follow
`migrate` as arguments, using reviewed files under `/run/animus-operations`, for
example `db recovery-prepare --generation G --operation-file FILE --record FILE`.
First adoption needs independently reviewed never-opened/unchanged-DB evidence
and its sealed declaration. No script here creates that declaration or replaces
an owner. A matching closed DB is valid boot authority and leaves personal routes
closed. Provider bootstrap and typed repair/open remain separately reviewed.

Only after the corresponding review releases startup-hold:

```sh
systemctl daemon-reload
systemctl enable --now animus-stack.service
```

Start stops any preexisting response owners first, validates holds/control/DB
status, starts only databases, then force-recreates response owners with current
environment. Failure drains owners and persists stop-intent. No automatic process
restart loop bypasses the gate. A crash alerts; the operator investigates before:

```sh
systemctl stop animus-stack.service
/usr/local/lib/animus-backup/compose.py operator-resume
systemctl start animus-stack.service
```

`operator-resume` clears only stop-intent after all gates pass; it does not start
response owners or clear startup/capture holds. Stop obtains the capture lock
immediately when free. Under contention it persists intent before waiting, so
capture cannot later undo the completed stop. Failed/uncertain drain also latches
intent. A normal clean stop creates no latch and allows the next guarded boot.

Qualify actual Docker restart and guest reboot with current, missing/stale G and
holds before enabling CT auto-start. A hypervisor reboot is a separate event;
no host-reboot qualification follows from the guest test.

## Profile change and rollback

`alkion-sync-v1` is configured; `native-workout-v1` is the rollback. To change
profile, stop the unit, set the new name in BOTH `HUB_RECOVERY_PROFILE` of
`docker-compose.yml` and `/etc/animus-control/recovery.env` (keep its generation),
run `check-config.py`, then start the unit:

```sh
systemctl stop animus-stack.service
python3 check-config.py --inspect-image
systemctl start animus-stack.service
```

The four `HUB_ALKION_SYNC_*` settings and their `.env` keys may stay set:
`native-workout-v1` ignores them. `check-config.py` refuses a profile that differs
between the two files; if one is started anyway, the post-start gate drains the
response owners and latches stop-intent.

## Alkion LAN drift check

`check-alkion-lan-drift` is a read-only check of the `alkion-lan` Authentik
configuration against `../blueprints/alkion-lan.yaml` (or the file given with
`--blueprint`). The file's sha512 must be one of the reviewed values passed with
`--expect-sha512` (repeatable, mandatory): the worker applies any edit to the live file
by itself, so without the pin an edited, applied file would pass. Run it as root on the
CT from the stack directory, with the forward and rollback values recorded in the
[P1 qualification README](../qualification/p1/README.md#pinned-reviewed-files-and-the-daily-check):

```sh
ops/check-alkion-lan-drift --db-container "$(docker compose ps -q auth-postgres)" \
  --setting-from "$(docker compose ps -q auth-server)" \
  --setting-from "$(docker compose ps -q auth-worker)" \
  --expect-sha512 FORWARD_SHA512 --expect-sha512 ROLLBACK_SHA512
```

It reads through `docker exec` and `psql` as the `authentik` role over the local
socket, with `default_transaction_read_only=on`; it reads no password and prints no
secret. It also compares the provider's list of return addresses. The website's address
comes from `ANIMUS_ACCOUNT_RETURN_ADDRESS`, so `--setting-from` names the two containers
that read it; the check prints how many addresses it expects, never one of them, and
refuses to run without the option while the blueprint uses the setting.

It reports every application, every provider of any kind and every source that the
blueprint does not declare, by name; only Authentik's own source `authentik-built-in` is
expected. The ingress lets every client in to the authorize and token addresses, so
whatever is added on the admin pages is reachable from the internet at once, before the
next daily run reports it. **Known limit:** the settings of the stages are not compared,
for example `show_matched_user` or the text of the refusal. A stage changed on the admin
pages stays unnoticed until the blueprint is applied again.

Exit 0 is PASS, 1 lists each difference, 2 means it could not run. It needs
PyYAML on the host, or `--yaml-via <auth-worker container>` to parse the blueprint
inside the Auth image. The expectation, residual cases and install procedure are in
[the stack README](../README.md#install-path-drift-check-and-rollback-chain). A
recurring run (daily timer logging PASS/FAIL to the journal) is installed on the CT
only with the owner's GO.

## Return address

`ANIMUS_ACCOUNT_RETURN_ADDRESS`, set in **both** the `auth-server` and the `auth-worker`
container, adds the website's own sign-in address to the two of the app:
`https://<host>[:port]/account/callback`, lower case, nothing after it. Empty or absent
means the app's two only. The worker reads it when it applies the blueprint, for the
provider's list; the server reads it on every sign-in, in two rules. An address works only
when it is in both places, so one added on Authentik's admin pages alone opens nothing, and
neither does a value of another form. The drift check reports both.

After a changed value (also after removing it):

1. Restart the stack through its unit, never with raw Compose commands: the start checks
   holds and control state and recreates every container with the new value.

   ```sh
   systemctl stop animus-stack.service
   python3 check-config.py --inspect-image
   systemctl start animus-stack.service
   ```

2. Apply the setup once **with its stored context**: in the Authentik admin interface,
   Customization > Blueprints, the instance with the path `ct-animus/alkion-lan.yaml`,
   **Apply**. Without the interface, this sends the same task to the worker:

   ```sh
   docker compose exec -T auth-worker ak shell -c '
   from authentik.blueprints.models import BlueprintInstance
   from authentik.blueprints.v1.tasks import apply_blueprint
   instance = BlueprintInstance.objects.get(path="ct-animus/alkion-lan.yaml")
   apply_blueprint.send_with_options(args=(instance.pk,), rel_obj=instance)'
   ```

3. Run the drift check. It must pass, with three return addresses when the value is set
   and two when it is not. Until step 2 has finished, up to a minute, it reports the
   difference.

Don't edit the instance itself (its context, for example) while an apply runs: the apply
ends by saving the whole instance as it was at its start, and the edit is lost.

**Never use `ak apply_blueprint`.** It ignores the instance's stored context, so the file
falls back to its closed profile and nobody can sign in until step 2 is done again. The
drift check reports that state too. A restart alone does not apply a changed value: the
file itself is the same, and the worker only applies a file that changed.

To go back to the setup from before 2026-12-23, apply
`rollback/alkion-lan-20261223-rollback.yaml` **before** the old `alkion-lan.yaml` or the old
image comes back. The old file straight over the new state refuses every sign-in.

## Backup and monitoring installation

Use [coherent backup](../backup/README.md), existing forced backup SSH key and
independently pinned host key. Only `ALLOW_ANIMUS_COHERENT=1` is enabled in the
guest dispatcher; it also permits the fixed read-only `animus-operational-status`
command. Keep generic rsync, volume exports and unrelated dump commands disabled.

On ct-backup install the same Python set, private collector config, updated
backup/pre-backup/staleness hooks, and `animus-monitor.service/timer`. After the
reviewed activation marker exists:

```sh
systemctl daemon-reload
systemctl enable --now animus-monitor.timer
```

Existing nightly03:00 backup plus <=10min jitter performs coherent collection and
separate B2 protection. Existing15min staleness checks invalidate old backup and
operational receipts. A fleet backup timestamp cannot substitute for Animus.
Install the fixed `backup-check.sh` wrapper with its updated existing unit: the
private fleet credential file uses shell export syntax and must be sourced by
that wrapper. This does not itself run a repository check or change retention.

Gatus additions use its existing Telegram credentials and Caddy status server.
They distinguish API route/process liveness, canonical provider metadata, DB and
provider service health, matching recovery authority, source/receiver disk,
collection freshness, recent authenticated read and verified off-host protection.
No new CT listener, provider account, grant or token-refresh automation is added.
Root and spool/staging storage require >=1GiB free and <=85% utilization.
Ordinary faults alert after3x1min failures; a stopped collector can take <=18min
because the independent stale check runs every15min. Backup age limit is24h.

## Daily authenticated-read duty

The single owner renews a bounded actual canonical authenticated read at least
daily using the reviewed private commissioning procedure. Its FIRST step is:

```sh
/usr/local/lib/animus-backup/monitor.py read-begin
```

That removes previous source evidence before attempting the read. Failed or
cancelled renewal leaves it absent. BEFORE attempting the actual read, run the
existing ct-backup `animus-monitor.service` once and verify the public recent-read
bit is false; failed renewal cannot retain a previous green receipt. Only a
successful independently reviewed read may install root-owned0600
`/etc/animus-control/authenticated-read.json` with exactly:

```json
{"version":1,"success":true,"checked_unix":0,"expires_unix":0,"api_container_id":"FULL_ID","api_started_at":"EXACT_STARTED_AT","generation":"G","evidence_sha256":"SHA256"}
```

Substitute actual receipt times; expiry must be within24h of the actual read.
No tokens/account IDs/response bodies enter the receipt or status server.
Expiry, API restart/recreation or G change makes the readiness bit false.
Intentional closed recovery is separately visible and cannot satisfy this bit.
This is recent evidence with <=24h+alert-delay detection, not continuous login
qualification. Prove actual-read, failed-read, expiry, failure and resolved alert
receipts before relying on this monitoring policy.
