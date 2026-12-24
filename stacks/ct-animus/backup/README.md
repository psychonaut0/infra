# Animus coherent backup — source tooling, commissioning pending

> **What protects ct-animus today (2026-12-22):** not this tooling. By the owner's decision the
> guest is in the plain fleet backup until it moves to a VPS: `host-export.sh` on proxmoxmain
> writes `animus.dump`, `authentik.dump` (both `pg_dump -Fc`), `private-config.tar.gz`
> (`.env`, `secrets/`, `/etc/animus-control`) and `machine-config.tar.gz` (the recovery check,
> the guard's settings, the drift check's units) to `/var/backup-export/ct-animus/`, and the nightly
> restic snapshot carries them as `host-cfg-main/ct-animus/`. Writers are not stopped, the two
> dumps are not taken at the same instant, the Authentik volumes and the API image are not
> included. The dumps carry no roles: the stack's own `db/init-*.sh` create them from the
> restored `.env` on a fresh start. How to restore, and what of it has been tried, is
> [below](#restore-from-the-nightly-copy).

## Restore from the nightly copy

The door stays closed until the last step. The machine needs the internet only for that step,
and a new machine for step 1. On 2026-12-23 somebody who had only this guide went through it
in a practice copy of the machine, with the real login and a year of made-up data: once on a
wiped machine, once on the same one with a destroyed database. Both times everything came
back. Not tried: making the container itself with its system, firewall, Docker and images (the
beginning of step 1).

| In the copy | What |
| --- | --- |
| `animus.dump`, `authentik.dump` | both databases |
| `private-config.tar.gz` | `.env`, all of `secrets/` with the settings of the gate and of the owner's commands, and `/etc/animus-control` with the old recovery number |
| `machine-config.tar.gz` | `/usr/local/libexec/animus-recovery-check`, `/etc/animus-ingress-guard/config.json`, `alkion-lan-drift.service` and `.timer` |

If a file is missing, that night's export fails and lacks the archive it belongs in; the
others are there. Not in the copy: the images, the stack's files and the installed tools,
which come from their archives and this repository, and the login's files in `/data`.

You need the four files, from `/var/backup-export/ct-animus/` on proxmoxmain or from the
[nightly snapshot](../../../docs/recovery.md) (`host-cfg-main/ct-animus/`), the owner's
password and code app of the day of the copy, and about an hour. All commands run **as root on ct-animus, in
`/opt/stacks/ct-animus`**, unless it says "on your computer". Steps 5, 7 and 8 can each be
run again. A command that was refused says why.

### The same machine with broken data

The machine is healthy, only its data is not. Take a copy from before the damage: each
night's export overwrites the last one on proxmoxmain, the snapshots keep the older ones.
Shut the door and stop the stack:

```sh
/usr/local/lib/animus-door/door.py close
systemctl stop animus-stack.service
umask 077
install -d -m 0700 /root/restore
touch /etc/animus-control/startup-hold
```

That is all you need of step 1. Now bring the four files to `/root/restore`, with the first
commands of step 2. Then this keeps what is on the machine, its settings included:

```sh
cd /root/restore && sha256sum *   # all four, the same sums as where they came from
docker stop ct-animus-app-postgres-1 ct-animus-auth-postgres-1
tar -czf /root/before-restore.tar.gz -C /var/lib/docker/volumes ct-animus_app-database ct-animus_auth-database \
  -C / opt/stacks/ct-animus/.env opt/stacks/ct-animus/secrets etc/animus-control
ls -lh /root/before-restore.tar.gz
```

**Only if the sums are the same and `tar` ended without an error**, remove the two databases:

```sh
docker rm ct-animus-app-postgres-1 ct-animus-auth-postgres-1
docker volume rm ct-animus_app-database ct-animus_auth-database
```

Go on with the rest of step 2. It brings that night's settings too. Before step 3, this names
the files that were changed since then (no word: none), for example by a new address of the
server; keep the right ones:

```sh
install -d -m 0700 /root/kept && tar -C /root/kept -xzf /root/before-restore.tar.gz opt etc
diff -q /root/kept/opt/stacks/ct-animus/.env .env
diff -rq /root/kept/opt/stacks/ct-animus/secrets secrets
```

In step 5 say `"the same machine, its old databases removed"`. `/root/before-restore.tar.gz` and
`/root/kept` hold every secret, so delete them when all is right.

### The steps

**1. The machine, with the door shut.** Keep the old machine off: two servers with one
identity must never run together. The container comes first, as in
[host reservation](../README.md#host-reservation-offline-creation-and-containment) and
[the guard](../network/README.md). The guard's four values are in the copy; on proxmoxmain:

```sh
tar -xzOf /var/backup-export/ct-animus/machine-config.tar.gz etc/animus-ingress-guard/config.json
```

Make no passwords, users or settings: they come from the copy. Then this stack's files. **On the
computer with this repository**, branch `master`, in its folder `stacks/ct-animus` (if step 3
refuses later, the settings may belong to an older state of it):

```sh
git archive HEAD | ssh root@192.168.3.20 'install -d /opt/stacks/ct-animus && tar -C /opt/stacks/ct-animus -xf -'
```

Then the five program images. The server's and the login's come from their saved archives with
`docker image load`, number 1 of [private delivery](../README.md#private-delivery-and-secrets).
Their IDs must be `API_IMAGE_ID` and `AUTH_IMAGE_ID` in the copy's `.env`. If an archive is lost, a
newly built image has another ID: then change name and ID there in step 2. The other three are
public; on ct-animus:

```sh
cd /opt/stacks/ct-animus
awk '/image: .*@sha256:/ {print $2}' docker-compose.yml gate/docker-compose.yml | xargs -n 1 docker pull
```

This puts the programs in their places and starts nothing. (The others that `ops/README.md`
lists belong to the backup below that is not in use.)

```sh
cd /opt/stacks/ct-animus
install -d /usr/local/lib/animus-backup /usr/local/lib/animus-door /etc/systemd/system/alkion-lan-drift.timer.d
install -m 0755 backup/bundle.py backup/lifecycle.py backup/compose.py /usr/local/lib/animus-backup/
install -m 0755 gate/door.py /usr/local/lib/animus-door/
install -m 0644 gate/docker-compose.yml gate/Caddyfile gate/tunnel.yml /usr/local/lib/animus-door/
install -m 0644 ops/animus-stack.service gate/animus-door.service ops/animus-report.service ops/animus-report.timer /etc/systemd/system/
install -m 0644 ops/alkion-lan-drift-after-boot.conf /etc/systemd/system/alkion-lan-drift.timer.d/after-boot.conf
systemctl daemon-reload
/usr/local/lib/animus-door/door.py status   # "CLOSED. It stays closed after a restart."
umask 077
install -d -m 0700 /etc/animus-control /root/restore
install -d -m 0700 -o 65532 -g 65532 /etc/animus-control/operations
touch /etc/animus-control/startup-hold
```

**2. The settings.** Bring the four files over. **On your computer**, or from the folder where
the snapshot was unpacked:

```sh
ssh root@192.168.3.2 'cd /var/backup-export/ct-animus && sha256sum *'
ssh root@192.168.3.2 'tar -C /var/backup-export/ct-animus -cf - animus.dump authentik.dump private-config.tar.gz machine-config.tar.gz' |
  ssh root@192.168.3.20 'tar -C /root/restore -xf -'
```

On ct-animus:

```sh
cd /root/restore && sha256sum *   # the same four sums
tar -C / -xzpf private-config.tar.gz opt/stacks/ct-animus
tar -C / -xzpf machine-config.tar.gz
tar -C /root/restore -xzpf private-config.tar.gz etc/animus-control
systemctl daemon-reload
cd /opt/stacks/ct-animus
ls -ld .env secrets   # .env: -rw-------, secrets: drwxr-x--- root 65532
```

The third `tar` lays the old recovery number beside the machine's own, never over it. If the
machine has a new address, change it now in **two** files: `CT_IPV4` in `.env`, and `ct_ipv4`
in `/etc/animus-ingress-guard/config.json`, where the second `tar` has put the old one. With a
wrong one there, SSH and Docker stay off after the next start. Leave the public address as it is.

**3. A new recovery number.** Never the old one, and only once:

```sh
cat > /etc/animus-control/recovery.env <<END
HUB_RECOVERY_MODE=enforced
HUB_RECOVERY_PROFILE=alkion-sync-v1
HUB_RECOVERY_GENERATION=$(cat /proc/sys/kernel/random/uuid)
END
chmod 600 /etc/animus-control/recovery.env
./check-config.py --inspect-image
```

Right: one line that begins with `PASS: secret-safe Compose; server at the PUBLIC address`.

If you did this again after step 5, the database still has the first new number and refuses
the second. Put the first one back into `recovery.env`: it is in the name of the folder that
this shows.

```sh
ls -t /etc/animus-control/operations/restore-*/prepare.receipt.json | head -1
```

**4. Both databases.** They start empty and make their roles from `.env`:

```sh
/usr/local/lib/animus-backup/compose.py up -d app-postgres auth-postgres
docker ps --format '{{.Names}}: {{.Status}}'   # again until both say "(healthy)"
docker exec -i ct-animus-app-postgres-1 pg_restore --single-transaction -U animus_admin -d animus < /root/restore/animus.dump
docker exec -i ct-animus-auth-postgres-1 pg_restore --single-transaction -U postgres -d authentik < /root/restore/authentik.dump
```

Right: `pg_restore` prints nothing, both times. Each dump goes in as a whole or not at all; an
error with `already exists` means that this database wasn't empty, and nothing was changed.

**5. Tell the database that it was restored.** Say between the quotes, in your own words, why
the old machine can't come back by itself; that is kept with the papers of this restore:

```sh
python3 backup/nightly_restore.py prepare --copy /root/restore --old-machine "switched off, onboot=0"
```

Right: `PREPARED. The database is closed, revision …`. Every right, API token, connected app
and page session has ended with that. Until it has run, step 6 refuses, because the database
and the recovery number disagree. The files are in `/etc/animus-control/operations/`, in a
folder with the new number. Keep them: the next restore needs them. If you load the dumps anew
later, run this step again, and step 7 too.

**6. Start while still closed.** It can take ten minutes:

```sh
rm /etc/animus-control/startup-hold
systemctl reset-failed animus-stack.service   # an error here means nothing
systemctl enable --now animus-stack.service
docker ps --format '{{.Names}}: {{.Status}}'
```

Right: no error, and five containers are up. The server runs and gives no personal data to
anyone. If it failed, or a start failed earlier, that is remembered and the next one refuses.
Put right what was wrong, then:

```sh
/usr/local/lib/animus-backup/compose.py operator-resume
systemctl start animus-stack.service
```

**7. Open the database.** The server still gives nothing to anyone, because no right is left:

```sh
python3 backup/nightly_restore.py open
```

Right: `OPEN, revision …`.

**8. The owner signs in at home and gives the rights back.** The way goes through the
machine and the Proxmox host. A sign-in on the public page is refused here. Password and code
app are the ones from the day of the copy, also if you changed them since. If you no longer have
those, first do [Let somebody in again](../ops/README.md#let-somebody-in-again) for yourself; its
commands need no sign-in. **On your computer**, in two terminals that stay open:

```sh
ssh -N -L 43819:127.0.0.1:43819 root@192.168.3.20   # ct-animus
```

```sh
ssh -N -D 127.0.0.1:1080 root@192.168.3.2           # proxmoxmain
```

On ct-animus:

```sh
python3 ops/owner-token.py sign-in --out /etc/animus-control/operations/owner.token
```

It prints an address and waits five minutes. **On your computer**, in a third terminal, with
that address between the quotes (`brave` or `google-chrome` in the place of `chromium` do too):

```sh
chromium --no-first-run --user-data-dir="$(mktemp -d)" --proxy-server=socks5://127.0.0.1:1080 'ADDRESS'
```

Sign in. The browser then says `Done. You can close this window.`, and ct-animus says
`SIGNED IN`. Go on at once: the rights can only be given in the first five minutes after the
code.

```sh
python3 backup/nightly_restore.py rights --owner-token /etc/animus-control/operations/owner.token
```

It shows which app had which rights and asks for each one; answer `yes` for Alkion. Right:
`GIVEN BACK: Alkion`. If it says `reauthentication_required`, end the token, sign in and run
it again. At the end, always:

```sh
python3 ops/owner-token.py end /etc/animus-control/operations/owner.token
```

Then close the two terminals. API tokens and connected apps don't come back; they are made
anew on the account page.

**9. Look.** The account pages answer only at the public address, so look at the counts of
the restored database, and let the daily check run:

```sh
docker exec ct-animus-app-postgres-1 psql -X -U animus_admin -d animus -c "SELECT relname AS what, n_live_tup AS about_how_many FROM pg_stat_user_tables WHERE n_live_tup > 0 ORDER BY 2 DESC LIMIT 15"
systemctl start alkion-lan-drift.service
journalctl -u alkion-lan-drift.service -n 3 --no-pager
```

Right: the first rows count in the hundreds or thousands, and the check says
`PASS: alkion-lan matches alkion-lan.yaml`.

**10. The door last, and the two timers.** **The copy brings back the login of its own day:
who was switched on, and which password and code app they had.** Go through everybody for whom
that changed since, yourself too. First, whoever is [locked out](../ops/README.md#lock-a-person-out)
today, or was deleted in the login since. Do this for each of them, until it says `LOCKED OUT`:

```sh
ops/lock-person PERSON
```

For two kinds of people it can't say that, and the door may open all the same:

- **No account at the server in this copy.** The first half says `done`, the second
  `no such account` every time, and the last line is `NOT FINISHED. No new sign-in …`. That is
  enough here: step 5 has ended everything the server had given, so only the login counted.
- **Not in this copy at all:** `NOBODY HAS THIS NAME`, with the name spelled right. They can't
  sign in, so nothing is left to do.

After any other last line the door stays closed.

Then everybody who may sign in today, but had something changed since the copy, also before the
door opens:

- **A new password and a new code app**, because somebody else had the account: the old ones work
  again. Do all of [Let somebody in again](../ops/README.md#let-somebody-in-again) once more.
- **Only a new password**, because somebody else knew it: steps 2 to 4 of
  [The password is known](../ops/README.md#the-password-is-known-or-codes-are-refused) once more.
- **Locked out and let in again with the old ones**, for example after a lost phone: nothing,
  except if the copy is from the time in between. Then they are switched off in it, and step 4 of
  Let somebody in again switches them on.

If you did that for yourself in step 8 already, it is done.

Then:

```sh
/usr/local/lib/animus-door/door.py open   # "OPEN, connected to Cloudflare. It opens again after a restart."
systemctl enable --now alkion-lan-drift.timer animus-report.timer
systemctl list-timers alkion-lan-drift.timer animus-report.timer
```

Both timers must be listed: the daily check, and the hourly report to the home monitor. A new
machine doesn't start by itself yet. **On proxmoxmain:** `pct set 117 --onboot 1`.

If the door doesn't open, for example with `tunnel does not run`, all the rest is restored all
the same, and it goes on trying by itself, also where it says `Close the door`; `door.py close`
ends that. Look whether the machine has internet, and whether the tunnel with this ID is still
there in Cloudflare's dashboard, under Networks > Tunnels:

```sh
curl -sI https://www.cloudflare.com | head -1   # any answer will do
python3 -c 'import json; print(json.load(open("secrets/tunnel-credentials.json"))["TunnelID"])'
```

If it was deleted: `cloudflared tunnel create NAME` on your computer makes a new one and its
credentials file, which goes [in the place of the old one](../README.md#private-files). Both names
must then point to `<the new ID>.cfargotunnel.com`; keep their comment. Then `open` again.

The phone will usually ask for a new sign-in, because it has renewed its old one since the
copy was made. What it recorded stays on it. It sees by the new number that the server was
restored and starts as on a first connection: what it recorded after the copy goes up again,
and what was deleted on it after the copy comes back. After a minute or two its Profile page
says `Last synced` with the time; `Sync now` there makes it try at once.

When all is right, delete the copy, which holds every secret: `rm -r /root/restore`.

Step 8 needs the real strong policy in `strong-auth-policy.commands.json`, so it works from
the switch to the public address on. Before the switch the placeholder is there, and no
command that needs a strong sign-in passes. The rights could then only come back with
`db grant-app --mode recovery`, whose allowance has to be in the record of step 5. That needs
a sign-in before step 5, while the guarded start still refuses, so this guide doesn't cover it.

`db recovery-review` is no step of this. It decides about single old changes that a phone or
app reports as uncertain. The fields of all files are described in the server's recovery
guide, `docs/development/recovery-control.md` of the Animus repository.

## Coherent backup (not in use)

`capture.py` isn't installed on the machine. It refuses to run while the gate is there: the
gate's container is a foreign one in the stack's network `ct-animus_gate`, and `capture.py`
allows none. Before it is used, it has to learn the gate, and `config_sources` needs the
files in `secrets/`. Closing the door before a capture also satisfies it.

This is the capture and bounded restore mechanism. Source tests do not
qualify the owner installation, provider repair, old-host fencing, client recovery,
key custody, alerts or an encrypted off-host copy. Nothing here opens recovery.
The legacy workout/PowerSync and other fleet paths are unchanged.

## Capture boundary and inventory

`capture.py` accepts only the configured Compose project, one running container
per API, Authentik server/worker and both PostgreSQL services, no foreign network
peer, no database host port and internal-only database networks. Every provider
volume consumer (including stopped containers on other networks and overlapping
bind mounts) must be an approved owner with the exact mount topology. Rechecks
after writer stop and immediately before each copy retain the hold on uncertainty. Stopped operator
migration containers are excluded. It records each exact image ID/reference, the
private API source revision and actual logical-dump versions; images themselves
are not archived. Keep those exact pinned images/rebuild inputs separately
available. A revision string is operator input, not proof of source provenance.

Before touching writers, the capture checks space (including a runtime reserve),
then persists `capture-hold.json`, disables writer restart policies and stops all
API response owners and Authentik writers with a bounded drain. A SIGKILL/OOM or
remaining client connection fails capture. BOTH custom-format logical database
dumps and BOTH `pg_dumpall --globals-only` files, including roles/password hashes,
come from the resulting quiet boundary. Live PostgreSQL volumes are never copied.
Auth `/data`, `/templates`, `/certs`, explicit private configuration/secrets,
blueprints/init scripts and the capture implementation come from that same hold.
Provider signing/encryption/recovery state lives in its DBs/files and secret key;
all are mandatory. External tablespaces, linked/special files, extra writers and
additional services need a reviewed format extension and currently fail closed.

The manifest lists all required payloads, lengths and SHA-256 values. Partial
outputs cannot pass verification or stream to ct-backup. Failure after holding
leaves the durable hold and restart policies for private operator inspection.
A verified complete **local** capture may resume the exact writers it stopped;
it is still unprotected until the separate B2 snapshot is verified. Nightly
capture performs no recovery generation transition, grant revocation or factor
replacement. Restart policies are containment, not an unbypassable host fence:
manual Docker/Compose commands and other supervisors must respect the hold.
Response owners require `restart: "no"` and the shared
[guarded lifecycle](../ops/README.md). Capture resume rechecks unchanged external
authority, exact IDs/environment/images, private DB-status adapter and independent
startup/stop holds under the capture lock; it never reinstates an automatic
restart policy. Provider health must become ready before the API is started.
Failed/interrupted resume drains owners and retains the hold.

## Independently held generation

Keep `/etc/animus-control/recovery.env` outside the stack and backup sources,
root-owned 0600, with exactly:

```
HUB_RECOVERY_MODE=enforced
HUB_RECOVERY_PROFILE=<alkion-sync-v1 or native-workout-v1>
HUB_RECOVERY_GENERATION=<canonical nonzero lowercase UUID>
```

The profile is one of those two names; `alkion-sync-v1` is configured. It must
equal `HUB_RECOVERY_PROFILE` in `docker-compose.yml`: `check-config.py`, the
lifecycle gate and capture refuse an API whose mode, profile or generation differs
from this file.

The API consumes its existing environment variable. Deployment must supply this
external control independently, refuse a capture hold before `compose up`, and
never obtain generation authority from an extracted stack `.env` or pointer.
Capture excludes the file, removes generation assignments from saved stack.env,
and retains only `prior_generation` metadata in the manifest. That predecessor is
never boot authority. Restore requires a different freshly held G; automatic
restoration of the external file is unsupported. Restored artifacts stay inactive.

## Reviewed installation, not performed by these files

Install the Python files together at `/usr/local/lib/animus-backup/`, root-owned
and nonwritable by service users; executables need mode 0755. Do not install Python
bytecode or an output/spool directory under the backed-up code tree. Place the
reviewed `capture.json` on ct-animus and `collector.json` on ct-backup under
`/etc/animus-backup/`, root-owned 0600. Replace every example identity/path with
verified inputs. Reserve 1 GiB initially on each runner; observed capacity is not
a guarantee. Staging, previous captures, fleet size and temporary restore space
also consume capacity; the disk guard may close capture rather than fill a disk.
Install and independently retain the separately reviewed private status adapter
and source hash as described in [operations](../ops/README.md); it is needed for
both a normal start and capture resume and is not supplied by this public repo.

The ct-backup public key keeps its existing forced-command dispatcher. Only on
ct-animus set `ALLOW_ANIMUS_COHERENT=1` in `/etc/backup-dispatch.conf`; leave its
rsync, generic volume export and unrelated dump switches disabled. The only new
capture command is the exact literal `animus-coherent-capture`, without caller
paths or arguments. The same gate permits the fixed read-only
`animus-operational-status` command. Pin the guest SSH host key in ct-backup's known_hosts via an independent
management channel; the collector rejects unknown/changed keys. Never broaden SSH
or firewall access to make a workstation probe work.

After deployment review, an explicit `/etc/animus-backup/enabled` marker activates
the three narrow ct-backup hooks. Animus is intentionally absent from the generic
fleet CT lists. Failure to capture Animus does not prevent the existing fleet
snapshot; the subsequent Animus protect step fails the overall job and its
existing failure alert. Only `restic-copy.py protect` writes a green Animus status,
after a unique B2 snapshot and reading **every** payload back by full snapshot ID
and checksum. No `latest` selector is accepted. A local repo rehearsal is never
accepted by `protect` as off-host protection. Existing fleet success cannot refresh
Animus state. `animus.json` has `.protected == true` only after verified completion;
its timestamp is the source capture start, not upload time. Its age limit is 24h.
The existing 15min freshness timer checks it separately. Configure a separate
Gatus check on `http://backup.lan/animus.json` requiring `[BODY].protected == true`;
alert receipt remains an independent live acceptance gate. Missing/unconfigured
status must fail that monitor. No deployed alert is claimed by this source.

## Supported bounded restore

1. Fence the old host, ingress, database routes/credentials and boot control;
   independently retain evidence. Keep the replacement ingress, API, provider
   writers/jobs and proxy absent. Generate/retain fresh G outside the backup.
2. Select an exact 64-character restic snapshot ID and independently retained
   manifest SHA-256. `restore.py fetch --snapshot ID --manifest-sha256 SHA
   --source-path /var/backup-staging/animus --destination EMPTY_NEW_PATH` restores
   only that bundle into a new private directory and verifies every checksum and
   archive member before any database import. A wrong ID/hash or incomplete
   inventory fails. Secrets remain in this private artifact directory.
3. Provision ONLY two disposable PostgreSQL containers on a new internal network,
   with the manifest's exact image IDs, no published ports, no other peers and a
   different `animus-restore-*` Compose namespace. Initialize each with the sole
   non-system role `animus_restore_operator` and no application DBs. Do not run the
   normal init scripts: the logical bundle supplies roles/password hashes/DBs.
   Target JSON has `project` and `databases.app/auth`, each with `container` (full
   inspected ID) and `admin: "animus_restore_operator"`.
4. Root-private old-host fence JSON binds `generation`,
   `backup_manifest_sha256`, `old_host_fenced: true`, and `evidence_sha256` to actual
   independent evidence. A boolean does not manufacture proof; the operator and
   independent review own its truth. `restore.py import-databases --bundle PATH
   --manifest-sha256 SHA --target JSON --external-control FRESH_ENV
   --old-host-fence JSON` verifies BOTH blank targets before restoring globals
   followed by DBs. A partial failure requires discarding both disposable targets
   and starting empty; never retry over partially restored state.
5. `restore.py stage-files --bundle PATH --manifest-sha256 SHA --destination
   EMPTY_NEW_PATH` stages provider files and private config into empty inactive
   destinations. Run as root to preserve recorded UID/GID; an unprivileged rehearsal
   explicitly records ownership as unpreserved. Do not boot extracted
   configuration, restore an old external control file or start Authentik early.
   Wire provider mounts only after independently reviewing the staged ownership, pinned
   images and external fresh control. Importing DBs is not a complete recovery claim.
6. Use the separately reviewed typed `db recovery-prepare` with fresh G and the
   exact manifest, staying closed. Repair the SAME provider principal, revoke old
   sessions/access/refresh credentials, replace factors/recovery codes and verify
   normal strong login. Reconcile off-host restrictions, deletion/writer fences
   and old/offline clients/receipts before typed reviewed open. Grants come after it,
   as in steps 7 and 8 above: while closed only a grant or reader registration that
   the preparation allows is accepted. Never use production SQL to bypass these controls. This
   tool has no open command, provider reset or implicit owner bootstrap.

The mechanism supports only an empty isolated target with pinned versions.
Restoring over a live host, whole-image archives, hot PG copies, raw rsync, an
unfenced prior host, stale G, missing repair evidence and automatic reopen are
unsupported. Owner manual independent key custody and real-phone acceptance stay
pending. The synthetic campaign below proves only its explicitly observed scope.

## Checks and campaign gate

`python3 stacks/ct-animus/backup/test_backup.py`, `test_lifecycle.py` and
`test_nightly_restore.py` beside it use deterministic fakes only.
Run it through private `scripts/run-check`. The next checkpoint is independent
source review, followed by explicit coordinator permission for the prepared
namespace-only local synthetic campaign. No script here has been deployed and no
B2/upload/Telegram/production DB action is part of source verification.
