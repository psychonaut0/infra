# Mandatory Prompt mechanism experiment

Review artifacts only. This directory is outside the deployed blueprint mount;
base Compose, the running provider and the global operator flow are unchanged.
No user, membership, credential, Hub owner or grant is seeded.

The default generated candidate **unconditionally denies application issuance**.
A second, explicitly reviewed phase may explore issuance in a fresh isolated
synthetic instance. That is an experiment, not production proof activation or P1
lifecycle readiness. No container, provider or account action has run for this
amendment. Owner enrollment and real-data opening remain closed.

## Exact candidate

The normal flow uses mandatory entry Prompt → identification → unconditional
inbuilt password → unconditional TOTP-only validation → mandatory final Prompt →
User Login. TOTP missing behavior denies and reuse threshold is zero. Every Prompt
has a positive `validation_policies` list; stage bindings are unconditional.
Submitted checkbox, query and body fields never supply proof or time.

The entry validator reads the trusted server session's FlowPlan, checks its
current stage/flow and initializes an absent timing envelope before either factor.
It stores a server time, nonce and initial session identity. Re-entry/inheritance,
restored/redirected context and unsupported process modes fail. The final validator
preserves that bound, checks same pending subject, active non-admin normal-group
eligibility, actual inbuilt-password method and confirmed same-user TOTP devices,
and requires a whole ceremony age of at most 300 seconds. It never renews time.

