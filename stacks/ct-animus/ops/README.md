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
operator service carries the same G as the API but its migration DB role, and reads a
provider registry and a strong-policy file of its own; which address each side's files
name is in [the stack README](../README.md#the-servers-address). It does not listen or
automatically adopt/open control. Validate both mounts with `check-config.py` before commissioning. Retain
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
A refused command says why, in one line that begins with `REFUSED:`. A command that needs the
owner's token gets it from `owner-token.py`, as in
[step 8 of the restore](../backup/README.md#restore-from-the-nightly-copy).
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
environment. The databases get 200 s, the login with worker and server 420 s: after a
power cut everything starts at once and is slow. Failure drains owners and persists
stop-intent. No automatic process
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

The `HUB_ALKION_SYNC_*` settings and their `.env` keys may stay set:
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

The home monitor has no entries for these receipts, so nothing alarms on them; what it
does watch is under [Alarms](#alarms). Adding such entries belongs to the reviewed
installation of the collector, once it writes the files.
Root and spool/staging storage require >=1GiB free and <=85% utilization.
Backup age limit is24h.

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

## Alarms

The home monitor (Gatus on ct-mgmt, `http://status.lan`) sends them over Telegram. Its
entries are in `stacks/ct-mgmt/gatus/config.yaml`, its private settings in
`/opt/stacks/ct-mgmt/gatus/.env` (root, 0600; see `gatus/.env.example`). This machine
sends a report every hour, in two entries. The message names the entry.

| Entry, all `Animus …` | What it asks | Told after |
| --- | --- | --- |
| `hub at home` | `http://hub.lan/healthz` answers 200 and `"status":"ok"` | 3 failed looks, 1 a minute |
| `hub public` | the same of `https://hub.<domain>/healthz` | 3 failed looks, 1 a minute |
| `login public` | the login's description at `auth.<domain>`, with the public issuer | 3 failed looks, 1 a minute |
| `closed: login admin page`, `closed: login admin API`, `closed: default login flow` | three places on `auth.` get the gate's 403 | 3 failed looks, 1 in 5 minutes |
| `closed: system info` | `/v1/system/info` on `hub.` gets the gate's 404 | the same |
| `closed: plain HTTP` | `http://hub.<domain>/healthz` gets 403 (Cloudflare's rule, else the gate) | the same |
| `new notice: authentik`, `… Caddy`, `… cloudflared` | the newest security notice of the project is the one in the settings | the first look that sees another, 1 in 6 hours; then every day |
| `notice list: authentik`, `… Caddy`, `… cloudflared` | that list can be read | 4 failed looks, 18 to 24 hours |
| `failed sign-ins` | fewer than ten failed sign-ins in the last hour ([what counts](#hourly-report)) | the next report |
| `report and setup check` | the report arrives, and the daily setup check passed | a failed check at the next report; a missing report 1 h 40 to 3 h 20 after the last |

A redirect, a 5xx and no answer are failures of a closed place too. An alarm is told once,
a notice every day, and each again after the monitor has been restarted while it lasts: it
keeps nothing.

### Deploy the alarms

First the settings in `gatus/.env` on ct-mgmt, then the monitor alone, from a workstation:
`infra deploy gatus`, never the whole machine. Then open `http://status.lan`: **every
`Animus …` entry must be there with a result.** One wrong or missing private setting stops
the whole monitor, all its other alarms too, without a word. The two entries of the report
show only from the first report on (see [Hourly report](#hourly-report)).

Closing the old addresses later is `infra deploy --no-pull caddy`, again never the whole
machine.

### What to do

`ct-animus` in the `ssh` lines is `root@192.168.3.20`. A computer that doesn't know the short name
needs the long one.

#### Close the door

**At home, or on any computer that reaches the machine.** This is the real way, take it
whenever you can:

```sh
ssh ct-animus /usr/local/lib/animus-door/door.py close
```

The answer must have a line that begins with `CLOSED. It stays closed`. With
`NOT CONFIRMED CLOSED`, run it again; if that doesn't help, take the other way too.
`status` instead of `close` only looks, and `open` opens again.

**From anywhere else, also from a phone.** Cloudflare's dashboard, the zone, DNS, Records:

1. Open the records `hub` and `auth` and note their target and their comment.
2. Delete both. New requests then no longer get through at Cloudflare, at once.
3. Back home, close the door on the machine as well: it stayed as it was.

To put them back: add a record of the type CNAME for each name, with the same target and
comment, proxied. Without the comment the tools of the switch take it for somebody else's.
Delete them, don't switch them to "DNS only": what that does with a tunnel isn't
described.

#### The alarms

**Both `hub` entries.** Both red: the server or the machine is down; look at
`systemctl status animus-stack.service` and `docker ps -a` here. After a power cut the
unit may be `activating` for ten minutes. If it has `failed`, nothing starts by itself any
more: [these three commands](#initial-adoption-and-routine-commands). After a start the server
waits up to three minutes for a slow login before it answers. If the unit is active and
the `api` container has exited, the login took longer: `systemctl restart animus-stack.service`.
Only the public ones red: the way to it is broken, or closed by you: `/usr/local/lib/animus-door/door.py status`, then the home line
and Cloudflare's status. With the door closed, `hub public`, `login public` and the four
closed paths are all told; plain HTTP stays green, because Cloudflare refuses it first.

**`login public` alone, both `hub` entries green.** The server answers, but nobody can sign
in. A phone that signed in at the server itself (`ALKION_SYNC_SIGN_IN=oidc_code`) goes on
syncing; with `oidc` it doesn't, but keeps recording. The login is down, or the way to it through
the gate. Look here:

```sh
docker ps -a --filter name=ct-animus-auth
curl -s -o /dev/null -w '%{http_code}\n' "http://$(docker port ct-animus-auth-server-1 9000)/application/o/alkion-lan/.well-known/openid-configuration"
```

- A container has exited or isn't `healthy`: wait five minutes after a start, it may only be
  slow. Then `systemctl restart animus-stack.service`, never a `docker restart`. That takes
  up to ten minutes and stops the server meanwhile. It starts only when the login answers, so if
  the login stays broken, phones that still synced stop too. If it fails:
  [these three commands](#initial-adoption-and-routine-commands).
- All three are healthy, but the second command doesn't say `200`: the login's setup is
  damaged. `systemctl start alkion-lan-drift.service`, then
  `journalctl -u alkion-lan-drift.service -n 50`.
- It says `200`: the login is well, its part of the gate isn't. Compare the installed
  `/usr/local/lib/animus-door/Caddyfile` with `gate/Caddyfile`, then `door.py close` and
  `door.py open`. Still red: look at the record `auth` at Cloudflare.

**A closed place, while the public names answer.** Something is open that must not be, or
the refusal is no longer the gate's. [Close the door](#close-the-door), compare the installed
`/usr/local/lib/animus-door/Caddyfile` with `gate/Caddyfile`, run `gate/check-all.sh` on a
workstation, and open again when the cause is gone. **Plain HTTP** alone: look at the zone's
rules at Cloudflare; "Always Use HTTPS" there turns the refusal into a redirect.

**A new notice.** The message's condition shows the newest ID, and only that one: open the
project's list (`https://github.com/OWNER/REPO/security/advisories`, for
`goauthentik/authentik`, `caddyserver/caddy` or `cloudflare/cloudflared`) and **read every
notice newer than the ID in the settings**. Projects often publish several at once, and the
newest is not necessarily the worst. The `(INVALID)` in the message is part of the
condition. If one can be used without a login, update within 2 days or close the door
until you have; otherwise update within 2 weeks. One that doesn't touch this installation
is dealt with by reading it.

**Write the newest ID into the settings only when all of them are dealt with.** Until then
the alarm comes again every day and names the newest then. Change that project's line in
`gatus/.env` and create the monitor anew, on ct-mgmt:

```sh
cd /opt/stacks/ct-mgmt && docker compose up -d --force-recreate gatus
```

A restart is not enough: the settings are read when the container is created.

**A notice list.** Open the list in a browser
(`https://api.github.com/repos/OWNER/REPO/security-advisories`). Gone by itself after a
rate limit; a moved project needs a new address in `config.yaml`. Meanwhile read the
project's Security page by hand.

**The hourly report.** Telegram only says which of the two entries is bad. The reason is
under the entry on `http://status.lan` and in `journalctl -u animus-report.service -n 20`
here.

| Entry and reason | What to do |
| --- | --- |
| `failed sign-ins`: `too many failed sign-ins` | Ten or more in the last hour. From where, which name: in Authentik's admin pages, Events, filter "Login Failed", for wrong passwords and codes; names that no account has are not there, [list them](#names-without-an-account). Your own typing: it ends by itself. Somebody else: close the door. A refused **code** means that the password was right: [change it at once](#the-password-is-known-or-codes-are-refused). If your own right codes are refused, look there too. |
| `failed sign-ins`: `the login's event list can't be read` | `docker ps`: is `ct-animus-auth-postgres-1` up and healthy? |
| `report and setup check`: `the setup check failed` | `journalctl -u alkion-lan-drift.service -n 50` lists the differences. Just after a start of the machine: the check may have been faster than a slow start, so run it again first (`systemctl start alkion-lan-drift.service`). A change you don't know: close the door first. After the repair: `systemctl start alkion-lan-drift.service`. |
| … `the setup check has not run`, `… older than 26 hours` | `systemctl status alkion-lan-drift.timer`, then start the service once. |
| … `the setup check is unknown`, `… can't be asked` | Its units are gone or systemd doesn't answer: `systemctl daemon-reload`, `systemctl status alkion-lan-drift.service`. |
| … `the setup check is still running` | It takes seconds. `systemctl status alkion-lan-drift.service`. |
| `report and setup check`, no reason: no report | This machine or `animus-report.timer` is off, ct-mgmt can't be reached, the token differs (the journal then says `HTTP 401`), or the monitor didn't take the other half. |

#### The password is known, or codes are refused

Somebody who has the password but not the code app can't get in. But every wrong code
doubles the wait before the next one is looked at: ten make about nine minutes, twenty
about six days. The right code is refused for so long too, also yours. So do these in
order. `NAME` is the account's name; put it in everywhere.

Each command is there twice: for the machine itself, and as one line for another computer.

**1. Close the door:** [here is how](#close-the-door). Otherwise the wait comes back at once.

**2. Change the password.** It asks twice and shows nothing while you type. A lot of
technical lines come first. At the end it must say `Password changed successfully`.

```sh
docker exec -it ct-animus-auth-worker-1 ak changepassword NAME
```

```sh
ssh -t ct-animus docker exec -it ct-animus-auth-worker-1 ak changepassword NAME
```

If you use the old password anywhere else, change it there too.

**3. Lift the wait.** The last line must say `wait lifted, devices: 1`, or more if there are
recovery codes. With `no such account` the name is wrong.

```sh
docker exec -e WHO=NAME ct-animus-auth-worker-1 ak shell -c "import os; from authentik.stages.authenticator import devices_for_user; who = User.objects.filter(username=os.environ[\"WHO\"]).first(); found = [d for d in devices_for_user(who) if hasattr(d, \"throttle_reset\")] if who else []; [d.throttle_reset() for d in found]; print(\"wait lifted, devices:\", len(found)) if who else print(\"no such account, nothing changed\")" 2>&1 | grep -v '^{'
```

```sh
ssh ct-animus 'docker exec -e WHO=NAME ct-animus-auth-worker-1 ak shell -c "import os; from authentik.stages.authenticator import devices_for_user; who = User.objects.filter(username=os.environ[\"WHO\"]).first(); found = [d for d in devices_for_user(who) if hasattr(d, \"throttle_reset\")] if who else []; [d.throttle_reset() for d in found]; print(\"wait lifted, devices:\", len(found)) if who else print(\"no such account, nothing changed\")"' 2>&1 | grep -v '^{'
```

**4. End what is still signed in.** A new password doesn't do that: open browsers and the
phone go on. Leave this out if only codes were refused, because then nobody got in. Do it if
you see a sign-in that wasn't yours, or aren't sure. The phone then has to sign in again.

```sh
docker exec -e WHO=NAME ct-animus-auth-worker-1 ak shell -c "import os; from authentik.providers.oauth2 import models as m; who = User.objects.filter(username=os.environ[\"WHO\"]).first(); sets = [AuthenticatedSession.objects.filter(user=who)] + [t.objects.including_expired().filter(user=who) for t in (m.AuthorizationCode, m.AccessToken, m.RefreshToken)] if who else []; counts = [s.count() for s in sets]; [s.delete() for s in sets]; print(\"ended, sessions, codes, access, refresh:\", *counts) if who else print(\"no such account, nothing changed\")" 2>&1 | grep -v '^{'
```

```sh
ssh ct-animus 'docker exec -e WHO=NAME ct-animus-auth-worker-1 ak shell -c "import os; from authentik.providers.oauth2 import models as m; who = User.objects.filter(username=os.environ[\"WHO\"]).first(); sets = [AuthenticatedSession.objects.filter(user=who)] + [t.objects.including_expired().filter(user=who) for t in (m.AuthorizationCode, m.AccessToken, m.RefreshToken)] if who else []; counts = [s.count() for s in sets]; [s.delete() for s in sets]; print(\"ended, sessions, codes, access, refresh:\", *counts) if who else print(\"no such account, nothing changed\")"' 2>&1 | grep -v '^{'
```

Somebody who did get in could also have made a token or connected an app. This ends all
tokens, connected apps and open account pages, of everybody, and every phone that signed in at
the server itself. All data stays as it is; tokens have to be made again, other apps
connected again, those phones signed in again.

```sh
/usr/local/lib/animus-backup/compose.py --profile operator run --rm migrate db revoke-access
```

```sh
ssh ct-animus /usr/local/lib/animus-backup/compose.py --profile operator run --rm migrate db revoke-access
```

It must print one line with numbers, `api_tokens`, `app_connections` and `page_sessions` among
them; zeros are fine. No such line: nothing was ended, and `REFUSED:` says why, so leave the door closed.

**5. Open the door:** `/usr/local/lib/animus-door/door.py open`, or
`ssh ct-animus /usr/local/lib/animus-door/door.py open`. If you took the names away at
Cloudflare, [put them back](#close-the-door) too. Then sign in once with the new password. If
the page says that you should wait 15 minutes, do that: it takes ten tries in 15 minutes from
one connection.

Tried on 2026-12-23 with a throw-away copy of our login
(`local/animus-auth:2026.8.7-class-isolation-80cd4c66c08a`), its code app and our setup.
After nine wrong codes the right one was refused; right after step 3 it was taken. After step
2 the old password was refused and the new one taken, but the open browser and the app's
token went on; after step 4 neither did. `revoke-access` was not part of that.
`ops/check-report-events.py` runs steps 2 to 4 again as they stand here.

#### Lock a person out

For one person who must not get in any more: an account in the wrong hands, somebody who left,
a lost phone whose owner can't remove it. `PERSON` is the name they sign in with, or their ID
at the login:

```sh
/opt/stacks/ct-animus/ops/lock-person PERSON
```

```sh
ssh ct-animus /opt/stacks/ct-animus/ops/lock-person PERSON
```

**Switching the person off on Authentik's admin pages is not enough.** Their phone, tokens and
apps have their access from the server, which doesn't ask the login again: a phone goes on for
up to a year. The command does both halves, in this order: the login switches the person off
and ends what is open there; then the server ends their phones, API tokens, connected apps and
open account pages. Nobody else notices anything. What is already on a phone stays there.

**Only `LOCKED OUT, in the login and at the server.` in the last line means that it is done.**
It takes about half a minute, longer while a backup runs. A lost connection doesn't stop it, but
then you haven't seen the last line. Running it again is always safe.

| It says | What to do |
| --- | --- |
| `NOT FINISHED. The person can sign in again …` | The login didn't do its half; the server's is done. `docker ps`: does `ct-animus-auth-worker-1` run? Start the login as under [the alarms](#the-alarms), then run it again. If that takes long, [close the door](#close-the-door). |
| `NOT FINISHED. No new sign-in, but …` | The server didn't do its half; the line above says why. Run it again when that is put right. Until then the phone goes on, so if it can't wait, close the door. With `no such account` they never had one at the server, and nothing is left to end. If the reason begins with `usage:`, the server is too old for this command: end everybody's access with `revoke-access` as in [step 4 above](#the-password-is-known-or-codes-are-refused). |
| `NOT FINISHED. Neither half worked …` | Nothing is locked. Close the door first. |
| `NOT FINISHED. The server ended the access of this ID, but …` | An ID that only the server knows, its own for the account, or the person was deleted in the login. Deleted: nothing is left to do. Otherwise run it with the name they sign in with. |
| `NOT FINISHED. The login knows nobody with this ID, and …` | A wrong ID, or the server failed as well; the lines above say why. |
| `NOTHING WAS DONE …` | Not exactly one name, or not as root. Over `ssh`, a name with a space needs two pairs of quotes: `"'two words'"`. |
| `NOT LOCKED OUT. Nothing was done …` | The login's database doesn't answer, so a name can't be looked up. The ID works without it. |
| `NOBODY HAS THIS NAME …` | Look at the spelling. |

The IDs, to have them at hand before they are needed:

```sh
docker exec -e PGOPTIONS='-c default_transaction_read_only=on' ct-animus-auth-postgres-1 psql -X -U authentik -d authentik -c "SELECT username, uuid, is_active FROM authentik_core_user WHERE type = 'internal' ORDER BY username"
```

**After a restore of the login** from an older copy, everybody who was locked out since then is
switched on again, and old passwords and code apps are back.
[Step 10 of the restore](../backup/README.md#the-steps) says what to do for whom before the door
opens.

#### Let somebody in again

After somebody else had their account. All of it on the machine (`ssh ct-animus` first), in this
order. The person stays locked out until the last step, so you can stop anywhere and go on
later, or begin again. `PERSON` is the name they sign in with, in quotes if it has a space.

1. **Make sure that they are locked out**, at the server too. It must say `LOCKED OUT`, or
   `no such account` for the server's half:

   ```sh
   /opt/stacks/ct-animus/ops/lock-person PERSON
   ```

2. **A new password.** It asks twice and shows nothing; let the person type it if they are with
   you, because the sign-in page has no way to change it later. At the end it must say `Password
   changed successfully`.

   ```sh
   docker exec -it ct-animus-auth-worker-1 ak changepassword PERSON
   ```

3. **A new code app.** This removes every old code app, all recovery codes and the login's own
   API tokens, which switching off leaves in place, and makes one new code app. The last two
   lines are `removed …` and the new one's setup address, `otpauth://…`, shown this one time.

   ```sh
   docker exec -e WHO=PERSON ct-animus-auth-worker-1 ak shell -c "import os; from authentik.core.models import Token; from authentik.stages.authenticator import devices_for_user; from authentik.stages.authenticator_totp.models import TOTPDevice; who = User.objects.filter(username=os.environ[\"WHO\"], is_active=False).first(); old = [*devices_for_user(who, confirmed=None), *Token.objects.including_expired().filter(user=who)] if who else []; [o.delete() for o in old]; print(\"removed, code devices and tokens:\", len(old)) if who else print(\"nobody with this name is switched off, nothing changed\"); print(TOTPDevice.objects.create(user=who, name=\"Authenticator\", confirmed=True).config_url.replace(\"__to_replace__\", \"Animus\")) if who else None" 2>&1 | grep -v '^{'
   ```

   **The setup address is a secret: whoever has it can make the codes.** Show it to nobody but the
   person, and never put it into a file, a message or a log. In their code app they choose to
   enter a key by hand: the letters between `secret=` and `&`, time-based, six digits. The app
   then shows codes. Clear the terminal at once, with what can be scrolled back, or close its
   window. Address lost, or seen by somebody else: run this step again; the one before is void.

4. **Switch them on.** The last line must be `switched on`; it refuses somebody without a code app.

   ```sh
   docker exec -e WHO=PERSON ct-animus-auth-worker-1 ak shell -c "import os; from authentik.stages.authenticator_totp.models import TOTPDevice; who = User.objects.filter(username=os.environ[\"WHO\"], is_active=False).first(); ready = who is not None and TOTPDevice.objects.filter(user=who, confirmed=True).exists(); [setattr(who, \"is_active\", True), who.save(update_fields=[\"is_active\"])] if ready else None; print(\"switched on\" if ready else \"nothing changed: nobody with this name is switched off, or they have no code app\")" 2>&1 | grep -v '^{'
   ```

If step 3 or 4 shows nothing at all, it failed: see with `docker ps` that the login's database and
worker run, then do the step again.

They then sign in on the usual page, with the new password and a code from the new app, and on
each phone too. What was ended stays ended: sessions, phones, API tokens and connected apps. If the
page refuses the code, the key was typed wrong: begin again at step 1.

If their account was never in other hands, step 4 alone is enough: password and code app are the
old ones. Activate on Authentik's admin pages does the same, but doesn't look for a code app.

`ops/check-lock-person.py` goes this whole way with these commands: a throw-away login with our
setup, behind the real gate.

#### Names without an account

The sign-in page asks name and password together. There Authentik refuses a name that no
account has without writing an event; it only notes the name and the address in its
reputation table. This shows those of the last day, with the time of the first try (UTC):

```sh
docker exec -e PGOPTIONS='-c default_transaction_read_only=on' ct-animus-auth-postgres-1 psql -X -U authentik -d authentik -c "SELECT r.updated AS first_try, r.ip AS address, r.identifier AS name FROM authentik_policies_reputation_reputation r WHERE r.updated > now() - interval '1 day' AND NOT EXISTS (SELECT 1 FROM authentik_core_user u WHERE upper(u.username) = upper(r.identifier)) ORDER BY r.updated"
```

## Hourly report

`send-animus-report` counts the login's failed sign-ins of the last hour, read-only, in
Authentik's database, and takes the last result of `alkion-lan-drift.service` from systemd.
One number of two parts:

- **every wrong password and wrong code** of an account, from the event list;
- **every name without an account, once for each address** it comes from, in the hour of its
  first try. The same name from the same address is not counted again until the login has
  dropped its note, about a day after that first try; written in other letters it counts as
  another name. So many guesses at many names raise the alarm, many at one unknown name
  don't; none of them can get in.

Under ten is good for the one entry, a passed
check younger than 26 hours for the other; anything it can't find out is bad. The setup
check's entry goes last, and only when the monitor took the other one: it alone waits for
the report, so a missing report is one alarm. It sends no name, address or token, and the
token is never on a command line or in the journal. The way to ct-mgmt is plain HTTP inside
the home network.

Its address and token are in `secrets/report.env` (root, 0600), which the nightly copy
takes. To install, or again after a restore, as root from `/opt/stacks/ct-animus`
(`infra deploy` refuses this machine, so copy the `ops/` files here first):

```sh
install -m 0600 -o root -g root ops/report.env.example secrets/report.env   # not after a restore
# set REPORT_TOKEN in it to ANIMUS_REPORT_TOKEN of gatus/.env on ct-mgmt
install -m 0644 ops/animus-report.service ops/animus-report.timer /etc/systemd/system/
install -d /etc/systemd/system/alkion-lan-drift.timer.d
install -m 0644 ops/alkion-lan-drift-after-boot.conf /etc/systemd/system/alkion-lan-drift.timer.d/after-boot.conf
systemctl daemon-reload
systemctl restart alkion-lan-drift.timer
systemctl start alkion-lan-drift.service
systemctl enable --now animus-report.timer
systemctl start animus-report.service
journalctl -u animus-report.service -n 3   # "report sent: sign-ins good, setup check good"
```

The drop-in runs the setup check 3 minutes after a start of the machine as well, without
the timer's random delay: systemd forgets results at a restart, and the report would call
the check missing until midnight. In the first ten minutes after a start, a check that has
not run yet is no failure; an alarm of the check that was open before the restart can then
say "resolved" once and come back with the next report.

### Try each alarm once

Nothing here changes the server or the login. The monitor forgets its alarms when it is
created anew, so those ended that way send no "resolved".

| Alarm | How |
| --- | --- |
| the seven entries that use the public names | In `gatus/.env` set `ANIMUS_PUBLIC_DOMAIN=invalid.invalid`, create the monitor anew, wait 20 minutes, put the domain back. |
| the three notices | Set the three `ANIMUS_HANDLED_…` to `GHSA-0000-0000-0000`, create anew: told at once. Put them back. |
| the three notice lists | In `config.yaml` on ct-mgmt only: `sed -i 's/interval: 6h/interval: 1m/; s/api\.github\.com/api.github.invalid/' gatus/config.yaml`, create anew, wait 5 minutes, then copy the file from the repository back and create anew. |
| `hub at home` | The same way: `sed -i 's#hub.lan/healthz#hub.lan/alarm-test#' gatus/config.yaml`, wait 5 minutes, put the file back. |
| `failed sign-ins` | Here: `ops/send-animus-report --db-container no-such-container`, then `systemctl start animus-report.service` for the good one. |
| `report and setup check` | Here: `systemctl stop animus-report.timer`; told within 3 h 20 of the last report. Then `systemctl start animus-report.timer` and the service once. |

Closing the door once, as at the switch, shows the public entries with their real cause.

### Checks

```sh
python3 ops/test_send_animus_report.py     # the program, offline
python3 ops/check-report-events.py         # its count, and the guide's commands, in a real Authentik (Docker)
python3 ops/test_lock_person.py            # locking a person out, offline
python3 ops/check-lock-person.py           # the same in a real Authentik, with a stand-in for the server (Docker)
python3 ../ct-mgmt/gatus/check_animus.py   # every alarm in the real Gatus (Docker, PyYAML)
```
