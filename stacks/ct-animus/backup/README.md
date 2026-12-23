# Animus coherent backup — source tooling, commissioning pending

> **What protects ct-animus today (2026-12-22):** not this tooling. By the owner's decision the
> guest is in the plain fleet backup until it moves to a VPS: `host-export.sh` on proxmoxmain
> writes `animus.dump`, `authentik.dump` (both `pg_dump -Fc`), `private-config.tar.gz`
> (`.env`, `secrets/`, `/etc/animus-control`) and `machine-config.tar.gz` (the recovery check,
> the guard's settings, the drift check's units) to `/var/backup-export/ct-animus/`, and the nightly
> restic snapshot carries them as `host-cfg-main/ct-animus/`. Writers are not stopped, the two
> dumps are not taken at the same instant, the Authentik volumes and the API image are not
> included, and a restore has not been rehearsed. The dumps carry no roles: the stack's own
> `db/init-*.sh` create them from the restored `.env` on a fresh start. Restoring means: put the
> private settings back, let both databases initialise empty with the API and Authentik stopped,
> load each dump with `pg_restore`, then follow the Animus recovery procedure for a restore
> (new generation, grants given again). The whole order is
> [below](#restore-from-the-nightly-copy).

## Restore from the nightly copy

The door stays closed until the last step, and nothing here needs the internet. The order
of steps 4 to 8 was rehearsed on 2026-12-23 with the real server program, a throw-away
database and a made-up login; the whole on a real copy, with Authentik, not yet.

| In the copy | What |
| --- | --- |
| `animus.dump`, `authentik.dump` | both databases |
| `private-config.tar.gz` | `.env`, all of `secrets/` with the settings of the gate and of the owner's commands, and `/etc/animus-control` with the old recovery number |
| `machine-config.tar.gz` | `/usr/local/libexec/animus-recovery-check`, `/etc/animus-ingress-guard/config.json`, `alkion-lan-drift.service` and `.timer` |

If a file is missing, that night's export fails and lacks the archive it belongs in; the
others are there. Not in the copy: the images, the stack's files and the installed tools,
which come from their archives and this repository, and the login's files in `/data`.

1. **Keep the old machine off.** Two servers with one identity must never run together. On
   the new one install the stack, its tools and the gate's files, and keep the door shut:
   `door.py status` says CLOSED. Create `/etc/animus-control/startup-hold`.
2. **Settings.** Put `.env`, `secrets/` and the files of `machine-config.tar.gz` back with
   their owners and modes, and change what is new, such as the machine's address. Leave the
   public address as it is. Leave the copy's `/etc/animus-control` unpacked somewhere else.
3. **A fresh recovery number.** Write a new UUID as `HUB_RECOVERY_GENERATION` to
   `/etc/animus-control/recovery.env`, never the old one. Note the old one from the copy's
   `recovery.env`: step 5 needs it. Then `check-config.py --inspect-image`.
4. **Both databases.** Start only them, empty, with
   `compose.py up -d app-postgres auth-postgres`: the first start makes the roles from
   `.env`. Then load each dump with `pg_restore`, `animus.dump` as `animus_admin` and
   `authentik.dump` as `postgres`.
5. **`db recovery-prepare`** through `compose.py --profile operator run --rm migrate`. It
   needs no sign-in, but these files:
   - a manifest of the copy's files with their SHA-256. The nightly copy has none: write one
     and keep it.
   - the preparation record: `kind` `restore`, `never_opened` false, `generation` the fresh
     number, `previous_generation` the old one, `allowances` an empty list. Without the old
     number, or with a wrong one, the command refuses.

   Until it has run, the guarded start refuses, because database and recovery number
   disagree. It closes the database and ends every right, reader, API token, connected app
   and page session.
6. **Start while still closed.** Remove the startup hold and start `animus-stack.service`.
   The server runs and gives no personal data to anyone.
7. **`db recovery-open`** with the repair record and the revision that step 5 printed. No
   sign-in either. The server is open now and still gives nothing to anyone, because no
   right is left. A normal grant only works from here on, not before.
8. **The owner signs in at home and gives the rights back,** at `http://auth.lan` over the
   operator's way through the Proxmox host. A sign-in on the public page is refused by the
   commands. They ask the login directly inside this machine, so this works without
   internet. For each app of the owner's, such as Alkion: `db grant-app` in its normal mode,
   once to prepare, then to execute with a fresh token. API tokens and connected apps don't
   come back; they are made anew on the account page.
9. **Look:** the owner's data at home, and that the drift check passes.
10. **The door last:** `door.py open`. The credentials of the tunnel are in the copy. The
    phone signs in again.

Step 8 needs the real strong policy in `strong-auth-policy.commands.json`, so it works from
the switch to the public address on. Before the switch the placeholder is there, and no
command that needs a strong sign-in passes: the normal grant is refused. Then the grant must
be part of the preparation: before step 5 start the login too, and the owner signs in;
`db grant-app --mode recovery` prepares the grant and prints its allowance, that allowance
goes into the record's list, and the grant is executed with `--preparation-file` before
step 7.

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

`python3 stacks/ct-animus/backup/test_backup.py` and
`python3 stacks/ct-animus/backup/test_lifecycle.py` use deterministic fakes only.
Run it through private `scripts/run-check`. The next checkpoint is independent
source review, followed by explicit coordinator permission for the prepared
namespace-only local synthetic campaign. No script here has been deployed and no
B2/upload/Telegram/production DB action is part of source verification.