Pinned [Prompt validation](https://github.com/goauthentik/authentik/blob/version/2026.8.5/authentik/stages/prompt/stage.py)
uses uncached ALL evaluation and raises ValidationError on a false result. Its
constructed bindings default to non-negated/failure-false. The
[challenge handler](https://github.com/goauthentik/authentik/blob/version/2026.8.5/authentik/flows/stage.py)
advances only after validation succeeds. This replaces the rejected conditional
Deny approach, whose false runner result could skip denial. The exact HTTP worker,
FlowPlan persistence and request/session binding still require runtime tests.

Application access separately requires the exact current qualified login event.
Authorization has mandatory entry Prompt → consent → final Prompt: it snapshots
and compares subject, exact event datetime/identity, original factor bound, client,
provider and authorization parameters. These checks are not atomic with User Login
or fulfillment. Identity changes at every intervening redirect remain explicit
negative experiments; no race safety is assumed.

The experimental policy ID is `animus-password-totp-mechanism-v2`. The mapping
requires exact original-grant/event association and emits only
`hub_authentication_policy` and `hub_factor_time`. A refresh must retain the
original bound or lose proof. Absence of an access-policy check at refresh is not
inherently a failure if the original grant chain was qualified; that origin and
non-upgrade property must be demonstrated. No production P2 trust policy is made.

Controlled enrollment/repair use separate empty eligibility groups and positive
Prompt checks; repair requires password plus static-code validation before
replacement TOTP. They have no User Login/normal marker. Complete revocation,
predecessor retirement, final-factor protection and safe public exposure remain
unqualified. No public enrollment/recovery link is added.

## Build and check

```sh
python3 render.py --check
python3 test_candidate.py
```

`candidate.yaml` is generated from the template and policy inputs. The optional
`--issuance-experiment --output SEPARATE_FILE` renderer mode changes only the
explicit experiment closure and phase comment; it cannot overwrite the default.
Never mount both candidates or place either in the running provider without the
specific configuration/recipe review. The default base stack mounts neither.

Fixture inputs are the selected official pins:

```
ghcr.io/goauthentik/server:2026.8.5@sha256:602227a86455d6772e3d16b7d852713c4f864f40df5df894abd1285bb53979a5
postgres:17.11-bookworm@sha256:839fbb5a4942a7758dd93e18b42ea5649807491a0545b5eeeb8f0b8bb11857a5
```

Private qualification tooling retains official versioned source hashes, a fresh
internal-network fixture, file/stdin secret delivery, a single-step HTTP actor and
an exact review recipe. The actor parks every redirect, saves sensitive responses
only in restrictive files, and reports bounded status/component/boolean data.
There are no host ports, external networks, shared deployment volumes or socket
mounts. Review exact fixture/actor hashes before any execution.

## Required experiments and closed gates

Observe actual normal timing through repeated/new/restored/concurrent executions,
server restart and context tampering; pause after password and TOTP beyond 300
seconds. False, exception, timeout and unsupported-process cases must not advance
mandatory Prompts or escape into application credentials. Empty/forged POST cannot
bypass validation. Inspect only safe event/protocol fields, never secrets.

With separate issuance-experiment approval, exercise S256, absent/plain challenge,
wrong/missing verifier, exact callback, stale/operator SSO, identity switches after
final normal Prompt/before User Login and after final authorization Prompt/before
fulfillment, original-grant event replacement and non-upgrading refresh. Successful
JWTs are signature/origin verified; token contents are not logged.

The complete hold denies every minting route and drains all HTTP, worker, control
and protocol owners before inventory. Park consent/login executors before it;
restart under hold and keep stored routes denied. Empty authenticated-session
inventory does not enumerate anonymous/partial plans. After factor replacement and
all-credential revocation/reopening, try old plans parked after each factor, after
final normal Prompt before User Login, and after final authorization Prompt before
fulfillment. They must not produce qualified sessions/codes. The candidate has no
qualified epoch/plan-invalidation solution yet; a failing negative keeps lifecycle
readiness closed. No provider database cleanup or fabricated evidence is allowed.

Checkpoint 2 still requires actual browser request inventory, reviewed public
allowlist/default denial, controlled independent repair and complete credential
revocation. Scratch experiment results authorize no live provider change, owner
custody, grants or personal-data opening.

## Normal-flow simplification (2026-11-18)

Subject: the deployed `../../blueprints/alkion-lan.yaml`, not `candidate.yaml`
(which stays unchanged). Changes: username+password on one page through a
dedicated `animus-lan-normal-identification` stage embedding the existing
password stage; consent `permanent`; one plain-word checkbox per validator Prompt;
guarded `state: absent` removal of the replaced bindings; the `prompt=login`
binding to a hash of the normalised authorize request; reviewed rollback `../../rollback/alkion-lan-20261118-rollback.yaml`.

### Source verification (version/2026.8.5, commit 4ec0d19b)

The loaded backport image `a662172c` matches the tag in every module cited here
except the two backported `authenticator_validate` files (checked by hash).
Paths are under `authentik/` or `web/src/` at that tag.

- **Same `auth_method`.** The combined page checks the password with the same
  `authenticate()` and the password stage's backends
  (`stages/identification/stage.py:231-256`, `stages/password/stage.py:39-71`).
  `InbuiltBackend` sets `auth_method="password"` and empty args by `setdefault`
  whichever stage calls it (`core/auth.py:38-45,56-66`); TOTP then appends
  `mfa_devices` without changing the method (backport `authenticator_validate/stage.py:149-157`).
  The final validator therefore sees the same method and arguments, and adds the
  same `hub_policy_*` marker.
- **Timing and order.** Bindings are planned by `order` (`flows/planner.py:340`);
  the executor serves `bindings[0]` and pops it on success (`planner.py:97-122`,
  `flows/views/executor.py:421-432`). The entry Prompt stays at order 0, so
  `hub_factor_time` is still set before either factor; every validator still reads
  only its own `plan.bindings[0]`. No policy names the replaced stages.
- **Why explicit removal.** Bindings are unique only per (flow, stage, order)
  (`flows/models.py:299-304`), so the old order-10 stage would stay planned next to
  the new one. An absent binding entry whose row is already gone makes the
  importer delete an unsaved placeholder and raise (`blueprints/v1/importer.py:444-447`,
  reproduced at runtime: every re-apply failed). Each removal is therefore guarded
  by an existence `conditions` entry (`blueprints/v1/common.py:176-178,369-413`).
- **Combined-page differences.** An unknown user always fails on that page
  (`identification/stage.py:210-213`). The password stage's
  `failed_attempts_before_cancel` restart (`password/stage.py:165-175`) does not
  apply; failed attempts still fire `login_failed` (`password/stage.py:65-71`). That
  counter only restarts the flow and never locked anyone out.
- **Consent.** In `permanent` mode a stored consent makes the stage call
  `stage_ok()` on GET without a page (`stages/consent/stage.py:81-130`). It is the
  order-10 stage between the order-0 and order-20 validator Prompts, which run
  unconditionally either way. `permanent` rather than `expiring`: A7 asks for
  consent once, and an expiry would only add a page every few weeks without
  touching either validator. Any plan with a non-fulfillment stage needs the flow
  executor (`flows/planner.py:129-146`, `providers/oauth2/views/authorize.py:594-606`),
  so remembered consent cannot make authorization silent.
- **prompt=none.** Only an anonymous request is refused early
  (`authorize.py:455-464`); an authenticated one runs the same authorization flow.
- **prompt=login in stock 2026.8.5.** Application policies run in
  `PolicyAccessView.dispatch` before the authorize view's `get()`
  (`policies/views.py:62-84`), and `get()` re-authenticates only while its
  last-login marker is absent or equal to the current login (`authorize.py:552-560`).
  The marker is never cleared, and an anonymous first request goes to login without
  setting it (`policies/views.py:78-79`). Authentik never stores Django's user key
  in session data (`core/sessions.py:118-136`), so `login()` keeps the session
  (key cycled) even when the account changes; the stored `next` and marker survive.
- **Limits of the `prompt=login` binding.**
  - The `SESSION_KEY_LAST_LOGIN_UID` marker is global to the session, so a
    leftover `animus-lan-continue:` value suppresses `prompt=login` for any other
    OAuth2 provider used in the same session (today there is only one).
  - The marker survives a rollback, which restores the stock behaviour, including
    the wrong-account no-op for another user's live session.
  - The re-authentication branch returns True and relies on the order of
    operations inside Authentik's authorize view (`authorize.py:525-560`). The
    authorization entry and final validators remain the backstop, and any
    Authentik upgrade must re-qualify this branch before deploy.
  - The label is read from the executor's stored query by the request that runs
    the login check: in this 2026-11-18 flow the final Prompt POST, since the
    2026-11-23 redesign the request that runs User Login (the GET after the code
    POST; see "Native client (2026-11-29)"). A client that drops `query` there
    loses it and pays a second ceremony; T7 checks one ceremony per Connect on
    the phone.
- **Hidden-field candidate: not adoptable.** The server returns the Prompt
  challenge on every GET and advances only on a valid POST
  (`flows/stage.py:96-153`, `stages/prompt/stage.py:120-164,273-277`); a hidden
  field just takes its server default (`stages/prompt/models.py:303-306`). The UI
  renders hidden fields as `<input type="hidden">` inside a form with a Continue
  button, and submits only on that form's submit event
  (`web/src/flow/stages/prompt/PromptStage.ts:212-220,324-342`,
  `web/src/flow/stages/base.ts:113-141`). Nothing auto-submits a Prompt; only the
  autosubmit stage does (`web/src/flow/stages/autosubmit/AutosubmitStage.ts:29-36`).
  A hidden-only validator Prompt is still a page with one click, so it saves nothing.

### Isolated synthetic run

`flow-simplify/run.sh campaign` (with `T4_STATE` a private 0700 directory, then
`run.sh down`) starts the privately loaded backport image (ID checked) and the
pinned PostgreSQL on one `--internal` Docker network: no published port, no
egress, no socket, no shared volume, no real credential. `seed.py` applies
blueprints through Authentik's own importer with the owner-commissioning instance
context: the previous blueprint, the new one twice, the rollback twice, the new one
again. It then creates ten synthetic users. `actor.py` drives the flow-executor API
as the web UI does, redeems codes with PKCE and verifies the ID token signature,
and reports only components, page counts, outcomes and booleans.
`test_harness.py` checks the isolation offline.

Run 2026-11-18 at commit `da99ae5` (clean tree; blueprint sha256 `d560cd50…48ef`,
rollback sha256 `dd06188c…7689`, all recorded in `00-up.json`; receipts private,
outside the repository). A full rerun at that commit gave the same results as
the earlier campaign:

- **Blueprint apply.** Previous → new → new again → rollback → rollback → new,
  all valid and applied. After each new apply the normal flow is exactly entry (0),
  combined page (10), TOTP (30), final (40), login (50), with no order-20 binding.
  Enrollment, repair, the shared identification stage and the authorization flow
  match the previous blueprint's runtime inventory. Without the existence guards
  the second apply failed (importer exception), which is why they exist.
- **Page counts.** Pages are challenges the user answers. Every code was redeemed
  with PKCE. Each ID token passed RS256 signature, issuer and audience checks,
  carried `hub_authentication_policy` and an integer `hub_factor_time` no later
  than `auth_time`, came with a refresh token, and named the user who signed in.

  | Connect | Previous blueprint | New blueprint |
  | --- | --- | --- |
  | No session, no prompt | 8 incl. consent, 1 ceremony | 6, 1 ceremony |
  | No session, `prompt=login`, first Connect | 13 incl. consent, 2 ceremonies | 7 incl. consent, 1 ceremony |
  | No session, `prompt=login`, later Connect | — | 6, 1 ceremony |
  | Same user's live session, `prompt=login` (twice) | — | 6, 1 ceremony / 6, 1 ceremony |
  | Another user's live session, `prompt=login` | — | 6, 1 ceremony |
  | Same user's session older than 300 s, `prompt=login` | — | 6, 1 ceremony |
  | Another user's session older than 300 s, `prompt=login` | — | 7 incl. consent, 1 ceremony |
  | Login from another flow, `prompt=login` | — | 6, 1 ceremony |
  | Same user's live session, no prompt | — | 2, 0 ceremonies |

  Before the `prompt=login` binding (exploratory run, same image and new
  blueprint) stock handling gave: no session, 11 pages over two ceremonies; same
  user's live session, 2 pages and no ceremony (marker already set, so the request
  was ignored); another user's live session, 2 pages and no ceremony, so the code
  went to the other, already signed-in account; a session older than 300 s
  (either account) or a login from another flow, "Permission denied". The
  binding closes all four.
- **A8 negatives, all without a code.**
  - A user without TOTP is denied at the TOTP stage; a wrong TOTP is refused.
  - A ceremony paused more than 300 s after both factors is refused at the final
    check. A same-user session older than 300 s without `prompt` is denied.
  - Superuser and outside-group accounts are refused at the final check, also
    when `prompt=login` sends their live session back to sign in. An inactive
    account is refused on the combined page.
  - Unknown client: 400. Unregistered or near-miss redirect: "Redirect URI Error".
    Plain or missing PKCE: denied, also with `prompt=login`.
  - A session parked after TOTP and replayed after login restarts at the entry
    check. A login from the default authentication flow is denied without `prompt`.
  - `prompt=none` with no session gets a 400 error page (the native callback
    scheme cannot carry `login_required`); with a live session it stops at the
    authorization entry check.
  - A second authorization within 300 s with remembered consent also stops at the
    authorization entry check: no silent code.
- **Consent and rollback.** The first Connect per account shows consent (7 pages),
  later ones do not (6). After the rollback every Connect is back to 8 pages with
  the consent page, although the 5 stored consents remain. After re-applying the
  new blueprint the stored consent is honoured again (6 pages): remembered consent
  survives a rollback.
- **Labels.** Each of the four plain-word labels appeared at its own position in
  every run.

Not runtime-qualified here: real browser and phone rendering (combined page,
labels, Continue buttons), the Custom Tab cookie jar, the CT117 edge, the
BlueprintInstance watcher path on CT117 (the harness calls the same importer
directly), and restored/redirected flow-token plan contexts (unchanged
expressions; unit tests only). CT117 re-apply, the read-only SQL binding check and
the phone rerun stay with T6/T7.

## P1 sign-in redesign (2026-11-23)

Subject: the deployed `../../blueprints/alkion-lan.yaml` (Animus spec and plan
`docs/specs|plans/2026-11-23-p1-signin-redesign.md`, decisions 1–3 and 5–8), its
rollback `../../rollback/alkion-lan-20261123-rollback.yaml` and the read-only drift
check `../../ops/check-alkion-lan-drift`. The 2026-11-18 section above describes the
state this replaces; its rollback is superseded.

### Mechanism and why it is fail-closed

- **Gates on the granting stages.** The entry gate sits on the username+password
  binding, the login gate on the User Login binding. Both bindings are
  `evaluate_on_plan: false`, `re_evaluate_policies: true`, engine mode `all`, so
  `ReevaluateMarker` (`flows/markers.py`) runs the gate uncached in the request that is
  about to serve the stage, and a false result, a `PolicyException`
  (`failure_result: false`) or any exception caught inside the gate (`return False`)
  removes the stage (`flows/planner.py:96-115`). Without the identification stage
  there is no pending user and no `hub_p1_execution` envelope, so the login gate
  refuses (with a live session the TOTP stage may still challenge the session's own
  user, as in case 33, but nothing after it grants); without User Login there
  is no session and no `hub_policy_*` marker. Gate, PKCE and application bindings are
  pinned `enabled: true`, `negate: false`, `failure_result: false`, `timeout: 30`.
- **Entry gate.** First request: refuses restored, redirected, user-switch and
  already-authenticated (`auth_method`) plans and a plan that is not the session's;
  records `hub_p1_execution` (start time, nonce, session user, login event). Later
  requests accept only the same untouched envelope and never renew the time.
- **Login gate.** Today's final check (300 s, same subject and session, active,
  non-superuser, normal group, password method, the user's own confirmed TOTP
  devices, no `user_switch_*` key) in the request that logs in. The plan holds the
  copy of the account stored at identification, so the gate reads the account again
  (`ak_user_by(pk=…, is_active=True)`) and checks superuser status and group membership
  on that fresh row: an account deactivated or made superuser mid-ceremony is refused
  before User Login creates a session or a login event. Its success path alone writes
  the marker, now with `hub_policy_gate: animus-lan-login-gate`.
