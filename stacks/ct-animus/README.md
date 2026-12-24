# ct-animus — LAN commissioning (synthetic, or the owner-commissioning profile)

API and identity only, in a new unprivileged Debian 13 CT. **Personal-data opening
is CLOSED** unless the owner deliberately selects the
[owner-commissioning profile](#owner-commissioning-profile), which is limited to
owner-only LAN workout data. This descriptor and its checks do not provision or qualify a host.
Use temporary HTTP `.lan` origins through the existing stock central Caddy and
Pi-hole; existing Tailscale subnet routes can carry remote traffic. HTTP sends
credentials/data unencrypted on the LAN. Use synthetic accounts and bytes only,
except under the explicit owner-commissioning profile.
Public names over HTTPS come through [the door](#the-door-to-the-internet), a
separate project that stays closed until the owner opens it.

No source checkout or public image registry is needed on the CT. No Atlas,
summary worker, purge, Redis, Docker socket or legacy workload is included, and the
tunnel is not part of this guarded stack.
See the [scoped plan](../../docs/superpowers/plans/2026-10-30-ct-animus-private-hosting.md)
and [new CT checklist](../../docs/new-ct-checklist.md).

## Pins and application compatibility

Verified against upstream on 2026-10-30:

| Input | Pin and reason |
| --- | --- |
| Authentik | Operator input `AUTH_IMAGE` plus `AUTH_IMAGE_ID`: a privately loaded `local/animus-auth:<tag>` image recorded by image ID, like the API, and never pulled. The upstream base is `2026.8.7`, OCI index `sha256:1675a017c46ba7f4f15333aeafeeb64538c581673bcbcd36af872cdf7de4e7f7` (looked up 2026-12-23; before `2026.8.5`); which reviewed build to load is an operator decision outside this repository. |
| PostgreSQL | `17.11-bookworm`, OCI index `sha256:839fbb5a4942a7758dd93e18b42ea5649807491a0545b5eeeb8f0b8bb11857a5`; supported patch on existing major 17, replaces rehearsal `17.6`. |
| API | Operator supplies a private `local/animus-api:sha-<revision>` tag, exact local image ID and archive checksum from the qualified non-root production build. The configured recovery profile `alkion-sync-v1` needs an image that supports it; `native-workout-v1` is the rollback profile. |

Sources: [Authentik release notes](https://docs.goauthentik.io/releases/2026.8/),
[official versioned Compose](https://goauthentik.io/version/2026.8/lifecycle/container/compose.yml),
[Authentik configuration](https://docs.goauthentik.io/install-config/configuration/),
[PostgreSQL release notes](https://www.postgresql.org/docs/release/),
[Docker Official PostgreSQL image](https://hub.docker.com/_/postgres).
Authentik supports PostgreSQL 14–18 and no longer needs Redis. The official
Compose mounts a Docker socket for managed outposts; none are needed here, so
this stack omits it and runs both Auth processes as UID 1000.

The API must explicitly support an exact, opt-in LAN-HTTP OIDC trust policy.
The required new switch is `HUB_OIDC_PRIVATE_HTTP_ORIGIN=http://auth.lan`
(bound to `LOGIN_FQDN` by Compose); empty/unset disables private HTTP trust.
The earlier API accepted plain HTTP only on loopback; this deployment cannot
work around that by inventing a different issuer. A registry example does not
prove compatibility. Until a reviewed compatible image/configuration is supplied,
leave the `commissioning` profile stopped. The static commissioning blueprint
selects public client/application `alkion-lan`, its exact development callback and
standard provider fields. Default flows, PKCE enforcement, recovery and any
production registration remain unqualified; no admission follows from this file.

Recovery profile `alkion-sync-v1` is configured; `native-workout-v1` remains
accepted for rollback. Under `alkion-sync-v1` the API refuses to start without
`HUB_ALKION_SYNC_SERVER_ID`, `HUB_ALKION_SYNC_SERVER_NAME` (from
`ALKION_SYNC_SERVER_ID` and `ALKION_SYNC_SERVER_NAME` in `.env`),
`HUB_ALKION_SYNC_OIDC_ISSUER` and `HUB_ALKION_SYNC_OIDC_CLIENT_ID`. Compose binds
the last two to the `alkion-lan` provider, at the old address unless
`ALKION_SYNC_OIDC_ISSUER` names the public one; `check-config.py` checks the server ID
and name rules and that issuer and client ID equal the registry provider.
`HUB_ALKION_SYNC_SIGN_IN` is [a choice](#the-apps-sign-in) with a default.
`native-workout-v1` ignores all five, so they stay set after a
[rollback](ops/README.md#profile-change-and-rollback).

## Host reservation, offline creation and containment

Proposed envelope: 2 vCPU, 6144 MiB RAM, 1024 MiB swap, 32 GiB SSD rootfs,
with `memory.high=5 GiB` below the 6 GiB hard cap. Re-measure actual available
memory/storage plus concurrent guest peaks; configured guest limits and inventory
documents do not establish capacity. Confirm unused VMID through cluster inventory.
Address reservation/collision review gates network connection, not offline creation.
An absent neighbor entry or unanswered ping does not reserve an address.

`provision-host.sh` runs on the intended Proxmox node as root, supplied exported
`TARGET_NODE`, `VMID`, `CT_IPV4`, `CT_GATEWAY`, `PRIVATE_DNS_IPV4`, `PROXY_IPV4`,
`BACKUP_IPV4`, `ADMIN_CIDR`, `TEMPLATE` and `SSH_PUBLIC_KEY_FILE` values.
All addresses must be private IPv4; administration is a deliberately selected
CIDR at least `/24` in specificity, preferably a workstation `/32`. The template
must be an already cached Debian 13 amd64 image. The script refuses any existing
VMID and never enables or modifies cluster/host firewalls.

```sh
./provision-host.sh --preflight
# Only after resource and disconnected-bootstrap safety review:
RESOURCE_PEAK_REVIEWED=yes ISOLATED_BOOTSTRAP_REVIEWED=yes \
./provision-host.sh --create-stopped
```

Creation leaves the guest **stopped, onboot=0, net0 link_down=1**. Only the parent
operator may create/start/connect it. A console-only bootstrap masks all network
listeners and container runtimes before any network connection. After address
reservation the guest may connect for package egress, install its own nftables
guard, and enable key-only SSH only after exact live-rule verification. Docker
remains masked until the guard's positive/negative source probes pass.

Follow the full [guest network runbook](network/README.md), including restart,
reboot and failed-guard tests. The guard runs before Docker's DNAT for IPv4 and
explicitly denies uplink IPv6. It owns only a guest-local table and has persistent
systemd dependencies for SSH/Docker. It must work inside the unprivileged LXC;
missing kernel capability keeps deployment blocked, with no fallback to a weaker
INPUT-only firewall or shared fleet firewall activation.

Install Docker from the established signed Debian repository **while runtime
units remain masked**. CA roots, curl, jq, Python 3 and **rsync** are installed
by bootstrap. Install the infra CLI using the existing LAN mirror. Keep source
and build tools off the CT. No TUN or local Tailscale daemon is required.

## Private delivery and secrets

1. On the build workstation, create the existing qualified production API image
   with only allowlisted build inputs, tag it with its exact revision and record
   `docker image inspect` ID/user (`65532:65532`), config/schema revision and source
   revision privately. Export with `docker image save`, checksum the archive,
   transfer over SSH and verify the checksum before `docker image load` on the CT.
   Re-check the loaded image ID/user. Do not use `docker export`, a registry push
   or a source checkout on the guest. Retain the prior archive/identity for recovery.
   Deliver the reviewed Auth image the same way: `docker image load`, tag it
   `local/animus-auth:<tag>`, and record its ID as `AUTH_IMAGE_ID`.
2. Copy this deployment directory to `/opt/stacks/ct-animus`. Copy `.env.example`
   privately to `.env`, mode 0600. Replace every placeholder; use separate
   `openssl rand -hex 32` outputs for the four DB credentials and
   `openssl rand -hex 64` for the Auth secret. Never capture these outputs in
   evidence/logs. The API accepts a URL, so these passwords intentionally need no
   URL escaping. `.env` is not shell code: do not source it or export its contents.
3. Create a private `secrets/` directory and two exact OIDC registries, one for the
   API (`oidc-trust.json.example`; before the public address it is the same as the
   other) and one for the operator commands (`oidc-trust.commands.json.example`),
   only after provider registration is agreed. On the CT, mode 0600 and owner
   `65532:65532` for the registry; parent directories must be traversable by that
   UID (for example 0750 with group 65532). The registry mount is read-only.
   Keep the provider's real signing keys and bootstrap/recovery credentials private.
   Separately deliver the actual privately qualified strong-auth policy as
   `STRONG_AUTH_POLICY_FILE` and, for the commands, as
   `COMMANDS_STRONG_AUTH_POLICY_FILE`, also owner `65532:65532` and mode 0600. Each
   binds its own file read-only at `/run/animus/strong-auth-policy.json` and selects
   it with `HUB_STRONG_AUTH_POLICY_FILE`. The two name the provider of their own
   registry and otherwise carry the same policy ID, start and evidence hash. No API trust-policy content or production
   qualification receipt is supplied by this repository. At the old address both files
   hold the placeholder; the real policy ID, start and evidence hash come with the
   public one ([the table](#the-servers-address)).
4. Use `python3 check-config.py` for secret-safe validation; once the images are
   loaded, use `python3 check-config.py --inspect-image`, which checks both recorded
   image IDs with `docker image inspect` (and the API's non-root user). These never print the
   rendered Compose environment. Do not paste `/usr/local/lib/animus-backup/compose.py config`, container
   inspect output, bearer tokens or provider challenge logs into public records.
   The strong-policy checks validate file ownership, mounts and that both files
   belong to their registry and to each other. They do not
   qualify authentication. Supported private API/CLI
   policy validation and actual recent strong-owner positive/negative evidence
   remain required before grants or opening; DNS/liveness preflight cannot replace them.

Compose explicitly selects environment values rather than passing all of `.env`
to every container. Docker administration still grants access to process secrets;
restrict it to trusted operators. The two databases have independent volumes and
bootstrap secrets. DB network traffic stays on an internal Docker bridge without
TLS and no host-published database port.

## Synthetic startup, migrations and roles

All supported operator Compose commands below use the guarded launcher installed
from [backup/](backup/README.md). It refuses a durable capture hold and requires
independently held enforced recovery control at `/etc/animus-control/recovery.env`.
Install the launcher before commissioning; never restore that control from a stack
backup. Direct Docker/Compose commands remain administrator authority and bypass
the supported hold contract.

The launcher accepts only two of the forms below: starting the two databases, and the
`migrate` container with its commands. It answers every other one, such as the first start
of the login, with `operator launcher blocked`. On a new machine without real data, run
those with plain `docker compose` from this folder instead (tried on a practice copy,
2026-12-23). Once the machine is set up, the login and the API start only with
`animus-stack.service`.

Do not use an unrestricted first `/usr/local/lib/animus-backup/compose.py up -d`: it would publish login
before an operator password was established. Keep `auth-server` stopped until the
one-time hashed bootstrap below has succeeded and been removed. First prepare
Auth volume permissions and start only the databases, using the pinned image as
a one-shot root tool:

```sh
/usr/local/lib/animus-backup/compose.py run --rm --no-deps --user 0 --entrypoint /bin/sh auth-worker \
  -c 'chown -R 1000:1000 /data /templates /certs'
/usr/local/lib/animus-backup/compose.py up -d app-postgres auth-postgres
/usr/local/lib/animus-backup/compose.py --profile operator run --rm migrate
```

Fresh-volume initialization creates `animus_runtime` as a non-superuser with
public-schema DML/sequence access through migration-role default privileges;
it cannot create roles/databases or schema objects. `animus_admin` is the separate
cluster-superuser/migration owner, used only by the explicit one-shot migration
container. Authentik owns its own DB and automatic schema migrations under a
non-superuser role; its cluster bootstrap password never reaches server/worker.
Init scripts run only on **empty** volumes. They neither upgrade existing clusters
nor repair restored roles. Changing `.env` does not rotate existing DB passwords.

## One-time operator bootstrap before opening login

Use the supported [Authentik hashed automated installation](https://docs.goauthentik.io/install-config/automated-install)
on a **fresh** Auth database. This creates only Authentik's default `akadmin`
operator account with a new opaque password; it is not a personal identity and is
never automatically bound to the application owner. Do not supply a bootstrap API
token/email, create users in the blueprint or seed application grants. The base
Compose file contains no bootstrap variables, and its validator forbids them.
If an unknown initial setup has already run, keep login stopped and investigate
through the console rather than resetting credentials automatically.

Run privately in the deployment directory with shell tracing disabled. These
commands generate files, never print the raw password or hash, and use stdin for
the supported `hash_password` command (not argv or a plaintext environment value):

```sh
set -euo pipefail
set +x
umask 077
python3 - <<'PY'
import secrets
from pathlib import Path
# secrets/ already exists for the private registry; never replace an old password.
with Path("secrets/initial-akadmin-password").open("x") as output:
    output.write(secrets.token_urlsafe(48) + "\n")
PY
/usr/local/lib/animus-backup/compose.py run --rm --no-deps -T auth-worker hash_password \
  < secrets/initial-akadmin-password > secrets/initial-akadmin-password.hash
python3 - <<'PY'
import json
from pathlib import Path
value = Path("secrets/initial-akadmin-password.hash").read_text().strip()
if len(value.splitlines()) != 1 or not value.startswith("pbkdf2_sha256$") or len(value.split("$")) != 4:
    raise SystemExit("Unexpected hash output; keep auth-server stopped")
# Keep Django's dollar separators literal using the supported quoted env-file form.
with Path("secrets/initial-akadmin.env").open("x") as output:
    output.write("ANIMUS_INITIAL_ADMIN_HASH='" + value + "'\n")
# JSON is valid YAML. The hash is read only for this explicit one-time invocation.
override = {"services": {"auth-worker": {"environment": {
    "AUTHENTIK_BOOTSTRAP_PASSWORD_HASH": "${ANIMUS_INITIAL_ADMIN_HASH:?private initial hash required}"}}}}
with Path("auth-bootstrap.local.yaml").open("x") as output:
    json.dump(override, output)
PY
/usr/local/lib/animus-backup/compose.py --env-file .env --env-file secrets/initial-akadmin.env \
  -f docker-compose.yml -f auth-bootstrap.local.yaml \
  up -d --wait --wait-timeout 180 auth-worker
```

Keep the final network-facing server stopped. Start one owned temporary server
without `--service-ports`; Compose `run` does not publish the service's port mapping.
The guest guard also denies direct access to its Docker address. Check closure
through the supported [public flow executor](https://api.goauthentik.io/flow-executor/),
using a fresh anonymous request to loopback inside that server with the canonical
Host. The probe prints only HTTP status and a whitelisted component, never response
headers, cookies, URLs, error messages, password/hash or challenge fields. The exact
response of the installed version remains a runtime check: only documented access
denial passes;
any other component/unavailable response keeps final login stopped for inspection.

```sh
animus_setup_probe=$(/usr/local/lib/animus-backup/compose.py run -d --no-deps auth-server)
[[ "$animus_setup_probe" =~ ^[0-9a-f]{64}$ ]]
trap 'docker rm -f "$animus_setup_probe" >/dev/null 2>&1 || true' EXIT
[[ -z "$(docker port "$animus_setup_probe")" ]]
# Wait/retry this healthcheck until it succeeds before the anonymous HTTP probe.
docker exec "$animus_setup_probe" ak healthcheck >/dev/null
check_initial_setup_closed() {
  docker exec -i "$animus_setup_probe" python - <<'PY'
import json, sys, urllib.error, urllib.request
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
request = urllib.request.Request(
    "http://127.0.0.1:9000/api/v3/flows/executor/initial-setup/",
    headers={"Host": "auth.lan", "Accept": "application/json"})
status, component = 0, None
try:
    try:
        response = opener.open(request, timeout=15)
    except urllib.error.HTTPError as error:
        response = error
    status = response.code
    document = json.loads(response.read(1048576))
    component = document.get("component") if isinstance(document, dict) else None
except (OSError, ValueError):
    component = None
allowed = {"ak-stage-access-denied", "ak-stage-prompt", "ak-stage-identification",
           "ak-stage-password", "xak-flow-redirect"}
print(json.dumps({"http_status": status, "component": component if component in allowed else "unrecognized"}))
sys.exit(0 if component == "ak-stage-access-denied" and status < 500 else 1)
PY
}
check_initial_setup_closed
# Recreate the worker with BASE configuration only; the hash leaves its environment.
/usr/local/lib/animus-backup/compose.py up -d --no-deps --force-recreate --wait --wait-timeout 180 auth-worker
rm auth-bootstrap.local.yaml secrets/initial-akadmin.env secrets/initial-akadmin-password.hash
animus_worker_id=$(/usr/local/lib/animus-backup/compose.py ps -q auth-worker)
docker inspect --format '{{range .Config.Env}}{{println (index (split . "=") 0)}}{{end}}' \
  "$animus_worker_id" | python3 -c \
  'import sys; sys.exit(any(key.startswith("AUTHENTIK_BOOTSTRAP") for key in sys.stdin.read().splitlines()))'
check_initial_setup_closed
python3 check-config.py --inspect-image
docker rm -f "$animus_setup_probe" >/dev/null
trap - EXIT
# Only now may the reviewed, network-facing login process start.
/usr/local/lib/animus-backup/compose.py up -d --wait --wait-timeout 180 auth-server
```

This gate proves initial-setup denial, not successful operator login or factor
recovery. Do not query provider database tables to infer account/provider state.
Anonymous discovery/JWKS may verify issuer, endpoint and RSA/RS256 metadata; use
supported configuration/APIs for other provider fields. Do not add the final LAN
route or open admission while any of these required runtime gates is unresolved.

The temporary override is mode 0600 and ignored by `*.local.*`; never commit it,
render it to shared output, export container inspect environments or persist its
bootstrap variable in `.env`/base Compose. Keep the initial password file private
until the operator has transferred it into private credential custody; do not
paste it into logs or assistant output. The unpublished-server checks must pass
before final login starts; inspect only environment key names to confirm bootstrap
removal. If any check fails, keep `auth-server` stopped; no owner or user admission
is authorized by bootstrap.
Confirm self-enrollment is unavailable before any ordinary-user commissioning.

## LAN provider and API startup

The worker mounts the whole `blueprints/` directory read-only at
`/blueprints/ct-animus` and applies every `.yaml` file in it as its own blueprint
instance (hidden files excepted), so only `alkion-lan.yaml` may ever live there;
`check-config.py` enforces that. The provider
configuration preserves the existing provider/application name, client ID/slug
`alkion-lan`, per-provider issuer, UUID subject, ten-minute access tokens and
existing RSA signing-certificate reference. It registers two strict callbacks of the app,
`dev.animusstudio.alkion.dev:/oauth2redirect` and `http://127.0.0.1:43819/callback` (see
the profile below). With the setting `ACCOUNT_RETURN_ADDRESS` the server's own is the
third ([return address](ops/README.md#return-address)).

Application-specific `animus-lan-*` flows require password plus TOTP. Missing TOTP
denies; submitted fields never supply proof/time. Separate controlled enrollment and
repair declare non-admin eligibility groups without seeding memberships. Repair
requires the same account password plus one unused recovery code, validates
replacement TOTP/ten new codes and logs out; it creates no normal-login proof.
Provider controls alone do not retire factors, revoke all credentials or invalidate
every old partial plan: the reviewed full-hold/drain/operator envelope and its
actual qualification remain required. The global default administrator
authentication flow is unchanged.

Since 2026-11-23 (P1 sign-in redesign) Connect shows **two pages**: username and
password, then TOTP, then straight back to the app, with no consent page. The
checks sit on the bindings of the stages that grant access, not on Prompt pages:

- the **entry gate**, a re-evaluated policy on the username+password binding, starts
  the 300 s ceremony clock and binds the session envelope on the first request and
  never renews it; it refuses restored, redirected, user-switch or already
  authenticated plans and any change of session user or login event. Since 2026-12-23
  it also limits guessing: ten sent forms per connection (an IPv6 /64 counts as one) in
  any 15 minutes, and none that another website sends. A refused form ends in the notice
  at once, and neither its name nor its password is looked at
  ([details and measurements](qualification/p1/README.md#public-access-2026-12-23));
- the **code page** is shown only when this sign-in has identified an account;
- the **login gate**, on the User Login binding, runs in the request that logs in and
  re-checks everything the final Prompt used to (ceremony age, same subject and
  session, active non-admin normal-group account, password method, the user's own
  confirmed TOTP device, no user-switch context). Only its success path writes the
  `hub_policy_*` marker, including `hub_policy_gate`;
- a **notice** (a re-evaluated Deny stage, explanation only) after login shows
  "Sign-in couldn't be completed. Go back to where you started and try again. After
  several tries, wait 15 minutes first.";
- the **authorization flow has no stages**, so the authorize view issues the code in
  the same request whose application policy passed. That policy requires a fresh
  qualified login written by the login gate and bound to exactly this request, lets
  each login yield one code (an atomic `cache.add` claim keyed by the login event,
  900 s), and refuses `prompt` other than `login`, non-query response modes,
  `request`/`request_uri`, non-GET requests and policy subprocesses.

A false result, an error or a crash of a gate **removes** the stage it gates (no
pending user, or no session), and every gate, PKCE and application binding is pinned
(`enabled`, `negate`, `failure_result`, `timeout`; engine mode `all`). The residual
risk is drift: a disabled or deleted binding, re-evaluation turned off or an engine
mode switched to `any` removes a check instead of denying. `ops/check-alkion-lan-drift`
detects each of those (see below). The replaced Prompt, consent and policy objects
stay declared, unbound, so the rollback can rebind them. The mechanism, the residual
cases and the isolated qualification are in the
[P1 qualification README](qualification/p1/README.md#p1-sign-in-redesign-2026-11-23).

With OIDC `prompt=login`, every Connect costs exactly one fresh ceremony: the login
gate records a hash of the normalised authorization request that started the
ceremony (`alkion-lan` client, callback, S256 challenge; a label, never proof or
time), and the application policy continues only that exact request; any other
session (stale, another account, another flow, ineligible) is sent back to the normal
flow instead of being denied. Without `prompt=login` only the bound request of a
fresh qualified login gets a code. Clients must not add a small `max_age`:
re-authentication would repeat.

### Install path, drift check and rollback chain

Install a blueprint change only with no sign-in ceremony open, from the stack
directory on the CT:

1. Keep backups and rollbacks outside `blueprints/` (under `/root/` or `rollback/`).
2. Write the new file as `blueprints/.alkion-lan.yaml.new` with the live file's owner
   and mode (`install -m MODE -o UID -g GID`), check that the worker reads the same
   bytes (`docker exec <auth-worker> sha512sum /blueprints/ct-animus/.alkion-lan.yaml.new`),
   then `mv` it over `blueprints/alkion-lan.yaml`.
3. Creating the hidden file schedules a blueprint discovery, which can find the renamed
   file and apply it within seconds (seen in the isolated run); otherwise the explicit
   Apply (admin UI, context unchanged) or the hourly discovery does. All three apply the
   same content through the one existing instance and its context.
4. Then the drift check with the reviewed sha512 pins (exact command and values in the
   [P1 qualification README](qualification/p1/README.md#pinned-reviewed-files-and-the-daily-check))
   must print PASS, and `check-config.py` must pass.

`ops/check-alkion-lan-drift` is read-only (`default_transaction_read_only=on` and
`BEGIN READ ONLY`, local socket, no password). It derives its expectation from the
blueprint file it is given and compares the exact stage-binding set, the exact
policy-binding set and attributes on the Alkion flows, their stage bindings and the
application, the engine modes, the expression and mapping hashes, the brand flows,
the one blueprint instance (owner-commissioning context, enabled, successful) and
the file's sha512 against `last_applied_hash`. Because the worker applies any edit to
the live file by itself, an edited and applied file would match itself, so the file's
sha512 must also be one of the reviewed values given with `--expect-sha512`
(repeatable; at least one is mandatory, otherwise exit 2). Exit 0 PASS, 1 drift, 2
could not run. It needs PyYAML on the host, or `--yaml-via <auth-worker>` to parse
inside the Auth image, and `--setting-from` for the two containers that read the return
address ([the command](ops/README.md#alkion-lan-drift-check)). Run it at install, after
any admin change, and on a schedule.

Rollback chain: `rollback/alkion-lan-20261223-rollback.yaml` comes first. It is valid
only from the state of 2026-12-23 (guess limit, hidden code page) and restores the setup
deployed before, on the new and on the old image. **Never put an older file straight over
the newer state:** the code page would stay hidden and every sign-in be refused.

`rollback/alkion-lan-20261123-rollback.yaml` is the step before that, valid only from the
redesigned state of November. It is the blueprint deployed before (infra `c693d82`) plus guarded
removal of the gate and notice bindings and the engine mode reset, and restores the
6-page flow exactly. Install it by the same hidden-file path, then run the same pinned
drift check (the live file now holds the rollback, whose sha512 is one of the pins). Its
entry order is not fail-closed prefix by prefix; that is safe only because the importer
applies a file in one transaction. A ceremony open across
the apply ends without a code (it may end with a session). The older
`rollback/alkion-lan-20261118-rollback.yaml` is **superseded**: applied after the
redesign it would block every login. Remembered consent rows from before stay and are
harmless.

Run `python3 check-config.py` and `python3 check-config.py --inspect-image` on the
CT itself during every redeploy, including this one: they need
`/etc/animus-control`, so a workstation can only run `--self-test`.

The internal trusted login-event key is `hub_policy_id`; only the signed public
claim remains `hub_authentication_policy`, with `hub_factor_time`. Original-grant
subject/event/authentication-time association must hold; refresh retains the
original conservative bound or loses proof and cannot acquire a later login's
strength. The server trusts this proof only at the public address, where
`STRONG_AUTH_POLICY_FILE` carries the real policy with its ID, evidence hash and start.
At the old address the placeholder is there and no sign-in counts as strong.
The custom openid mapping uses a direct blueprint reference; profile/offline_access
use unambiguous managed mappings, preserving the native requested scopes.

By default, application issuance is denied by the closure policy; only the
owner-commissioning profile below removes it. This
blueprint seeds no user, membership, password, secret, Hub owner or grant. Empty
groups are not owner commissioning. Production factor/recovery/partial-plan,
perimeter, device and final policy qualification must finish before a separately
reviewed open configuration, policy receipt, owner/admission or real-data opening.
No synthetic fixture identities or private qualification evidence belong here.

After blueprint application, verify the actual provider fields and RSA/RS256 key
from the running instance, not just a successful worker healthcheck. The exact API
registry must select `http://auth.lan/application/o/alkion-lan/` at the old address and
`https://auth.<domain>/application/o/alkion-lan/` at the public one, singleton
client/audience `alkion-lan`, matching discovery/JWKS and same-origin UserInfo.
Verify discovery through the canonical host from clients and application containers.
Do not replace the issuer with a container name or loopback URL.

The explicit application policy requires the registered client, one of the
registered callbacks and S256 PKCE; `client_type: public` alone is not that
requirement. Authentik 2026.8.7 has no provider-level PKCE requirement field, so
none is added. That policy acts at authorization only: at token exchange Authentik
core checks the verifier against the stored S256 challenge, and no policy re-checks
refresh. Production/device wrong/missing verifier, wrong
callback, missing/plain challenge and no-grant/wrong-space denials remain required;
synthetic source/runtime evidence does not qualify the production installation.

After the supported bootstrap, verified provider and compatible API configuration:

```sh
python3 check-config.py --inspect-image
/usr/local/lib/animus-backup/compose.py --profile commissioning up -d api
```

No owner bind, grants, source/writer/reader registration, ingestion or real data is
automatically created. An authenticated identity without application admission
must still be denied; all disabled summary/purge capabilities remain off.

No API shell/curl/health subcommand exists in the scratch image: the API's Compose
healthcheck is explicitly disabled. This is an exception to the new-CT checklist;
external HTTP `/healthz` and authenticated persisted reads are required. `/healthz`
is only process liveness. DB readiness, issuer/UserInfo reachability, admission,
no-grant/wrong-space denial, real-phone recovery and persisted reads are distinct.
Authentik logs are disabled because failed challenges can contain credentials;
use its secret-safe event views and external health checks for diagnosis.

## Stock Caddy, DNS and private reachability

Since the server has public names, both old names are closed in the home proxy.
`hub.lan` answers only `GET` and `HEAD` of `/healthz`, for the home monitor. `auth.lan`
answers only proxmoxmain (`192.168.3.2`), for the owner's commands and the admin pages.
Everything else gets the proxy's 403. So the rest of this section about clients at home
and on the tailnet applies only to the time before. To go back to the old address, put
the home proxy's earlier settings back first.

The names were first added with the existing CLI, with private operator values:

```sh
infra dns add "$API_LAN_HOST" "http://${CT_IPV4}:8095"
infra dns add "$LOGIN_LAN_HOST" "http://${CT_IPV4}:9000"
infra dns ls
```

Both blocks are reviewed rules now (the login's is described under
[owner-commissioning profile](#owner-commissioning-profile)); `infra dns ls` reports
them as raw. Never re-add either with `infra dns add`: that would open it again.

At the old address the names in the API trust registry, Authentik base URL and clients
must match exactly; for the public one see [the server's address](#the-servers-address).
Central Caddy forwards only to those two allowlisted ports; the Authentik
trusted-proxy setting is the central Caddy IP `/32` and the internal network with
the gate, `GATE_SUBNET`. Review existing Caddy
forwarding behavior and prove spoofed Host/proto/forwarding headers do not change
the issuer or authorize a client. Do not broaden global `trusted_proxies` to make
this work. Existing family service rules remain shared and require regression checks.
The `.lan` names have no HTTPS listener/module, DNS-01 token, Cloudflare or public tunnel.

Containers receive the private resolver explicitly. Verify it resolves the same
`.lan` issuer as client devices. Tailscale route acceptance does not configure DNS:
on a workstation with `accept-dns=false`, explicitly install the two temporary
hosts entries pointing to central Caddy, or configure the local resolver to route
`.lan` to the private DNS server over the subnet route. On a systemd-resolved
client, use an explicitly selected interface's route-only `~lan` DNS configuration;
if it is not active, configure the actual OS resolver instead. Confirm phone DNS
on both Wi-Fi and remote tailnet; do not assume MagicDNS or an IP route provides it.
Record how to undo temporary hosts/resolver entries; the public address needs none.

Run `check-private.sh` with exported `API_FQDN`, `LOGIN_FQDN`, `PROXY_IPV4`,
`OIDC_SLUG`. It uses the actual resolver, not a forced IP override. It asks the login
at the old address, so with that closed it passes only on proxmoxmain. Container discovery/UserInfo also needs a separate
probe using the same Docker network/resolver, since the scratch API has no shell.
Prove central Caddy reaches both upstreams, an unrelated LAN client cannot reach
8095/9000 directly, only intended admin/backup sources reach SSH, and no database
port is reachable. Verify off-tailnet clients cannot reach the private origins.

## The door to the internet

`gate/` holds a project of its own, `ct-animus-gate`, with two containers and no data:

```
Cloudflare -> tunnel (cloudflared) -> gate (Caddy) -> api, or auth-server as auth-inside
```

- **The gate** decides what the internet reaches. Every open address and its methods
  are written in `gate/Caddyfile`; anything else, and any odd spelling, is answered by
  the gate and never arrives. It writes the forwarding headers itself, believes only
  Cloudflare's client address and only from the tunnel program, and logs path and
  result, never the part after the `?`.
- **The tunnel program** reaches the gate, Cloudflare's tunnel servers and one public
  name server. The firewall rule in `gate/door.py`, a table of its own next to the
  guard in [`network/`](network/README.md), drops everything else, this machine and
  the home network included. Its output isn't kept.
- **Neither has a port on this machine.** `ct-animus_gate` belongs to this stack and
  joins gate, API, operator commands and login. Only there is the login called
  `auth-inside`. While the gate runs, that network can't be changed: close the door
  before a change of `GATE_SUBNET`.

### Open, close, look

```sh
/usr/local/lib/animus-door/door.py close    # also after a restart
/usr/local/lib/animus-door/door.py open     # also after a restart
/usr/local/lib/animus-door/door.py status   # one line; exit code 0 open, 3 closed, 1 neither
```

From another computer: `ssh ct-animus /usr/local/lib/animus-door/door.py close`. From a
phone, away from home, the two names are taken away at Cloudflare instead:
[which way when](ops/README.md#close-the-door).

`close` needs neither Cloudflare nor working settings, and goes on when a step fails or
hangs. First the firewall blocks the tunnel program completely, which works without
Docker and cuts existing connections. Then the unit goes off and both containers are
removed. It says CLOSED only after it has looked; otherwise NOT CONFIRMED CLOSED with
the reason and exit code 1, and then run it again when the reason is gone. In the worst
case this takes about four minutes. The block stays until `open` or a restart, and while
it is there the unit starts nothing. The other public services aren't touched.

`open` checks the settings, then starts `animus-door.service`: first the rule, then the
containers. An open door takes changed settings along. The unit looks at rule and
containers every ten seconds. If one is missing it takes everything down and tries again
after twenty seconds, for example while there is no internet; a missing rule it loads
again at once. The same after a failed first start: `open` then says what is wrong, and
the unit keeps trying until `close`. Never start the project with Compose by hand: the
rule would be missing.

### Private files

All in `secrets/`, which the nightly copy takes completely.

| File | What | Owner, mode |
| --- | --- | --- |
| `gate.env` | domain, two private ranges outside the home network's, public name server, and whether [the login's token address](#the-logins-token-address) is open (`gate/gate.env.example`) | `root`, 0600 |
| `tunnel-credentials.json` | the tunnel's credentials file from Cloudflare | `65532:65532`, 0600 |
| `oidc-trust.json`, `strong-auth-policy.json` | the server's provider and policy | `65532:65532`, 0600 |
| `oidc-trust.commands.json`, `strong-auth-policy.commands.json` | the operator commands' provider and policy, always the old address | `65532:65532`, 0600 |

Create the tunnel as a locally managed one, with nothing set for it in Cloudflare's
dashboard. `door.py` writes its settings from `gate/tunnel.yml`, the domain and the ID in
the credentials file to `/run/animus-door/tunnel.yml` at each start.

### Install or change

The start tools and rules run from copies that belong to root, so a new copy of this
folder changes nothing that the internet reaches until they are installed:

```sh
install -d -m 0755 /usr/local/lib/animus-door
install -m 0755 gate/door.py /usr/local/lib/animus-door/
install -m 0644 gate/docker-compose.yml gate/Caddyfile gate/tunnel.yml /usr/local/lib/animus-door/
install -m 0644 gate/animus-door.service /etc/systemd/system/
systemctl daemon-reload
/usr/local/lib/animus-door/door.py check
```

`check` alone leaves an open door on its earlier files. They count from the next
`door.py open`, which cuts the way in for a few seconds:

```sh
/usr/local/lib/animus-door/door.py open
```

These five files are the whole door. The installed `bundle.py` and `lifecycle.py`, the
guard and the drift check don't change for it.

Two files of the stack's own start did change on 2026-12-23, so that a slow login after a
power cut isn't taken for a failed one. Install them again too:

```sh
install -m 0755 -o root -g root backup/compose.py /usr/local/lib/animus-backup/
install -m 0644 -o root -g root ops/animus-stack.service /etc/systemd/system/
systemctl daemon-reload
```

They count from the next start of `animus-stack.service`; nothing has to be restarted for
them.

To remove it: `close`, then

```sh
rm -r /etc/systemd/system/animus-door.service /usr/local/lib/animus-door /run/animus-door
systemctl daemon-reload
docker network rm ct-animus-gate_door ct-animus-gate_out
nft delete table inet animus_tunnel
```

### The login's token address

`POST /application/o/token/` on `auth.` is where a code becomes a token of the login. Only an
app that gets its token from the login itself needs it from outside. Everybody else asks on
an inside way, which stays open: the server through `auth-inside`, `ops/owner-token.py` at
this machine's own address.

`LOGIN_TOKEN_ADDRESS=closed` in `secrets/gate.env` closes it to the internet, with the gate's
403; `open`, or no such line, opens it. It counts from the next `open`, which cuts the
connections for some seconds:

```sh
/usr/local/lib/animus-door/door.py check   # "... The login's token address: closed."
/usr/local/lib/animus-door/door.py open
```

Close it only when [the app's sign-in](#the-apps-sign-in) is `oidc_code` and works. With `oidc`
nobody can sign in in the app while it is closed, nor renew a token. So going back to `oidc`:
open the address first. An installed `door.py` from before 2026-12-24 doesn't know the
line and refuses the file: take the line out before going back to such a version.

### The server's address

`.env` and the files in `secrets/` say where the server lives. `check-config.py` accepts
the old address, or the public one with everything that belongs to it, and refuses every
mixture:

| | Old address | Public address |
| --- | --- | --- |
| `HUB_PUBLIC_ORIGIN`, `ALKION_SYNC_OIDC_ISSUER` | absent | set |
| `ACCOUNT_RETURN_ADDRESS` | absent, or set early for the login's setup | set |
| server's registry and policy | `http://auth.lan/…` | `https://auth.<domain>/…`, with `identity_issuer` and `connect_to` |
| commands' registry and policy | the same as the server's | still `http://auth.lan/…` |
| strong policy | the placeholder in both | the real one in both |

`HUB_OIDC_PRIVATE_HTTP_ORIGIN` keeps `http://auth.lan` in both cases, because people are
recorded under that name. An extra setting of a provider is left out, never empty: the
server refuses to start with an empty one. After a change of `ACCOUNT_RETURN_ADDRESS` the
login's setup is applied once by hand, and the drift check shows the result.

### The app's sign-in

`ALKION_SYNC_SIGN_IN` in `.env` says where the app gets its token. The server gets it as
`HUB_ALKION_SYNC_SIGN_IN`.

| Value | What happens |
| --- | --- |
| no such line, or `oidc` | The app gets its token from the login and renews it there. As before |
| `oidc_code` | The app signs in at the login, but gets its token from the server and renews it there. The server's sync no longer takes a token of the login |

`oidc_code` needs the public address, and a real strong policy that names the sync's own login
and client. Otherwise the server doesn't start; `check-config.py` says so before. It also needs
a server image that knows the setting: an older one ignores it and stays with `oidc`.

So **going back to such an image is going back to `oidc`**, whatever `.env` says, and
`check-config.py` can't see that. If [the login's token address](#the-logins-token-address) was
closed, open it first, as under "To switch it back" below; otherwise nobody can sign in.

**To switch it on, the gate comes first.** It must let the server's two new addresses through, or
no phone can sign in. This must say 1; if not, [install the gate's files](#install-or-change):

```sh
grep -c 'alkion-sync/sign-in' /usr/local/lib/animus-door/Caddyfile
```

The files alone change nothing: `door.py open` must have run since they were installed.

Then write `ALKION_SYNC_SIGN_IN=oidc_code` into `.env`, and

```sh
python3 check-config.py --inspect-image   # one line that ends with "the app's sign-in: oidc_code"
systemctl stop animus-stack.service
systemctl start animus-stack.service
```

If the check refuses, don't stop anything, and **take the line out of `.env` again at once**.
The running server hasn't changed, but the next restart, also one after a power cut, would read
the line, and the server might not start.

Once it is on, every phone asks once for a new sign-in and needs an Alkion that knows this way.
What it recorded stays on it.

**To switch it back:** first look whether [the login's token address](#the-logins-token-address)
was closed since. If `door.py check` says `closed`, set `LOGIN_TOKEN_ADDRESS=open` and run
`door.py open` **before** changing this setting; otherwise nobody can sign in the old way. Then the
same steps as above with `oidc`, or without the line, and sign in again.

Before or after that, everybody removes their phones on the account page, under "Alkion on your
phones"; the page lists them with either value. With `oidc` these sign-ins open nothing, but they
live on for up to 90 days, and would work again if `oidc_code` came back in that time. Removing one
there doesn't stop a phone that syncs with the login's token.

### Checks

```sh
python3 check-config.py --self-test
gate/check-all.sh
```

The second runs the real gate, tunnel program and login in throw-away containers: every
open address, more than two hundred closed ones, forged headers, two requests in one, the
logs, the firewall rule with real packets, names that must not be asked outside. No root
and no Cloudflare. What it can't show: the tunnel's connection, what Cloudflare changes on
the way, and the rule on the real bridges.

When a version changes, change its digest in `gate/docker-compose.yml` and run the checks
before installing it.

## Owner-commissioning profile

The owner-approved LAN commissioning (one owner, Alkion Dev, LAN HTTP) uses three
source changes. Selecting the profile is a separate, owner-approved operator step.

- **Issuance switch.** Issuance stays closed until the operator sets the
  `ct-animus/alkion-lan.yaml` blueprint instance context to
  `{"animus_issuance_profile": "owner-commissioning"}` and applies the blueprint
  (admin UI: Customization → Blueprints → Edit → Context, then Apply). Only that
  exact string removes the `animus-lan-issuance-closed` application binding. Any
  other scalar value, or no key, closes it again on the next apply; malformed
  values (a list or object) fail the apply. Closing stops new authorizations
  only. In 2026.8.7 the authorization-code and refresh-token grants never
  evaluate application policies, so unredeemed codes and issued refresh tokens
  survive it (Alkion requests `offline_access`; refresh tokens keep the default
  30 days). The kill path is the operator deleting the user's authorization
  codes, access and refresh tokens and sessions, and deactivating the user:
  [`ops/lock-person`](ops/README.md#lock-a-person-out), which also ends what the server gave
  them.
- **What it opens.** Only the `alkion-lan` public client: authorization code with
  a 43-character S256 challenge and strict redirects only: the Android Dev callback,
  `http://127.0.0.1:43819/callback` and, with `ACCOUNT_RETURN_ADDRESS`, the server's own
  page. Port 43819 is Alkion's
  documented Linux loopback callback; [`ops/owner-token.py`](backup/README.md#restore-from-the-nightly-copy) and the
  future Linux client share it. It is a fixed port, with no range or pattern, and
  a listener that cannot bind it fails. The password+TOTP login, the
  authorization flow and every other blueprint object are unchanged. Enrollment
  eligibility stays empty, no recovery flow is bound and nothing is seeded.
  Impersonation is a tenant setting that blueprints cannot manage. Disable it
  under System → Settings; the edge also refuses the impersonation action.
- **Operator CLI provider path.** `migrate` joins `egress` and `gate` with the
  private resolver, exactly like `api`, because grant preparation and owner-token
  commands verify the token online. It still depends only on `app-postgres`, so
  `db migrate` never starts Auth. The databases stay internal-only, and
  `check-config.py` asserts this topology.
- **Central Caddy edge** (`stacks/ct-mgmt/Caddyfile`, `auth.lan`). It refuses
  the following for every source, the operator included: forwarding and
  method-override headers, `/if/user/`, `/api/v3/authenticators/*` (own and
  admin), `/api/v3/core/tokens/*`, the user recovery, recovery-email,
  set-password, set-password-hash, impersonate and switch actions, client
  registration, `/setup` and every flow outside the bound set. Only for proxmoxmain
  (`192.168.3.2`) it forwards the exact raw URIs of authorize, token, revoke, UserInfo,
  `alkion-lan` discovery and JWKS, the `animus-lan-normal` and
  `animus-lan-authorization` interface and executor, the flow cancel view (GET
  `/flows/-/cancel/`, which restarts a login) and `/static/dist/` assets.
  Owners cannot sign out of Authentik in the browser: the invalidation flows,
  end-session and the client websocket stay refused for them, so the operator
  deletes their sessions when needed.
  Everything else, and every request from another source, gets a 403 marked
  `X-Animus-Auth-Edge`. Apply it only after owner enrollment, because it also refuses
  the enrollment flow.
- **Operator access.** The admin interface, admin API, client websocket and the
  stock operator login and logout flows are forwarded only for connections from
  proxmoxmain (`192.168.3.2`), the existing root-only operator path. Use an SSH
  SOCKS tunnel (`ssh -N -D 127.0.0.1:1080 root@192.168.3.2`) and a dedicated
  browser profile, then open `http://auth.lan/if/admin/`. Caddy matches the TCP
  peer only, with no trusted proxies, so headers cannot claim that source. Root
  on proxmoxmain already controls ct-animus. Authentik permissions still apply.

This is not P1 aggregate or perimeter qualification, strong-policy activation or
the pending-flow fence. The hosting checks deferred by the owner stay open:
lost-factor and admin repair, recovery, revocation after recovery,
provider-outage and expired-credential behaviour, and the Tailscale leg. The edge
routes come from Authentik 2026.8.5 source and were checked only against a local
Caddy with a stub upstream. Browser, phone and provider behaviour remain
commissioning checks. Every other opening (users, clients, origins or data) stays
CLOSED.

## Backup, restore and completion gates

There is **no backup protection claim** for this new stack. Before any real-data
opening, implement a coherent quiesced boundary across both DBs, globals/roles,
application config/image identities, provider signing/encryption/recovery material,
Auth data/templates/certs and all future originals/files. Do not raw-rsync named
volumes or hot PostgreSQL data directories. Review ct-backup's staging headroom
before adding bundles; avoid duplicated archives and whole Docker image stores.
Complete dispatcher/forced-command integration, encrypted off-host verification,
independent decryption-key custody and an isolated restore with revocation/stale
client/old-host fence checks. Plain `pg_dump` does not preserve cluster roles.

Restore to an isolated, fenced guest under the same pinned versions, with writer
and external admission paths closed. Restore reviewed globals/ownership, then
databases and persistent files/secrets from one complete checksummed bundle;
do not let fresh init scripts invent replacement role passwords or provider keys.
Perform forward migrations deliberately. A DB downgrade/image rollback is not a
recovery plan after schema changes; restore a compatible full bundle in isolation.
Keep restoration closed if any identity, receipt, generation or client reconciliation
prerequisite is missing. No restore automation is supplied by this configuration. This is about the coherent
backup; what is used today is the [nightly copy](backup/README.md#restore-from-the-nightly-copy).

Checklist exceptions/pending work: API external health probes as above; Portainer
agent deferred (no management Docker socket or port 9001); onboot was enabled by the
owner on 2026-12-22 after one guest reboot started the stack unattended (not a
qualification; a host reboot has not been tried). Fleet release, deployed monitoring/alerts and
coherent backups still require both repository and live integration. Restart
acceptance beyond that one reboot is still the operator's to verify. No real-data opening
can follow from green Compose parsing or synthetic tests alone.
