#!/usr/bin/env python3
"""Host-side helper for the compiled Dart probe (Alkion `app/tool/animus_native_signin_probe.dart`).

  probe.py input CASE USERS_JSON
      One JSON object on stdout, for the probe's stdin only (run.sh pipes it straight
      into `docker run -i`): issuer, client, redirect, the connect target (the wire relay)
      and the scripted answers with the synthetic credentials of CASE. Never written to
      a file or a terminal by run.sh.
  probe.py summary CASE DIR PROBE_SHA256 TRACE_JSON
      Reads DIR/CASE.probe.json (the probe's ALKIONPROBE line) and DIR/CASE.wire.raw (the
      relay's T4WIRE lines), writes DIR/CASE.summary.json and prints it: the outcome,
      screens, POST count, the token report, the client trace slice against the T2 trace
      file, and the server-side (wire) evidence for the token POST of the probe's own
      exchange (not the app's SDK exchange). Exits 1 when an invariant in `checks` fails:
      exactly one token POST for a code (none otherwise), no Cookie on it on the wire,
      wire and trace agree by kind, the happy trace equals the T2 file.
"""
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

ISSUER = "http://auth.lan/application/o/alkion-lan/"
CLIENT_ID = "alkion-lan"
REDIRECT = "dev.animusstudio.alkion.dev:/oauth2redirect"
CONNECT = "wire-relay:9100"
POLICY = "animus-password-totp-mechanism-v2"
CASES = {
    # case: (account, answers); "wrong" is a fresh random password, never a real one
    "happy": ("nat-probe-happy", ["credentials", "code"]),
    "wrong-password": ("nat-probe-retry", ["credentials:wrong", "credentials", "code"]),
    "rollback": ("nat-probe-rollback", ["credentials", "code"]),
}


def probe_input(case, users_path):
    account, script = CASES[case]
    user = json.loads(Path(users_path).read_text())[account]
    answers = []
    for step in script:
        if step == "credentials":
            answers.append({"screen": "credentials", "username": account, "password": user["password"]})
        elif step == "credentials:wrong":
            answers.append({"screen": "credentials", "username": account, "password": "wrong-" + secrets.token_urlsafe(12)})
        else:
            answers.append({"screen": "code", "totp_key_hex": user["totp_key"], "wrong": False, "pause_seconds": 0})
    sys.stdout.write(json.dumps({"issuer": ISSUER, "client_id": CLIENT_ID, "redirect_uri": REDIRECT,
                                 "connect": CONNECT, "expect_policy": POLICY, "answers": answers}))
    sys.stdout.flush()


def client_slice(trace):
    return [entry for entry in trace if entry.get("kind") in ("authorize", "executor")]


def summary(case, directory, probe_sha, trace_path):
    directory = Path(directory)
    probe_text = (directory / f"{case}.probe.json").read_text().strip() if (directory / f"{case}.probe.json").exists() else ""
    probe = json.loads(probe_text or "{}")
    wire = []
    wire_path = directory / f"{case}.wire.raw"
    if wire_path.exists():
        for line in wire_path.read_text().splitlines():
            if line.startswith("T4WIRE "):
                record = json.loads(line[len("T4WIRE "):])
                if "ready" not in record:
                    wire.append(record)
    expected = json.loads(Path(trace_path).read_text())
    trace = probe.get("trace", [])
    token_wire = [w for w in wire if w["kind"] == "token"]
    by_kind = lambda items, key: {k: sum(1 for i in items if i[key] == k) for k in sorted({i[key] for i in items})}
    result = {
        "case": case, "probe_sha256": probe_sha, "probe_error": probe.get("probe_error"),
        "outcome": probe.get("outcome"), "screens": probe.get("screens"), "ends": probe.get("ends"),
        "posts": probe.get("posts"), "callback": probe.get("callback"), "token": probe.get("token"),
        "discovery": probe.get("discovery"),
        "trace_requests_by_kind": by_kind(trace, "kind"),
        # The T2 trace file is the happy run's; other cases legitimately differ.
        "client_trace_equals_t2_happy_file": client_slice(trace) == expected if case == "happy" else None,
        "wire": {
            "requests": len(wire), "requests_by_kind": by_kind(wire, "kind"),
            "matches_trace_by_kind": by_kind(wire, "kind") == by_kind(trace, "kind"),
            "cookie_by_kind": {k: sum(1 for w in wire if w["kind"] == k and w["cookie"]) for k in sorted({w["kind"] for w in wire})},
            "token_posts": len(token_wire),
            "token_post_cookie_on_wire": any(w["cookie"] for w in token_wire),
            "token_post_header_names_on_wire": [w["header_names"] for w in token_wire],
            "executor_posts": sum(1 for w in wire if w["kind"] == "executor" and w["method"] == "POST"),
            "chunked": sum(1 for w in wire if w["chunked"]),
        },
    }
    # Invariants; any false one makes this command (and the campaign) fail.
    code = result["outcome"] == "code"
    token_trace = result["trace_requests_by_kind"].get("token", 0)
    result["checks"] = {
        "no_probe_error": result["probe_error"] is None,
        "token_posts_match_outcome": (len(token_wire) == 1 and token_trace == 1) if code
        else (len(token_wire) == 0 and token_trace == 0),
        "redeemed_when_code": (result["token"] or {}).get("redeemed") is True if code else True,
        "no_cookie_on_token_post": not result["wire"]["token_post_cookie_on_wire"],
        "wire_matches_trace": result["wire"]["matches_trace_by_kind"],
        "happy_trace_equals_t2_file": result["client_trace_equals_t2_happy_file"] is not False,
    }
    text = json.dumps(result, sort_keys=True)
    path = directory / f"{case}.summary.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(text + "\n")
    result_line = dict(result, summary_sha256=hashlib.sha256((text + "\n").encode()).hexdigest())
    print(json.dumps(result_line, sort_keys=True))
    if not all(result["checks"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "input":
        probe_input(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 6 and sys.argv[1] == "summary":
        summary(*sys.argv[2:6])
    else:
        raise SystemExit(__doc__)