- **Authorization without stages.** With only the in-memory fulfilment stage, the
  authorize view issues the code in the request whose application policies passed
  (`flows/planner.py:129-176`, `providers/oauth2/views/authorize.py:594-606`). The
  application policy requires a fresh proof written by the login gate and bound to
  this exact request; it refuses `prompt` values other than `login`, non-query
  response modes, `request`/`request_uri`, non-GET and policy subprocesses. Single
  use: `cache.add("animus-lan/claimed-login/<event>", ..., 900)` is the last step of
  the success path; `django_postgres_cache` implements `add` as an INSERT on the
  cache table's primary key, so exactly one concurrent caller wins, and the 900 s TTL
  outlives the 300 s freshness window plus skew. A refused claim denies without
  re-authentication.
- **Notice.** A re-evaluated Deny stage after login with OD2's text, shown unless
  this ceremony's own qualified login happened. It is explanation only: if its policy
  raises, the notice is removed; an eligible user still completes and an ineligible
  user, whose User Login is already gone, has no session and no code.
- **Fail-closed entry order** (defence in depth; the importer applies the file in
  one transaction): the granting bindings are first restated with their 2026-11-18
  attributes, then their gates are bound (a gate evaluated at plan time always
  refuses), then they switch to re-evaluation, then the notice is bound, and only then
  are the validator Prompts and the authorization stages unbound. `test_blueprint.py`
  checks every prefix.
- **`hub_policy_gate`.** A plan started under the 2026-11-18 flow keeps its own
  stages after the apply (plans live in the session); its final Prompt still writes a
  marker. Requiring the gate key means such a ceremony ends without a code (measured:
  case 125). The key is internal; the policy ID and the ID-token claims are unchanged.

### Residual risks (decision 6)

A stage whose policy bindings are all disabled or deleted runs
(`PolicyEngine.empty_result`, `policies/engine.py`), and so does a stage binding with
`re_evaluate_policies` off (below the API: its serializer refuses both evaluations
off). An extra always-true binding under engine mode `any`, or the application switched
to `any`, has the same effect. Superusers, a blueprint apply or an RBAC grant can make
these changes. For a gate, an ineligible account gets a session but no code, because
only the login gate writes the marker; for the application binding, any signed-in
account gets a code. The campaign runs each case and records what it gives; the drift
check flags every one (cases 70–109). The follow-up (OD3) is an API check of the proof
claim on training requests.

### Install path (decision 8, corrected)

The worker mounts the whole `blueprints/` directory and applies every non-hidden
`.yaml` there as its own instance (`blueprints/v1/tasks.py:121-143`, `153-185`); it is
not limited to `alkion-lan.yaml`. Backups and rollbacks therefore live outside it.
The rename itself is not a watched event (the watcher filters created/modified), but
creating the hidden `.alkion-lan.yaml.new` is: it schedules a discovery, which in the
isolated run found the renamed file and applied it within seconds, through the one
existing instance and its context, exactly as the explicit Apply does (case 08). So no
ceremony may be open from the moment the hidden file is written. A failed apply that
deletes the instance would be rediscovered with an empty context, which closes
issuance (`check_blueprint_v1_file`); the drift check reports the context.

### Rollback chain

