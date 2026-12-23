"""Synthetic accounts for the native sign-in spike, run only inside the isolated worker.

run.sh passes this file's text to `ak shell -c` with T4_PHASE set: the same `ak shell`
path as ../redesign/seed.py, which is not touched or mounted differently. Every phase
prints one JSON line prefixed `T4RESULT ` with structural facts only. Passwords and TOTP
keys are generated here and written only to /state/native-users.json (mode 0600,
created exclusively); `run.sh down` deletes that file.
"""
import json
import os
import secrets
from pathlib import Path

from authentik.core.models import AuthenticatedSession, Group, User
from authentik.events.models import Event, EventAction
from authentik.stages.authenticator_totp.models import TOTPDevice

PHASE = os.environ["T4_PHASE"]
NATIVE_USERS = Path("/state/native-users.json")
# name: (normal group member, active, has TOTP, superuser)
ELIGIBLE = (True, True, True, False)
ACCOUNTS = {
    # T1
    "nat-happy": ELIGIBLE, "nat-retry-pw": ELIGIBLE, "nat-retry-code": ELIGIBLE,
    "nat-nogroup": (False, True, True, False), "nat-slow": ELIGIBLE, "nat-nodevice": (True, True, False, False),
    "nat-inactive": (True, False, True, False), "nat-rollback": ELIGIBLE, "nat-reforward": ELIGIBLE, "nat-limit": ELIGIBLE,
    # T4: the rest of N4, the replays and the Dart probe (one account per ceremony: a TOTP
    # step is single-use)
    "nat-admin": (True, True, True, True), "nat-deact-pw": ELIGIBLE, "nat-deact-code": ELIGIBLE,
    "nat-slow-code": ELIGIBLE, "nat-slow-page": ELIGIBLE, "nat-query-a": ELIGIBLE, "nat-query-b": ELIGIBLE, "nat-query-c": ELIGIBLE, "nat-mutated": ELIGIBLE, "nat-mutated-b": ELIGIBLE,
    "nat-replay": ELIGIBLE, "nat-probe-happy": ELIGIBLE, "nat-probe-retry": ELIGIBLE, "nat-probe-rollback": ELIGIBLE,
}


def seed_native_users():
    normal = Group.objects.get(name="animus-lan-normal")
    users = {}
    for name, (member, active, totp, superuser) in ACCOUNTS.items():
        user = User.objects.create(username=name, name=name, is_active=active)
        password = secrets.token_urlsafe(24)
        user.set_password(password)
        user.save()
        if member:
            normal.users.add(user)
        if superuser:
            # 2026.8 exposes superuser through group membership (as ../redesign/seed.py does).
            admins, _ = Group.objects.get_or_create(name="nat-superusers", defaults={"is_superuser": True})
            admins.users.add(user)
        entry = {"password": password, "totp_key": None}
        if totp:
            entry["totp_key"] = TOTPDevice.objects.create(user=user, name="synthetic", confirmed=True).key
        users[name] = entry
    fd = os.open(NATIVE_USERS, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(users, stream)
    return {"native_users": sorted(users),
            "members": sorted(u.username for u in normal.users.filter(username__startswith="nat-")),
            "inactive": sorted(u.username for u in User.objects.filter(username__startswith="nat-", is_active=False)),
            "with_totp": sorted(d.user.username for d in TOTPDevice.objects.filter(user__username__startswith="nat-")),
            "superusers": sorted(u.username for u in User.objects.filter(username__startswith="nat-") if u.is_superuser)}


def native_sessions():
    """Per native account: login events and Authentik sessions, counts only."""
    out = {}
    for user in User.objects.filter(username__startswith="nat-").order_by("username"):
        out[user.username] = {"login_events": Event.objects.filter(action=EventAction.LOGIN, user__pk=user.pk).count(),
                              "sessions": AuthenticatedSession.objects.filter(user=user).count()}
    return {"native_sessions": out}


if PHASE == "users":
    result = seed_native_users()
elif PHASE == "sessions":
    result = native_sessions()
else:
    raise SystemExit("unknown phase")
print("T4RESULT " + json.dumps(result, sort_keys=True))