The current rollback file is [the one of 2026-12-23](#public-access-2026-12-23). What
follows describes the step before it.

`alkion-lan-20261123-rollback.yaml` = `c693d82` + guarded `state: absent` removal of the
two gate bindings and the notice binding + engine mode reset to `any`; valid only from
the redesigned state. The 2026-11-18 rollback is marked superseded: after the redesign
it would reset the login binding while its gate stays bound, refusing every login.
Unlike the forward file, the rollback's entry order is **not** claimed or tested to be
fail-closed prefix by prefix (it is `c693d82` with the removals inserted after the
bindings they belong to); it is safe only because the importer applies a file in one
transaction, so no prefix is ever live.

### Pinned reviewed files and the daily check

The drift check derives its expectation from the file it reads, and the worker applies
any edit to `blueprints/alkion-lan.yaml` by itself, so an edited, applied file would
match itself. The check therefore also requires the file's sha512 to be one of the
reviewed values passed with `--expect-sha512` (repeatable; at least one is mandatory,
otherwise exit 2; an unpinned file is a FAIL even when everything else matches). The
reviewed values at this branch (the first line and the rollback of 2026-12-23 are the two
to pin; the last line is kept for the history):

| File | sha512 |
| --- | --- |
| `blueprints/alkion-lan.yaml` (forward) | `a7ff9e366a0e932dac322a9abe6c92bdffecbe19d9316eea86a0edd6da83f68d0f70fe4992121d30cb074461b3f45f0503c139cc6b750eb28909090f4deaec4d` |
| `rollback/alkion-lan-20261223-rollback.yaml` | `a4c95fee09e3867fce94fc1d61fa098e91a3f56107b9f9367c5f89b7a6b3e7b9966e40d67180c289f02a86df1732a0e0bd30157338af5228aec18f2ad78865ad` |
| `rollback/alkion-lan-20261123-rollback.yaml` | `d36b69bbda4c103b934f77859d4a52b7cb682a913503b7da5cd1a0a5fbeea6bf668c6da12976cf06e05579bb23d79023e842e1cdbe9a6cd58dab1baa84ff7ff2` |

The T5 daily timer (root, from the stack directory on CT117, installed only with the
owner's GO) runs exactly this, and logs its PASS/FAIL line to the journal:

```sh
ops/check-alkion-lan-drift --db-container "$(docker compose ps -q auth-postgres)" \
  --setting-from "$(docker compose ps -q auth-server)" \
  --setting-from "$(docker compose ps -q auth-worker)" \
  --blueprint blueprints/alkion-lan.yaml \
  --expect-sha512 a7ff9e366a0e932dac322a9abe6c92bdffecbe19d9316eea86a0edd6da83f68d0f70fe4992121d30cb074461b3f45f0503c139cc6b750eb28909090f4deaec4d \
  --expect-sha512 a4c95fee09e3867fce94fc1d61fa098e91a3f56107b9f9367c5f89b7a6b3e7b9966e40d67180c289f02a86df1732a0e0bd30157338af5228aec18f2ad78865ad
```

Both pins stay in the unit so the check keeps passing after a reviewed rollback (the
live file then holds the rollback). Keep the pins in the root-owned unit, not in the
stack directory: whoever can write the stack directory can also edit the script, so
the pin protects against an out-of-band or accidental blueprint edit, not against a
root compromise. Any blueprint change needs new pins from its review.

### Re-qualification triggers

Re-run this campaign before any Authentik upgrade, and after any change to: the
authorize view's order of policy check, `max_age`/`prompt=login` handling and
fulfilment (`authorize.py:525-606`); `FlowPlan.requires_flow_executor`;
`ReevaluateMarker` and plan re-evaluation; `PolicyEngine.empty_result` and binding
evaluation; `SESSION_KEY_GET` and the stored `next`; `django_postgres_cache.add`;
the blueprint watcher and discovery. Since 2026-12-23 also: how Authentik reads the client
address (`ClientIPMiddleware`, trusted proxies), and the executor planning a session and
handling its form in one request.

### Isolated campaign at the final tree (2026-11-24)

Every command below ran in the infra worktree at `3220d52` with a clean tree; the
commit that adds this section changes only this README. Case numbers are receipt
file prefixes. Receipts are private, outside the repository (Animus
`.data/hosting/p1-redesign-20261123/t1/campaign-20261124b/`); they hold page counts,
outcome classes, booleans, counts and claim names only. An earlier full run at
`e8aa135` (receipt list `19005693…48c1`) predates the login gate's database re-read and
the drift pin; its outcomes were the same except mid-ceremony deactivation (below).

| File | sha256 |
| --- | --- |
| `blueprints/alkion-lan.yaml` | `5eb3a9695c034572fc18da682c333b7f92cc3dc21c1c524c9f20e0482e172013` |
| `rollback/alkion-lan-20261123-rollback.yaml` | `25eb7b3b4a05246a7a882070c4d3f927bb1be3e20675f83b7aafdc482fa6e0e6` |
| `ops/check-alkion-lan-drift` | `d112f7278a2f7a7daab2f20ab5c049b6d9b83194ca1ae1ff9ef5386fe22a89b9` |
| `qualification/p1/redesign/actor.py` | `6b5ea37506778af64b08c43f6d47f652b14e6a36885044c5c33b02264069152d` |
| `qualification/p1/redesign/seed.py` | `192f46ef84862151a287c1b056684db2d0902ce70606a50284850fd75b7b109b` |
| `qualification/p1/redesign/run.sh` | `5dd6059abceae3963e31773dcba7f53ea8233b4e04313dcd9ba10c075a9658be` |

The reviewed sha512 pins are in
[Pinned reviewed files and the daily check](#pinned-reviewed-files-and-the-daily-check).

**Checks (`command` → result):**

- `python3 -m pytest -q -p no:cacheprovider stacks/ct-animus/test_blueprint.py stacks/ct-animus/ops/test_check_alkion_lan_drift.py stacks/ct-animus/qualification/p1/redesign/test_redesign.py stacks/ct-animus/qualification/p1/redesign/test_harness.py`
  (a venv with pytest and PyYAML) → 72 passed, 213 subtests passed.
- `python3 stacks/ct-animus/check-config.py --self-test` → five PASS lines, exit 0.
- `git diff --check origin/master..HEAD` → clean.
- `T4_STATE=<new private 0700 dir> stacks/ct-animus/qualification/p1/redesign/run.sh campaign`
  → `{"campaign": "done"}`, exit 0, 2026-11-24 13:20–14:09 UTC, 122 receipts.
  `00-up.json` records commit `3220d52`, `tree_clean: true`, Auth image ID
  `sha256:a662172cf4530a83982dfdea9ce5e41aebb66b9d7ade9e90cf22394e0724c38a` and the
  six hashes above. Every `run.sh drift` in it passes the forward, rollback and
  deployed (`c693d82`) sha512 as `--expect-sha512` pins.
- `run.sh down` → `{"down": true}`; `docker ps -a` and `docker network ls` → no
  `p1g-*` container or network left.
- Receipt hashes (sha256, first 8 and last 4 hex digits): `SHA256SUMS` over all 122
  receipts `1406e5585242406be77e1d5acaf782ddcc86c3fac94a33eefff0405d46cd794e`;
  `00-up` `fdf34e56…5e6c`, `21-main` `0fb47aba…dc50`, `22-negatives` `05fa152e…f3fe`,
  `26-single-use` `ec01bdef…a2cd`, `27-refresh` `dafe5514…0edb`,
  `30-deactivated-mid-ceremony` `d11b15cc…7945`, `30b-deactivated-logins`
  `e72d948f…4767`, `39b-drift-edited-applied` `d2915533…f34c`, `120-across-rollback`
  `80ac98d5…d611`, `122b-drift-rollback-against-base` `71d81ab3…5601`,
  `125-across-apply` `eac4a637…26c2`, `128-actor-reforward` `db72fb5e…1be9`.

**Apply, install and the pin.** The `c693d82` blueprint was discovered with an empty
context (issuance closed), then applied with the owner-commissioning context (02);
`run.sh drift base` → PASS (05). `run.sh install forward` (hidden file, mode 644
kept, worker read the same bytes, `alkion-lan.yaml` the only file; 07), and within
60 s, with no explicit Apply, the watcher had applied it through the one instance
with its context unchanged (08). All 24 applies in the run were valid, without
warnings, successful, with `last_applied_hash` equal to the file's sha512 and one
instance. `run.sh drift forward` → PASS (11: 20 stage bindings, 5 policy bindings,
13 expressions, 1 mapping, 1 brand, 1 instance). An edited forward file (one
unreviewed line appended) installed and applied (39a) matched itself in every
respect; `run.sh drift edited` → exit 1 with the single difference "blueprint file
sha512 is not one of the pinned reviewed values" (39b). Re-applying the forward file:
PASS again (39c, 39d).

**B1 pages.** One ceremony each. Every code was redeemed with PKCE; every ID token
passed RS256, issuer and audience checks, carried `hub_authentication_policy`
`animus-password-totp-mechanism-v2` and an integer `hub_factor_time` ≤ `auth_time`,
came with a refresh token and named the connecting user; reusing the code at the
token endpoint was refused.

| Connect (`prompt=login` unless noted) | Deployed `c693d82` | Redesign |
| --- | --- | --- |
| No session, the account's first Connect | 7 incl. consent (04) | 2 (21 `other_user_first`, and every `p1g-*` account) |
| No session, later Connect | 6 (04) | 2 (21) |
| Same user's live session, twice | — | 2 / 2 (21) |
| Another user's live session | — | 2 (21) |
| No session, no `prompt` | — | 2 (21) |
| Same user's session older than 300 s | — | 2 (20-slow-stale) |
| Another user's session older than 300 s | — | 2 (20-slow-other-stale) |
| Login from the default authentication flow | — | 2 (22) |
| After the rollback / after re-applying | 6 (124) | 2 (128) |

**B2 negatives, all without a code.**
- No TOTP device: denied after 1 page. Wrong TOTP: refused. Ceremony over 300 s
  after the password, after TOTP or on the page: the notice after 2 pages (20).
  Same user's stale session without `prompt`: denied.
- Superuser or outside the group: the notice after 2 pages; with their own live
  default-flow session and `prompt=login`, a fresh ceremony and then the notice.
- Inactive: refused on the username+password page. Deactivated mid-ceremony after
  the password or after an accepted TOTP (30): the login gate reads the account
  again and refuses, so the flow ends at the notice; no session, and `run.sh seed
  logins:p1g-deact,p1g-deact-b` → 0 login events and 0 sessions for both (30b). (At
  `e8aa135`, before the re-read, the after-TOTP case logged in for one request and
  `AuthenticationMiddleware` then logged it out with a 400.)
- Unknown client: 400. Unregistered or near-miss redirect: "Redirect URI Error".
  Plain or missing PKCE: denied, with and without `prompt=login`.
- Restored plans (forged flow tokens, login and full variants; 25): the notice, 0
  pages, no session. Redirected plan (29): the notice, no session. Cookies parked
  after TOTP and replayed after login (22): a new ceremony is required.
- Another flow's login: without `prompt` denied; a direct normal-flow login with
  no authorize request: denied without `prompt`.
- User switch (only reachable by pointing a brand flow at the Alkion flow, which
  the drift check flags; 32, 35): "add user" (33) never reached a login, the
  session stayed with the original account; "switch" (36) showed the notice after
  one page. Drift PASS again after the brand was restored (38).
- `prompt=none`: no session → 400, live session → denied. `prompt=consent`,
  `login consent`, `none login`, `response_mode` `form_post` or `fragment`, and
  `request_uri`: denied on a live session and after a full ceremony bound to that
  request. A `request` object: `request_not_supported` (400) before any page. A POST
  of the bound request: 400; the GET after it gets the code.
- Silent authorization within 300 s (a new request, no `prompt`): denied. An exact
  replay of a fulfilled request, with or without `prompt=login`: denied without
  re-authentication.
- `run.sh seed sessions` (111): none of `t4-notp`, `t4-inactive`, `t4-slow-a`,
  `p1r-slow-d`, `p1r-slow-e`, `p1r-forge`, `p1g-deact`, `p1g-deact-b`, `p1g-redir`
  has an Authentik session. `t4-nogroup` and `t4-admin` have one only from their
  deliberate default-flow logins.

**B3 faults** (each restored by a valid re-apply; the drift check flagged each):

| Fault | Eligible account | Outside-group account | Drift |
| --- | --- | --- | --- |
| Entry gate raises (41) | notice, 0 pages, no session | — | expression differs |
| Login gate raises (45) | notice after 2 pages, no session | — | expression differs |
| Notice raises (49) | code, 2 pages | no code, no session; loops through new ceremonies (7, to the harness's 13-page limit) | expression differs |
| Application policy raises (53) | session, access denied | — | expression differs |
| PKCE policy raises (57) | session, access denied | — | expression differs |
| Login gate negated (61) | notice, no session | session, notice, no code | `negate is True` |
| Entry gate negated (65) | notice, 0 pages, no session | — | `negate is True` |

**Residual cases (decision 6), recorded, not passes** (70–109). Each was made by
model save or delete; `run.sh drift forward` exited 1 naming the change, and PASS
after the restore.

| Case | Eligible | Outside group | Drift reported |
| --- | --- | --- | --- |
| Entry binding disabled | notice, no session | notice, no session | `enabled is False` |
| Login binding disabled | session, notice, no code | session, notice, no code | `enabled is False` |
| Login binding deleted | session, notice, no code | session, notice, no code | declared but not bound |
| Login `re_evaluate_policies` off | session, notice, no code | session, notice, no code | `re_evaluate_policies is False` |
| Login: extra always-true binding, engine `any` | code | session, notice, no code | engine mode `any`; extra binding not declared |
| Application binding disabled | `prompt=login` loops to a second ceremony, no code | default-flow session, no `prompt`: **code** | `enabled is False` |
| Application binding deleted | as above | **code** | declared but not bound |
| Application engine mode `any` | code | default-flow session, no `prompt`: **code** | `policy_engine_mode is 'any'` |

**B4 single use.** One qualified login, its request sent 8 times at once: exactly 1
code, 7 denied, and a 9th request afterwards denied (26). Sequential exact replay:
denied (21).

**B5 rollback.** With two ceremonies parked under the redesign (after the password,
after TOTP), the rollback applied (120): both ended with the notice, no code. The
rollback again (121): valid, no warnings. `run.sh drift rollback` → PASS (122).
`run.sh drift base` → exit 1 with one difference only, the file sha512 against
`last_applied_hash` (122b). Inventory 123 against 06: the normal, enrollment, repair
and authorization bindings, the application bindings, every deployed expression
hash, consent, Prompt fields and identification stages are identical; the unbound
`animus-lan-entry-gate`, `-login-gate` and `-denied-notice` policies remain. Connect
after the rollback: 6 pages, code (124). Re-applying the redesign with two
ceremonies parked under the rolled-back flow (125): each finished its old flow and
was sent to a second ceremony (`hub_policy_gate` missing), no code. Again (126):
valid. `run.sh drift forward` → PASS (127); Connect: 2 pages (128); inventory 129
equals 12.

**B6 neighbours.** Enrollment and repair bindings are identical to the deployed
ones (12 and 129 against 06). ID-token claim names are identical before and after
(04 against 21): `acr amr aud auth_time exp given_name groups
hub_authentication_policy hub_factor_time iat iss jti name nickname nonce
preferred_username sid sub`. Two real refresh exchanges (27): signatures verified,
the same `sub`, `hub_authentication_policy`, `hub_factor_time` and `auth_time`,
`hub_factor_time` ≤ `auth_time`, a rotated refresh token; only `nonce` is absent
from the refreshed ID tokens.

**Argued from source only, with reasons:**
- *Policy subprocesses.* 2026.8.5 runs a binding in-process unless the current
  process is a daemon (`policies/engine.py:164-170`); request handling is not, so
  the gates' `_MainProcess`/daemon refusal is not reachable from a request.
  Unit-tested.
- *Gate timeout.* `timeout` applies only to subprocess evaluation
  (`policies/engine.py:174-176`), which the gates refuse; it is pinned so the drift
  check covers it.
- *A crash outside the expression.* `PolicyProcess.run` turns any exception into
  `PolicyResult(False)` (`policies/process.py:133-145`); the campaign injects
  expression errors (`PolicyException` → `failure_result`) only.
- *A change of session user or login event during one ceremony.* Needs a second
  login in the same browser mid-ceremony; both gates compare the recorded envelope.
  Unit-tested.
- *A superuser grant or a group change mid-ceremony.* The login gate checks both on
  the account read again (`ak_user_by`; `is_superuser` is computed from the fresh
  row's groups); the campaign runs deactivation only. Unit-tested.
- *An unconfirmed or another user's TOTP device in `mfa_devices`.* The validate
  stage records only the verifying device of the pending user; the login gate's
  refusal is unit-tested. The device rows are not read again.
- *The policy's own `request` refusal.* The authorize view rejects a request object
  first (`providers/oauth2/views/authorize.py:160-172`); unit-tested.
- *Partial files.* The importer applies a file in one transaction, so no prefix is
  observable; `test_fail_closed_entry_order` checks every prefix of the forward file
  (the rollback's order is not fail-closed and relies on the transaction alone).
- *Hourly discovery and RBAC.* Discovery runs the same apply task through the same
  instance as cases 08 and the explicit Applies. The residual cases write the same
  rows an admin, an apply or an RBAC-granted API call would; `re_evaluate` off is
  possible only below the API.
- *Claim expiry.* Not waited for: the 900 s claim outlives the 300 s proof, which
  both the login gate and the application policy check.

Still to run on CT117 and the phone (T5/T6): B1 on the device, B7 (D8), B8 and B9.

## Native sign-in spike harness (2026-11-29)

Animus spec and plan `docs/specs|plans/2026-11-29-alkion-native-signin.md`, task T1.
`native/` adds a standalone entry point to the isolated harness above. It does not change the blueprint, the
rollback, the drift check, the edge or anything under `redesign/`. The 2026-11-24 table
above stays the historical record and is not re-pinned; `native/test_native_harness.py`
checks that the `redesign/` files have the hashes of the newest table, now the one under
[Public access](#public-access-2026-12-23).

- `native/run.sh up|install|apply|seed|drift|down` calls `redesign/run.sh` unchanged;
  `down` also deletes the native accounts file.
  - `seed-native users|sessions` creates fresh synthetic `nat-*` accounts through the same
    `ak shell` path (`seed_native.py`, passed as code), with secrets only in
    `$T4_STATE/native-users.json` (0600).
  - `native SET...` runs `native.py` in a throwaway container on the same `--internal`
    network with the actor's flags and read-only mounts.
  - `campaign` is the recorded sequence; since T4 it is the campaign in the next section.
  - `probe` runs the compiled Dart probe (T4, next section).
- `native.py` mimics Alkion's native sequence (spec decision 1):
  - discovery;
  - a fresh jar per ceremony;
  - authorize, with the slug derived from its `Location` in the spec's check order;
  - one executor URL built with an explicit `quote_plus` encoder and the same `query` on every request;
  - the callback taken from the second authorize `Location`, never fetched;
  - a token POST with no Cookie.

  It records structure only: components and fields, cookie names and attribute shapes,
  CSRF, each step's status and `Location` shape, the executor byte match, screens and
  ceremonies. It also records a request trace of method, path, query keys, header names
  and body keys. Passwords, codes, verifiers, cookie values and tokens never leave the
  container; the callback `code` and Set-Cookie values are masked before capture.
- `redact.py` is the allow-list redactor and the mandatory gate (spec decision 10):
  - fixed strings;
  - UUIDs, dashed or 32 hex digits;
  - the raw `device_uid`, `application_pre` and `X-authentik-id` values, which must be placeholders.

  It also checks that the executor byte relation still holds in the redacted output.
  Raw captures, records, redacted captures, gate results and `SHA256SUMS` go to
  `$NATIVE_OUT` (default `$T4_STATE/native-results`), in 0700 directories with 0600 files.
  Only redacted captures are fixture candidates.

```sh
T4_STATE=<new private 0700 dir> qualification/p1/native/run.sh campaign
T4_STATE=<same dir> qualification/p1/native/run.sh down
python3 -m pytest -q -p no:cacheprovider qualification/p1/native/test_native_harness.py
```

## Native client (2026-11-29)

This section records plan task T4: the T1 harness promoted to the native qualification
(N1–N5 and N8). It was revised after the T4 review (ACCEPT-WITH-FINDINGS).
- **Historical tables.** The 2026-11-24 table in [Isolated campaign at the final tree](#isolated-campaign-at-the-final-tree-2026-11-24)
  is historical and is not re-pinned.
- **What changed.** Only `native/` and this README.
  - `git diff --stat origin/master..512745a` (every path in the repository) lists only `stacks/ct-animus/qualification/p1/native/*` and this README.
  - So `blueprints/`, `rollback/`, `ops/`, `qualification/p1/redesign/` and the edge (`stacks/ct-mgmt/`) are unchanged.
  - The drift pins stay `e5c5d91f…` (forward) and `d36b69bb…` (rollback).
- **Earlier runs, all superseded:**
  - The first T4 run at `e0829d7` (receipts `t4/campaign-20261130/`) predates the review fixes.
  - The runs at `0b86fb5` and `48b2286` (`campaign-20261130b`, `-c`) are superseded too.
    - Run `-c` stopped by design: the gate failed closed on a harness value that also appeared in a set name, and the redacted capture was deleted.
    - That run left its background sets running. `down` now removes every container on the harness network, which is how it was cleaned up.

**What `native/` holds:**
- `native.py` mimics the client.
  - It follows only a 302, the same as Alkion. A 3xx to the callback is `refused`.
  - The request bound is 12 (spec decision 1.7 as revised after T1).
  - Cases: the rest of N4, the replays, `query` dropped, a changed second authorize, and first-authorize variants.
  - Harness-only steps are evidence, never part of the client trace: an authorize GET after a refusal, authorize replays, a second token POST with the same code, and a changed second authorize.
- `run.sh probe CASE` runs the Dart probe from public Alkion (`app/tool/animus_native_signin_probe.dart`).
  - It is the container entrypoint in the pinned Auth image (ID checked), mounted read-only, with `--cap-drop ALL --security-opt no-new-privileges`.
  - The binary is pinned to sha256 `f96e008681d6e3fd5b30874bb9145ea806a57458eea49a089df819466fe857ed`, built from Alkion `ff9d4d86` with `dart compile exe`; any other binary is refused. It runs in the pinned image (glibc 2.41).
  - Its credentials arrive on stdin only.
  - `probe.py summary` fails unless:
    - a code means exactly one token POST, and no code means none;
    - the wire shows no Cookie on it;
    - wire and trace agree by kind;
    - the happy trace equals the T2 file.
- `wire.py` is a byte relay (alias `wire-relay`) that every probe socket goes through. It records, per request, the kind, the method and the header names as the server receives them, never a value.
  - This is server-side evidence for **the probe's own token POST, not the app's SDK exchange.** The SDK exchange is covered by the Alkion host tests and the phone run.
- `redact.py` is the allow-list redactor and the gate. It fails closed:
  - Dictionary keys and response header names must be in the sets observed against the pinned image. Anything else becomes `redacted_key` or `Redacted` and fails the gate.
  - Beyond the fixed strings, UUIDs and keyed values, the gate also fails when any raw string leaf of the capture comes back as an output leaf, or, at 16+ characters, inside one.
  - The only exemptions are allow-listed literals and public protocol names.
  - A failing capture's redacted file is deleted and `split` exits 1.
  - `gate` and `trace` exit 1 on a finding or an unequal trace, and the campaign stops.
  - `summary` writes `SHA256SUMS` over every receipt written so far, then `summary.json`. Three files are outside `SHA256SUMS`:
    - `SHA256SUMS` itself;
    - `summary.json`, written after it and holding its hash;
    - `down.json`, written later by `run.sh down`.

    The receipts table below lists the hashes of all three.
- `happy.trace.json` is the T2 trace file, copied unchanged from Alkion `ff9d4d86`.

**Run** (infra `512745a`, clean tree, 2026-11-30 15:29–15:36 UTC):
- `T4_STATE=<new private 0700 dir> NATIVE_PROBE=<binary> native/run.sh campaign` → `{"campaign": "done"}`, exit 0.
- `cd native-results && sha256sum -c SHA256SUMS` → all 151 files OK.
- `native/run.sh down` → `{"down": true, "native_users_removed": true, "harness_objects_left": 0}`, saved as `down.json`. `docker ps -a` and `docker network ls` show no `p1g-*`.
- Receipts are private (Animus `.data/hosting/native-signin-20261129/t4/campaign-20261130d/native-results/`).

| Receipt | sha256 |
| --- | --- |
| `SHA256SUMS` (151 files) | `daff2a2888e0b1b1777d2d0a422bb0cad3a3e4db76e3df9431b3472d47cfa090` |
| `summary.json` | `4da1f5ed1133f55356664e1c65a4994f5ede89581e27a7dbdb35dbb089c1af06` |
| `down.json` | `7bb393cd0f441ae21f77230830d4b617aa0b2ab9078e59312cd2a2ad9ce0ced8` |
| `steps/00-up.json` | `4d84b6603de0417f4908798ccd4664c32b9985ce760a911267fd9efab3ebd205` |

| File at `512745a` | sha256 |
| --- | --- |
| `qualification/p1/native/native.py` | `238260601a7758ec5d8e6765767a089ff91472e435ebef72a7a15de81313cc3c` |
| `qualification/p1/native/seed_native.py` | `07e49f08a8dbb00fe98e20b1692db8d037eb38ecbd888ecd1d1579a395ef2564` |
| `qualification/p1/native/redact.py` | `25a85fddf59f9b6aeb58a9011f2619be6ecdb97498c6b5edc2cc05ac31ef4455` |
| `qualification/p1/native/run.sh` | `5958525d600e626342d8629d819bc4f9316bb94d3d0271dad1fee5cc62f3bb3c` |
| `qualification/p1/native/wire.py` | `8b379921eea555bdb70a0c27afae317f6c09b69c6fc1a7c3046f8c6be8d5bd0a` |
| `qualification/p1/native/probe.py` | `a714895760cb5e934c684e714ad9bb0d726d53d4519071c42439762a58d14504` |
| `qualification/p1/native/happy.trace.json` | `9d4a6ffc4d8b9d2eb7f2803a9cf251e58435be31dd16905d598ac32e0595cd1f` |

**After the run** (T4 re-check, 2026-11-30). The campaign-d receipts above were made at `512745a`, so they predate the commits below. The pinned hashes in the table differ from the branch head for `run.sh`, `native.py` and `redact.py`.
- **`run.sh` (teardown).**
  - `down` now removes every container on the harness network with `docker rm -f -v`. Campaign d's `down` removed the Postgres container without `-v`, before `redesign/run.sh down` could, and so orphaned its anonymous data volume. That one volume (created 15:29:00Z, a synthetic Authentik Postgres data directory) was verified by creation time and directory structure, then removed by name.
  - `down` now records the volumes those containers mounted and counts any left in `harness_objects_left`.
- **`run.sh` (other changes).**
  - The mimic container also gets `--cap-drop ALL --security-opt no-new-privileges`.
  - `native` removes its temporary file through an exit trap, also when `split` fails.
- **`native.py`.** An `xak-flow-redirect` whose `to` is the callback is now `refused`, as in Alkion. The real server never sent one. The comments were also corrected.
- **`redact.py`.** One comment changed.
- **Not rerun.** The campaign was not rerun for these changes.
- **Check at the head.** `run.sh up`, the forward apply, the happy set and `down` were rerun at the head. The result was a code with 0 gate findings, `{"harness_volumes_checked": 1, "harness_objects_left": 0}`, and no `p1g-*` container or network and no dangling anonymous volume afterwards.

| File at the branch head | sha256 |
| --- | --- |
| `qualification/p1/native/native.py` | `4ffed1f01c27acd38caa084580877ec6a787dc5218027aaff472fa662d00228c` |
| `qualification/p1/native/redact.py` | `d8dced67d21a8b4f8f17a3cea37979ecf6666e7e46e603354ca87116c0886cd4` |
| `qualification/p1/native/run.sh` | `d9b7c622eb19c617899994b8283f7a6388eb3bd41faf0f9dadac7109059b6f63` |

**Drift (N8).** Every check used the existing pins and passed:
- `run.sh drift forward` before the native cases (04) and after them (19);
- `drift rollback` (21);
- `drift forward` after re-applying (25).

All three applies were valid, with no warnings.

**Traces** (spec decision 10). Each comparison is automated and exits 1 when unequal; all five are equal:
- the mimic's happy client trace against `happy.trace.json` (18a);
- the probe's happy trace against it (18b);
- the probe against the mimic for the wrong password (18c, 9 entries);
- the probe against the mimic for the rollback (23b, 2 entries);
- the mimic's reforward trace against the file (26b).

**Dart probe:**

| Case | Result |
| --- | --- |
| Happy | 2 screens, 2 POSTs, code redeemed (200). `hub_authentication_policy` matches, `hub_factor_time` ≤ `auth_time`, claim names as P1 B6 |
| Wrong password | `credentials`, `credentials:incorrect`, `code`: one ceremony, code redeemed |
| Rollback | `unsupported` at the first Prompt: 0 POSTs (the relay saw only discovery, authorize and one executor GET), no code |

On the wire, each token POST of the probe's own exchange carried `User-Agent, Content-Type, Accept, content-length, host` and no Cookie.

**N4 coverage produced by the real server** (Python mimic, one synthetic account per ceremony). Every refusal was followed by a harness authorize GET in the same jar, and none got a code.

| Case | Result |
| --- | --- |
| Happy and reforward | 2 screens, 1 ceremony, code. The executor URL byte-matches every 302 |
| Wrong password, wrong code | Retried in one ceremony, code |
| Unknown user, inactive | The credentials screen again with `response_errors` ("incorrect"), no session |
| Outside group, superuser, no device | `refused` (`access-denied`), no session |
| Deactivated after the password or after the code (parked, `redesign/run.sh seed deactivate:`) | `refused`, 0 sessions, 0 login events |
| Over 300 s after the password, after the code, or on screen 1 (real 305 s waits) | `refused` (the notice), no session |
| `query` dropped on the code POST, as the client | The 302 points at the query-less URL and fails the same-URL check: `unsupported`, no session, no code |
| `query` dropped from the code POST on | The login happens unbound, then a final redirect to `/`: `unsupported`, a session but no code (accepted residual) |
| `query` dropped on the code POST only, put back by the harness on the next GET | Code: the executor stores `query` on every request, so the login request is bound again (a server fact, not client behaviour) |
| Code replay at the token endpoint | 400, no tokens |
| Authorize replay | Same jar: HTML 200 denial. Fresh jar: a new ceremony. A new request without `prompt` in the same jar: HTML 200 denial |
| Second authorize with another `state` | The server issues the code. The proof binds `client_id`, `redirect_uri`, `code_challenge` and `code_challenge_method` (the login gate's label at `alkion-lan.yaml:715` and the application policy at `:401`), not `state`, and the code is PKCE-bound. The client refuses the callback on its state check |
| Second authorize with another `code_challenge` | 302 into a new ceremony: the client ends `refused`. The original request then still gets its code, harness only |
| First authorize with `prompt=none`, `response_type=token` or an unregistered redirect | HTML: `unsupported`, nothing sent |
| First authorize with no `prompt`, `plain` PKCE, `response_mode=fragment` or scope without `openid` | The normal flow starts (closed on screen 1 here). That the application policy refuses these at the end is P1 B2, not rerun here |

Sessions (inventories 17 and 27) exist only for:
- the accounts that got a code;
- `query` dropped from the code POST on;
- both changed second authorizes, whose login ran before the change.

**N4 coverage by Alkion fixture mutation only.** The real server did not produce these shapes, so they are covered by the T2 host tests that change one field of a captured reply:
- a callback (code or `error`) on the first authorize;
- an `error` callback or a 4xx/5xx on the second authorize;
- a first-authorize `Location` with another origin, `%2F`, a backslash, two `next` values or a `flow_token`;
- a changed slug or host;
- too many hops;
- an oversized reply;
- a `Secure` or deleted cookie.

**Redaction.** The 28 redacted captures and 28 records files had 0 gate findings; the raw files had 20–103 each. The redacted rollback capture is byte-identical to T1's (`88b2d7db…`).

The other T1 captures now differ only outside the Alkion fixtures' slice:
- The JWKS key `x5t#S256` is kept by the allow-list where the pattern used to drop it.
- The negative cases add a harness authorize GET.

The Alkion fixtures keep only `authorize` and `executor` exchanges.

## Public access (2026-12-23)

Subject: the changes for sign-in from the internet (Animus spec and plan
`docs/specs|plans/2026-12-23-public-access.md`, 3.7): Authentik 2026.8.7 with the same
backport, ten tries per connection, no empty code page, the website's return address from
a setting, the drift check for it, and `../../rollback/alkion-lan-20261223-rollback.yaml`.
The tables of the older campaigns above stay as they were recorded.

- **Guess limit** (first lines of `animus-lan-entry-gate`). A sent form takes one of ten
  slots of its connection (an IPv4 address, an IPv6 /64, a mapped IPv4 address as IPv4)
  with `cache.add`. Reading the slots and claiming one is a single step per connection,
  under a PostgreSQL advisory lock in a short transaction, so any number of forms at the
  same moment get ten slots. `cache.add` alone does not ensure that: it first deletes an
  expired row and then inserts, so two forms could take the same slot when old ones had
  just expired (a review found it: 20 to 26 of 40 were looked at). The single-use rule needs
  no lock, because its key is used once and has no expired row. The lock is over before the
  password is checked, two connections never wait for each other, and a form that waits
  longer than 3 s is refused. The claim comes before every other check of the rule,
  because Authentik plans a new session and handles its form in one request. Each slot is
  free again 900 s after its own use. No slot, no usable address
  (`255.255.255.255`, Authentik's stand-in) or any error: the page is removed, and neither
  the name nor the password is looked at. Opening the page takes no slot.
- **A form from another website** (`Sec-Fetch-Site: cross-site`, set by the browser and out
  of a page's reach) is refused without taking a slot, or a hidden form elsewhere could use
  up the visitor's ten tries. The ingress must pass that header on. A browser too old to
  send it is not covered.
- **No answer about names.** Every try gives the same status, headers and body whether the
  name exists, is inactive, has no code app or is unknown: the page no longer repeats the
  name (`show_matched_user: true`; with `false`, only an unknown one came back), and the
  rule drops the name of an earlier form before anything else, or the notice would show it.
  The time is not quite equal: see the table below.
- **A proxy without the header.** When a trusted proxy sends no, an empty or a broken
  `X-Forwarded-For`, Authentik takes the proxy itself as the client. All such requests
  then share the ten tries of that one address. The ingress must always send the header.
- **Code page** (`animus-lan-code-page`). Shown only when this sign-in has identified a
  stored account, so a refused form ends in the notice in the same answer. It grants
  nothing: the login gate wants the account's own TOTP device in every case. Its binding
  has `failure_result: true`, so an error shows the page.
- **Return address.** See [the operations guide](../../ops/README.md#return-address).
- **Way back.** `alkion-lan-20261223-rollback.yaml` = the file deployed before (`153c1be`)
  + engine mode `any` of the code-page binding + guarded removal of its rule. That file
  sets `show_matched_user` and the text of the refusal itself, so both come back too. It is valid
  only from this state and works on both images. To go further back, apply it first and
  then `alkion-lan-20261123-rollback.yaml`: that older file alone would leave the code page
  hidden and refuse every login.
- **The same holds for the deployed file itself.** Putting the old `alkion-lan.yaml` straight
  back over the new state refuses every login (measured; the drift check reports the
  leftover rule). Apply the rollback file first. After that the old file can be applied and
  the old drift check passes with its old pin, on the old image too (measured).
- **Images.** `redesign/run.sh` checks an image by its user and the three files the backport
  installs. The recipe and both checksums are in the Animus repository,
  `infra/authentik/image/`.

```sh
T4_STATE=<new private 0700 dir> OLD_AUTH_IMAGE=<old image> qualification/p1/redesign/run.sh campaign
T4_STATE=<other private 0700 dir> NATIVE_PROBE=<binary> qualification/p1/native/run.sh campaign
```

**When a campaign has passed.** It prints `{"campaign": "done"}` and exits 0 only when
`check-receipts.py` finds every receipt as `expected/redesign.json` or
`expected/native.json` describes it. A different value, a missing, empty or additional
receipt, a failed background run, uncommitted changes, or a file that changed during the
run ends it with an error and the list of differences. Values that vary (hashes, image
IDs, some counters) are `"*"` there and must exist. Those two files are changed by hand
and reviewed like code; no command writes them from a run. They were made from the
receipts of the run of `6f99af8` below after going through each outcome. Cases 45 and 46 hold
the repeated result, and the changes since are added: among them, a wrongly configured user
switch (36) now ends in the notice at once, without a code page for the other person. The same comparison alone:
`python3 -I qualification/p1/check-receipts.py redesign RESULTS`.

`T4_PREFIX` and `T4_SUBNET` give the containers and the network of each run a name and a
subnet of their own, so both can run side by side.

| File | sha256 |
| --- | --- |
| `blueprints/alkion-lan.yaml` | `2ac32077e70612384932660ad176ec2b40adaaeae906b3ed414428aabf88b1a6` |
| `rollback/alkion-lan-20261223-rollback.yaml` | `216ea47836c138d9e0ef5f5803f7770a51628daa0c55acb271b0871db07b3552` |
| `ops/check-alkion-lan-drift` | `68ea3a53a47671316f7a73b709f56053ac7d4406cd68f6f65dd563e71ccbe426` |
| `qualification/p1/check-receipts.py` | `2950e09d4578b8ad39ad11b5845ce3a4b20647f1705ee9952fbf6f235eba7cc1` |
| `qualification/p1/expected/redesign.json` | `39ca1387f76d2f1c2bea03c82694cdc72f44caba2214d98ae7145f2bbb9cf7c3` |
| `qualification/p1/expected/native.json` | `2468f5f314ac430e6e4b91f42f591bb7526ab0535f8381f946319302545925d4` |
| `qualification/p1/redesign/actor.py` | `3bf4725842f6ceb117acc795eb21e891136a53d057b82e11b195bd2735ceb49b` |
| `qualification/p1/redesign/seed.py` | `eb672d5af2321a51882e060192b47662167199719416691d875a537fb699c756` |
| `qualification/p1/redesign/run.sh` | `0a43725a2cfe91addc69e2d1d917cfb66aad2f67c24242c34c2e10dad6a7d482` |
| `qualification/p1/native/native.py` | `9069165cd74d632dc767511604b782de17002ecf42c5b7be76c9a0c7f8bb36ae` |
| `qualification/p1/native/seed_native.py` | `ca419077c70d0e9fa74c2cf91342b09e29836e02c758f66fd329a460d5f0be7d` |
| `qualification/p1/native/run.sh` | `d5a570508f3cee6222849f50e3626ea703c7364c0086f23aebb77e75c31a1e86` |

**Run of both campaigns** (2026-12-23, infra `7e246b8`, clean tree at start and end, side by
side). Image `sha256:fa5ecf4747129b906c25351f2b4f8ba9877228e59aedf8622b01d1abd3483b35`; the old one, for the first and the last
steps, `sha256:a559a1eac5453110a703158d164a42cb0132a88a6b64bad9bccc5aed9af39b28`. The sha512 of the
blueprint and the rollback file are the [pinned values](#pinned-reviewed-files-and-the-daily-check);
neither they nor the drift check changed since.

- `native/run.sh campaign` → 60 of 60 receipts as expected, `{"campaign": "done"}`, exit 0,
  8 minutes. `SHA256SUMS` over 156 files
  `c07001d63ac409720dc3f8aedb15fb7ca3f65aa20de1ca57562bfc187a48e2fb`.
- `redesign/run.sh campaign` → all 191 receipts there, 3 not as expected, so
  `{"campaign": "failed"}`, exit 1, 82 minutes. All three were errors in what was expected,
  not in the login:
  - 30f-02 and 30f-04 expected 2 return addresses. With the setting applied, 3 is right, as in
    every other forward drift receipt from 19-12 on that passes.
  - 121 expected a list of all live sessions. A session ends after 30 minutes, so the list
    depended on how long the campaign ran; 13 older ones had ended, and none was there that
    should not be.
- Step 121 now names those of 19 accounts nobody may have let in that have a session or a
  login event (which stays), and says whether the owner, signed in just before, has one. Its receipt was
  made again afterwards **on the same instance** with the corrected step, after a fresh sign-in
  equal to receipt 120; the other 190 are those of the run. With it, `check-receipts.py`
  says 191 of 191 as expected, exit 0. `(export LC_ALL=C; sha256sum *.json | sha256sum)` over them:
  `f7a94ff0d7f9f3e712ba8f8dd618ad12327c0a9cbd262256517aa2f7c19f7350`.
- The corrected step fails when it should (tried in transactions that were rolled back, and
  with a copy of the step): a session of an account of the list, a login event alone, no session
  of the owner, a misspelt name.
- The table of checksums above has the corrected `seed.py` and `expected/redesign.json`.
- Native receipts 17 and 27 still count live sessions. They hold while that campaign needs less
  than 30 minutes from its first sign-in; a slower run fails, it does not pass wrongly.

The evidence hash (`qualification_sha256` of the strong policy in the server's private settings)
is the output of this command in this folder, at the commit the server is set up from; the
receipts count through their checksums above:

```sh
LC_ALL=C sha256sum README.md check-receipts.py expected/native.json expected/redesign.json | sha256sum
```

**Checked one by one after a review** (2026-12-23, over HTTP on one isolated instance, each
form the first request of a new session).

| What | Result |
| --- | --- |
| 40 at once from a fresh connection | 10 looked at, 30 refused |
| 40 at once, ten old slots expired but still stored, 7 runs | 10 and 30 each time |
| 40 at once, five slots valid and five expired, 5 runs | 5 and 35 each time |
| 12 forms, a real wait of 15 minutes, then 40 at once; ten expired rows still stored | 10 and 2; then 10 and 30 |
| 100 at once, 3 runs | 10 looked at; 77 or 78 refused; 12 or 13 answers with status 500; a second later the login works. The old setup gives as many 500s and looks at 86 to 88 |
| All failed-login events of these runs | as many as forms looked at (160) |
| The lock of one connection held from outside for 12 s | its forms are refused after 3.3 s and take no slot; another connection is answered in 0.5 s |
| A form with `Sec-Fetch-Site: cross-site`, 12 times; then 11 of the own page | all refused, no slot taken; 10 looked at, 1 refused |
| Existing, unknown, differently spelled and inactive name, no code app: the page, first and later try, refused in the same and in a new session | same status, headers and body |
| The time of these answers (medians, two samples of 24 and 60 per name) | **not equal**: the first try with an unknown name is 9 to 17 ms faster than with an existing one (211 and 220 ms, 242 and 259 ms), and a refusal in the same session about 10 ms slower; a refusal in a new session is alike. This comes from Authentik's own work, not from the rule; the ten tries limit how often it can be measured |
| An application, an OAuth and a proxy provider and a source added by hand | each reported by name; PASS after their removal |
| Way back: rollback file on the new image, setting removed, old image, then the old file itself | sign-in works after each file and image; the new check passes, and so does the check of before with its old pin; `show_matched_user` and the old text are back |
| The name case above on the old setup | reports the unknown name in every step, so it sees the difference |

**Run of the file before that review** (infra `6f99af8`, clean tree, 2026-12-23, both
campaigns side by side; the checksums above are newer):

- `redesign/run.sh campaign` → `{"campaign": "done"}`, exit 0, 10:43–11:58 UTC, 179
  receipts, `SHA256SUMS` `9fa4e9d3928c8c5fca389cf6d22c5e1c395ed6b1673adab5e078ab915e17cde0`.
  112 of the receipts it shares with the campaign of 2026-11-24 have the same outcome.
  The intended difference: with the brand misconfigured to the Alkion flow, "add user" now
  ends in the notice instead of an empty code page (33).
- One case had to be repeated: an apply that was still running undid the injected login-gate
  fault of case 44 before the sign-in. `seed.py` now waits for running applies. Repeated on
  the same instance: refused, and the drift check reports it, as in November.
- `native/run.sh campaign` → `{"campaign": "done"}`, exit 0, 10:43–10:55 UTC,
  `SHA256SUMS` over 155 files `a3ab633649881c437f6f4caab1d108322ffb4babf613c9bfd66342f314593492`.
  Every case it shares with the campaign of 2026-11-30 has the same outcome.

| What | Result |
| --- | --- |
| 30 wrong passwords at once, one session; the same, each the first request of a new session | 10 looked at (10 failed-login events), 20 refused; both |
| 30 right passwords at once, each a new session | 10 reach the code page, 20 refused |
| Ten wrong ones, then the right one; the same after ten unknown names | refused with the notice in the same answer, no session |
| The same account from another connection meanwhile | signs in |
| Another address of the same /64; the next /64; the same IPv4 address in mapped form; the next IPv4 address | refused; code page; refused; code page |
| Address `255.255.255.255`, also mapped, wrong and right password | refused, 0 events |
| No, an empty and a broken header, 15 tries | 10 looked at, 5 refused: one shared bucket |
| Page opened 30 times, then a sign-in | works |
| Slots aged by 600 s; three of them by 901 s more; all | refused; exactly 3 more tries; sign-in works |
| Return address: not set; in the list alone; set but not applied; applied | refused; refused and reported; refused and reported; works, drift PASS with 3 |
| `ak apply_blueprint` | nobody gets a code, reported; the task restores it |
| Setting with `http://`, applied | opens nothing, reported |
| Code-page rule broken; inverted | eligible sign in; nobody does. A refused form gets no session in either |
| Old setup on the new image; way back on the new image; way back on the old image without the setting | sign-in works and drift PASS in each |
| Alkion's client: ten wrong passwords, then the right one | `refused`, 0 sessions |

Not covered here: HTTPS and the ingress in front of the login.
