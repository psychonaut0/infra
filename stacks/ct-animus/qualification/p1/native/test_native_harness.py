#!/usr/bin/env python3
"""Offline checks of the native sign-in spike harness (isolation, the mimic's pure parts,
redaction and the gate); starts nothing and contacts nothing."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import unittest
from urllib.parse import quote_plus, urlencode

ROOT = Path(__file__).resolve().parent
P1 = ROOT.parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = load("t1_native", "native.py")
redact = load("t1_redact", "redact.py")
probe_helper = load("t4_probe", "probe.py")
wire = load("t4_wire", "wire.py")

AUTHORIZE_PQ = "/application/o/authorize/?" + urlencode([
    ("client_id", "alkion-lan"), ("redirect_uri", native.REDIRECT), ("response_type", "code"),
    ("scope", "openid profile offline_access"), ("state", "st4te"), ("nonce", "n0nce"),
    ("code_challenge", "ch4llenge"), ("code_challenge_method", "S256"), ("prompt", "login")])
AUTHORIZE_URL = native.ISSUER_ORIGIN + AUTHORIZE_PQ


def first_location(path="/if/flow/animus-lan-normal/", nexts=(AUTHORIZE_PQ,), extra=()):
    pairs = [("client_id", "alkion-lan"), ("redirect_uri", native.REDIRECT), ("state", "st4te"),
             *extra, *[("next", n) for n in nexts]]
    return path + "?" + urlencode(pairs)


def response(status=302, location=None, ctype="text/html", data=None):
    headers = [("Location", location)] if location is not None else []
    return native.Response(status, headers, ctype, data, 0)


def derive(first):
    ceremony = native.Ceremony("test", [])
    ceremony.client.trace.append({"kind": "authorize", "method": "GET"})
    native.SLUG_HOLDER.clear()
    try:
        return ceremony.derive(first, AUTHORIZE_URL, AUTHORIZE_PQ), None
    except native.Ending as ending:
        return None, (ending.kind, ending.reason)


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.script = (ROOT / "run.sh").read_text()

    def test_run_script_stays_isolated(self):
        for forbidden in (" -p ", "--publish", "docker.sock", "--network host", "--privileged", "docker pull",
                          "docker network create", "--cap-add"):
            self.assertNotIn(forbidden, self.script)
        runs = re.findall(r"docker run [^\n]*", self.script)
        self.assertEqual(len(runs), 3)  # the mimic, the wire relay, the probe
        self.assertIn('docker run --rm --network "$(name)" --user 1000:1000 --log-driver none --cap-drop ALL', runs[0])
        self.assertIn('docker run --rm --name "$n-relay" --network "$n" --network-alias wire-relay --user 1000:1000 '
                      '--log-driver none', runs[1])
        self.assertIn('docker run --rm -i --network "$n" --user 1000:1000 --log-driver none --cap-drop ALL', runs[2])
        self.assertEqual(self.script.count("--cap-drop ALL"), 3)  # the mimic, the relay and the probe
        self.assertEqual(self.script.count("--security-opt no-new-privileges"), 3)
        mounts = re.findall(r'-v "([^"]+:[^"]+)"', self.script)  # a mount has source:target
        self.assertEqual(mounts, ["$HERE:/t4n:ro", "$STATE/native-users.json:/state/native-users.json:ro",
                                  "$STATE/signal:/signal:ro", "$HERE:/t4n:ro", "$probe_bin:/probe:ro"])
        self.assertTrue(all(m.endswith(":ro") for m in mounts))
        self.assertIn('stat -c %a "$STATE")" == 700', self.script)
        self.assertIn("umask 077", self.script)
        self.assertIn("""== "$(docker inspect --format '{{.Image}}' "$(name)-server")" ]]""", self.script)

    def test_instance_lifecycle_is_the_redesign_harness(self):
        self.assertIn('REDESIGN=$(cd "$HERE/../redesign" && pwd)/run.sh', self.script)
        self.assertIn('install|apply|seed|drift) "$REDESIGN" "$@" ;;', self.script)
        self.assertIn('"$REDESIGN" up >', self.script)
        self.assertIn('"$REDESIGN" down', self.script)
        self.assertIn('rm -f "$STATE/native-users.json"', self.script)
        # The native seed goes through the same `ak shell` path, as code, not a new mount.
        self.assertIn('ak shell -c "$(cat "$HERE/seed_native.py")"', self.script)

    def test_probe_gets_credentials_only_on_stdin(self):
        probe = re.search(r"\nprobe\(\) \{\n(.*?)\n\}\n", self.script, re.S).group(1)
        self.assertIn('python3 -I "$HERE/probe.py" input "$pcase" "$STATE/native-users.json" \\\n    | docker run --rm -i',
                      probe)
        self.assertIn("check_image", probe)
        self.assertIn('[[ "$digest" == "$PROBE_SHA256" ]] || { echo "probe binary sha256 mismatch"', probe)
        self.assertIn("PROBE_SHA256=${NATIVE_PROBE_SHA256:-f96e008681d6e3fd5b30874bb9145ea806a57458eea49a089df819466fe857ed}",
                      self.script)
        self.assertIn('docker rm -f "$n-relay"', probe)
        self.assertIn('docker rm -f -v "${ids[@]}"', self.script.split("  down)")[1])
        source = (ROOT / "probe.py").read_text()
        self.assertEqual(source.count("sys.stdout.write("), 1)  # the probe's stdin, piped by run.sh
        self.assertEqual(re.findall(r"print\((.*)\)", source), ["json.dumps(result_line, sort_keys=True)"])
        self.assertEqual(native.ISSUER, probe_helper.ISSUER)
        self.assertEqual(native.REDIRECT, probe_helper.REDIRECT)

    def test_probe_summary_enforces_its_invariants(self):
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "happy.probe.json").write_text(json.dumps({"outcome": "code", "token": {"redeemed": True},
                                                             "trace": json.loads((ROOT / "happy.trace.json").read_text())}))
            (d / "happy.wire.raw").write_text("")  # no token POST seen on the wire
            run = subprocess.run([sys.executable, "-I", str(ROOT / "probe.py"), "summary", "happy", str(d), "x",
                                  str(ROOT / "happy.trace.json")], capture_output=True, text=True)
            self.assertEqual(run.returncode, 1)
            self.assertFalse(json.loads(run.stdout)["checks"]["token_posts_match_outcome"])

    def test_wire_relay_logs_names_only(self):
        source = (ROOT / "wire.py").read_text()
        self.assertIn('UPSTREAM = ("auth-server", 9000)', source)
        self.assertEqual(source.count("create_connection("), 1)
        emitted = re.search(r'emit\(\{"conn": number, (.*?)\}\)', source, re.S).group(1)
        for field in ('"kind": kind_of(target)', '"method": method', '"header_names": names', '"cookie": "cookie" in values'):
            self.assertIn(field, emitted)
        self.assertNotIn("target}", emitted)
        self.assertNotIn("values[", emitted)
        self.assertEqual(wire.kind_of("/application/o/token/"), "token")
        self.assertEqual(wire.kind_of("/api/v3/flows/executor/x/?query=a"), "executor")
        self.assertEqual(wire.kind_of("/application/o/c/.well-known/openid-configuration"), "discovery")

    def test_trace_file_is_the_t2_happy_trace(self):
        trace = json.loads((ROOT / "happy.trace.json").read_text())
        self.assertEqual([t["kind"] for t in trace], ["authorize"] + ["executor"] * 6 + ["authorize"])
        self.assertEqual(hashlib.sha256((ROOT / "happy.trace.json").read_bytes()).hexdigest(),
                         "9d4a6ffc4d8b9d2eb7f2803a9cf251e58435be31dd16905d598ac32e0595cd1f")

    def test_campaign_stops_on_any_failure(self):
        campaign = self.script.split("  campaign)")[1].split("  down)")[0]
        self.assertIn("set -euo pipefail", self.script)
        for step in ("04-drift-forward", "19-drift-forward", "21-drift-rollback", "25-drift-reforward"):
            self.assertIn(f'must "$steps/{step}.json" \'"pass": true\'', campaign)
        self.assertIn('wait "$pid" || {', campaign)
        self.assertNotIn("\n    wait\n", campaign)
        for compared in ("18a-trace-mimic-happy", "18b-trace-probe-happy", "18c-trace-wrong-password-mimic-probe",
                         "23b-trace-rollback-mimic-probe", "26b-trace-mimic-reforward"):
            self.assertIn(compared, campaign)
        self.assertIn('python3 -I "$HERE/redact.py" summary "$OUT"\n', campaign)
        self.assertNotIn('summary.json"', campaign)
        self.assertIn('> "$OUT/down.json"', self.script)
        down = self.script.split("  down)")[1]
        # Every container on the network goes with its anonymous volumes (the Postgres data
        # directory), and the named volumes they mounted are counted if any is left.
        self.assertIn('mapfile -t ids < <(docker ps -aq --filter "network=$n")', down)
        self.assertIn('docker rm -f -v "${ids[@]}"', down)
        self.assertNotIn("xargs -r docker rm -f ", down)
        self.assertIn('{{range .Mounts}}{{if eq .Type "volume"}}{{println .Name}}{{end}}{{end}}', down)
        self.assertIn('if docker volume inspect "$volume" >/dev/null 2>&1; then left=$((left + 1)); fi', down)
        self.assertLess(down.index('docker rm -f -v "${ids[@]}"'), down.index('"$REDESIGN" down'))
        native_fn = re.search(r"\nnative\(\) \{\n(.*?)\n\}\n", self.script, re.S).group(1)
        self.assertIn("""trap 'rm -f "${native_tmp:-}"' EXIT""", native_fn)
        self.assertNotIn("local tmp", native_fn)  # the trap runs after the function returned
        self.assertLess(native_fn.index("trap"), native_fn.index("docker run"))
        self.assertIn("trap 'for pid in", campaign)

    def test_redesign_files_are_those_of_the_newest_campaign_in_the_readme(self):
        readme = (P1 / "README.md").read_text()
        for name in ("actor.py", "seed.py", "run.sh"):
            pinned = re.findall(r"`qualification/p1/redesign/" + re.escape(name) + r"` \| `([0-9a-f]{64})`", readme)[-1]
            self.assertEqual(hashlib.sha256((P1 / "redesign" / name).read_bytes()).hexdigest(), pinned, name)

    def test_mimic_talks_only_to_the_fixture_and_prints_one_line(self):
        source = (ROOT / "native.py").read_text()
        self.assertIn('http.client.HTTPConnection("auth-server", 9000', source)
        self.assertEqual(source.count("HTTPConnection("), 1)
        self.assertEqual(re.findall(r"print\((.*)\)", source), ['"T4NATIVE " + json.dumps(results, sort_keys=True)'])
        self.assertNotIn("urlopen", source)

    def test_seed_writes_secrets_only_to_the_private_file(self):
        source = (ROOT / "seed_native.py").read_text()
        self.assertIn("os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600", source)
        self.assertEqual(re.findall(r"print\((.*)\)", source), ['"T4RESULT " + json.dumps(result, sort_keys=True)'])


class MimicTests(unittest.TestCase):
    def test_encoder_is_quote_plus(self):
        samples = ["", " ", "a b+c", "%2F", "~-._", "/?&=#", "é☃", "".join(chr(i) for i in range(1, 256)),
                   first_location().split("?", 1)[1]]
        for sample in samples:
            self.assertEqual(native.encode_query_value(sample), quote_plus(sample))
        self.assertEqual(native.encode_query_value("a b/~"), "a+b%2F~")
        self.assertEqual(native.encode_query_value("\x0f"), "%0F")  # upper-case hex

    def test_slug_derivation_accepts_the_checked_location(self):
        url, ending = derive(response(location=first_location()))
        self.assertIsNone(ending)
        q = first_location().split("?", 1)[1]
        self.assertEqual(url, native.ISSUER_ORIGIN + "/api/v3/flows/executor/animus-lan-normal/?query=" + quote_plus(q))

    def test_slug_checks_run_in_the_spec_order(self):
        cases = {
            "other origin": (response(location="http://elsewhere.test" + first_location()), "location_check:origin"),
            "other origin and bad path": (response(location="http://elsewhere.test/if/flow/a%2Fb/?next=x"),
                                          "location_check:origin"),
            "encoded slash": (response(location=first_location("/if/flow/a%2Fb/")), "location_check:path"),
            "backslash": (response(location=first_location("/if/flow/a\\b/")), "location_check:path"),
            "fragment": (response(location=first_location() + "#x"), "location_check:path"),
            "tab in path": (response(location=first_location("/if/flow/ani\tmus/")), "location_check:path"),
            "nested": (response(location=first_location("/if/flow/a/b/")), "location_check:path"),
            "too long": (response(location=first_location("/if/flow/" + "a" * 65 + "/")), "location_check:path"),
            "no next": (response(location=first_location(nexts=())), "location_check:exactly_one_next"),
            "two next": (response(location=first_location(nexts=(AUTHORIZE_PQ, AUTHORIZE_PQ))),
                         "location_check:exactly_one_next"),
            "other next": (response(location=first_location(nexts=("/application/o/authorize/?x=1",))),
                           "location_check:next_equals_authorize"),
            "flow token": (response(location=first_location(extra=(("flow_token", "t"),))),
                           "location_check:no_flow_token_or_inspector"),
            "inspector": (response(location=first_location(extra=(("inspector", "available"),))),
                          "location_check:no_flow_token_or_inspector"),
        }
        for label, (first, reason) in cases.items():
            with self.subTest(label):
                self.assertEqual(derive(first)[1], ("unsupported", reason))

    def test_only_302_is_followed_and_a_callback_redirect_is_refused(self):
        for status in (301, 303, 307, 308):
            with self.subTest(status=status):
                self.assertEqual(derive(response(status, location=first_location()))[1],
                                 ("unsupported", f"first_authorize_{status}"))
        self.assertEqual(derive(response(303, location=native.REDIRECT + "?code=x"))[1],
                         ("refused", "callback_on_first_authorize"))
        self.assertEqual(derive(response(location=first_location("/if/flow/animus-lan-normal/\n")))[1],
                         ("unsupported", "location_check:path"))
        source = (ROOT / "native.py").read_text()
        self.assertIn('same = response.status == 302 and response.location in (executor_pq, executor_url)', source)
        self.assertIn('raise Refused("callback_from_executor")', source)

    def test_a_callback_in_a_flow_redirect_is_refused(self):
        """Offline drive against a scripted server: discovery, the checked 302, then an
        executor reply that is a flow redirect to the callback (n5)."""
        ceremony = native.Ceremony("test", [])
        native.SLUG_HOLDER.clear()

        def fake_send(kind, method, url, **_):
            ceremony.client.trace.append({"kind": kind, "method": method})
            if kind == "discovery":
                return native.Response(200, [], "application/json", {
                    "issuer": native.ISSUER, "authorization_endpoint": native.ISSUER_ORIGIN + "/application/o/authorize/",
                    "token_endpoint": native.ISSUER_ORIGIN + "/application/o/token/"}, 0)
            if kind == "authorize":
                pq = native.path_query(url)
                return response(location="/if/flow/animus-lan-normal/?" + urlencode([("client_id", "alkion-lan"), ("next", pq)]))
            return native.Response(200, [], "application/json", {
                "component": "xak-flow-redirect", "final_redirect": True, "to": native.REDIRECT + "?code=x&state=y"}, 0)

        ceremony.client.send = fake_send
        with self.assertRaises(native.Refused) as raised:
            ceremony.drive()
        self.assertEqual(raised.exception.reason, "callback_in_flow_redirect")

    def test_first_authorize_other_replies(self):
        self.assertEqual(derive(response(200, ctype="text/html"))[1], ("unsupported", "first_authorize_html"))
        self.assertEqual(derive(response(400, ctype="application/json"))[1], ("unsupported", "first_authorize_400"))
        self.assertEqual(derive(response(500, ctype=""))[1], ("unsupported", "first_authorize_500"))
        self.assertEqual(derive(response(location=native.REDIRECT + "?code=x&state=st4te"))[1],
                         ("refused", "callback_on_first_authorize"))
        self.assertEqual(derive(response(location=native.REDIRECT + "?error=access_denied&state=st4te"))[1],
                         ("refused", "error_callback_on_first_authorize"))

    def test_request_bound_is_the_revised_one(self):
        self.assertEqual(native.MAX_REQUESTS_PER_ACTION, 12)
        client = native.Client()
        client.since_action = 12
        with self.assertRaises(native.Unsupported):
            client.send("executor", "GET", native.ISSUER_ORIGIN + "/x")
        with self.assertRaises(native.Unsupported):
            native.Client().send("executor", "GET", "http://elsewhere.test/x")

    def test_harness_variants_are_marked(self):
        for name in ("query-dropped-code-post", "query-dropped-code-post-restored", "query-dropped-from-code-post",
                     "replays", "deactivated-after-password", "deactivated-after-code", "over-300s-after-code",
                     "over-300s-on-screen-1", "unknown-user", "superuser"):
            self.assertIn(name, native.SETS)
        source = (ROOT / "native.py").read_text()
        self.assertIn('self.send("harness-authorize", "GET", url, jar=jar)', source)
        self.assertIn('self.client.send("token-replay", "POST"', source)

    def test_callback_matching(self):
        self.assertTrue(native.is_callback(native.REDIRECT + "?code=x"))
        self.assertFalse(native.is_callback(native.REDIRECT + "/?code=x"))
        self.assertFalse(native.is_callback("http://127.0.0.1:43819/callback?code=x"))

    def test_jar(self):
        jar = native.Jar(https=False)
        jar.receive(["a=1; expires=Wed, 30 Nov 2099 12:00:00 GMT; HttpOnly; Max-Age=1800; Path=/; SameSite=Lax",
                     "b=2; Path=/", "s=3; Secure; Path=/", "d=4; Domain=elsewhere.test"],
                    "Mon, 30 Nov 2026 12:00:00 GMT")
        self.assertEqual(jar.cookies, {"a": "1", "b": "2"})
        self.assertEqual(jar.rejected["secure_over_http"], 1)
        self.assertEqual(jar.rejected["foreign_domain"], 1)
        self.assertTrue(jar.shapes[0]["expires_has_comma"])
        self.assertEqual(jar.header(), "a=1; b=2")
        jar.receive(["a=; Max-Age=0; Path=/", "b=x; expires=Thu, 01 Jan 1970 00:00:00 GMT"], "Mon, 30 Nov 2026 12:00:00 GMT")
        self.assertEqual(jar.cookies, {})
        self.assertTrue(all(s["deletion"] for s in jar.shapes[-2:]))
        jar.receive([f"c{i}=v" for i in range(20)] + ["big=" + "x" * 5000])
        self.assertEqual(len(jar.cookies), native.MAX_COOKIES)
        self.assertEqual(jar.rejected["too_many"], 4)
        self.assertEqual(jar.rejected["too_large"], 1)
        self.assertTrue(native.Jar(https=True).https)
        secure = native.Jar(https=True)
        secure.receive(["s=1; Secure"])
        self.assertEqual(secure.cookies, {"s": "1"})
        jar.clear()
        self.assertIsNone(jar.header())

    def test_masking_before_capture(self):
        location = native.REDIRECT + "?code=s3cr3t-code&state=a%2Fb"
        self.assertEqual(native.mask_location(location), native.REDIRECT + "?code=masked-code&state=a%2Fb")
        self.assertEqual(native.mask_set_cookie("authentik_session=abc; HttpOnly; Path=/"),
                         "authentik_session=masked-cookie-value; HttpOnly; Path=/")
        self.assertEqual(native.mask_set_cookie("x=; Max-Age=0"), "x=; Max-Age=0")

    def test_record_shapes_hold_no_values(self):
        native.SLUG_HOLDER.update(slug="animus-lan-normal")
        shape = native.location_shape(first_location(), None)
        self.assertEqual(shape["path"], "/if/flow/{slug}/")
        self.assertNotIn("animus-lan", json.dumps(shape))
        self.assertEqual(native.path_template("/application/o/alkion-lan/jwks/"), "/application/o/{client}/jwks/")


def synthetic_raw():
    """A raw capture shaped like the harness's, with every kind of private value."""
    q = first_location().split("?", 1)[1]
    executor = native.ISSUER_ORIGIN + "/api/v3/flows/executor/animus-lan-normal/?query=" + quote_plus(q)
    date = ["Date", "Mon, 30 Nov 2026 12:00:00 GMT"]
    rid = ["X-authentik-id", "0123456789abcdef0123456789abcdef"]
    return {"records": {"outcome": {"kind": "code"}}, "capture": [
        {"kind": "authorize", "request": {"method": "GET", "url": AUTHORIZE_URL, "header_names": ["Accept"], "body_keys": []},
         "response": {"status": 302, "headers": [date, rid, ["Location", first_location()],
                                                  ["Set-Cookie", "authentik_session=masked-cookie-value; HttpOnly; Path=/; SameSite=Lax"]],
                      "body": {"non_json": "text/html", "length": 0, "over_limit": False}}},
        {"kind": "executor", "request": {"method": "GET", "url": executor, "header_names": ["Accept", "Cookie"], "body_keys": []},
         "response": {"status": 200, "headers": [date, ["Content-Type", "application/json"], rid],
                      "body": {"component": "ak-stage-identification", "password_fields": True, "user_fields": ["username"],
                               "flow_designation": "authentication", "application_pre": "Alkion (animus-lan) commissioning",
                               "captcha_stage": None, "sources": [], "order": 7,
                               "flow_info": {"title": "CT117 192.168.3.2", "cancel_url": "http://auth.lan/flows/-/cancel/"},
                               "response_errors": {"non_field_errors": [{"string": "Failed", "code": "invalid"}]}}}},
        {"kind": "executor", "request": {"method": "POST", "url": executor, "header_names": ["Accept", "Content-Type"],
                                         "body_keys": ["component", "password", "uid_field"]},
         "response": {"status": 302, "headers": [date, ["Location", executor[len(native.ISSUER_ORIGIN):]],
                                                  ["Set-Cookie", "authentik_csrf=masked-cookie-value; expires=Tue, 29 Nov 2027 12:00:00 GMT; Max-Age=31449600; Path=/; SameSite=Lax"],
                                                  ["Set-Cookie", "gone=; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/"]],
                      "body": {"non_json": "text/html", "length": 0, "over_limit": False}}},
        {"kind": "executor", "request": {"method": "GET", "url": executor, "header_names": ["Accept"], "body_keys": []},
         "response": {"status": 200, "headers": [date],
                      "body": {"component": "ak-stage-authenticator-validate", "configuration_stages": [],
                               "pending_user": "nat-happy", "pending_user_avatar": "https://gravatar.example/d41d8cd98f00b204e9800998ecf8427e",
                               "device_challenges": [{"device_class": "totp", "device_uid": "12345678-1234-1234-1234-123456789abc",
                                                      "challenge": {}, "last_used": None}]}}},
        {"kind": "executor", "request": {"method": "GET", "url": executor, "header_names": ["Accept"], "body_keys": []},
         "response": {"status": 200, "headers": [date],
                      "body": {"component": "xak-flow-redirect", "final_redirect": True, "to": AUTHORIZE_PQ}}},
        {"kind": "authorize", "request": {"method": "GET", "url": AUTHORIZE_URL, "header_names": ["Accept"], "body_keys": []},
         "response": {"status": 302, "headers": [date, ["Location", native.REDIRECT + "?code=masked-code&state=st4te"]],
                      "body": {"non_json": "text/html", "length": 0, "over_limit": False}}},
    ]}


class RedactionTests(unittest.TestCase):
    def setUp(self):
        self.raw = synthetic_raw()
        self.redacted, self.redactor = redact.redact_set("happy", self.raw)
        self.text = json.dumps(self.redacted, indent=1, sort_keys=True)

    def test_gate_strings_are_the_spec_list(self):
        self.assertEqual(redact.FIXED, ("alkion-lan", "animus-lan", ".lan", "commissioning", "192.168.", "CT117"))
        self.assertEqual(redact.KEYED, ("device_uid", "application_pre"))
        self.assertEqual(redact.KEYED_HEADERS, ("x-authentik-id",))

    def test_raw_capture_fails_the_gate_on_every_rule(self):
        result = redact.gate(json.dumps(self.raw), self.raw, redact.raw_values(self.raw))
        for rule in ("fixed:alkion-lan", "fixed:animus-lan", "fixed:.lan", "fixed:commissioning", "fixed:192.168.",
                     "fixed:CT117", "uuid:dashed", "uuid:32hex", "raw-value", "keyed-not-placeholder:device_uid",
                     "keyed-not-placeholder:application_pre", "keyed-not-placeholder:x-authentik-id"):
            self.assertIn(rule, result["by_rule"])

    def test_redacted_capture_passes_the_gate(self):
        result = redact.gate(self.text, self.redacted, redact.raw_values(self.raw))
        self.assertEqual(result["findings"], 0, result)
        self.assertGreaterEqual(result["keyed_values_checked"], 4)
        self.assertEqual(self.redactor.noncanonical, 0)

    def test_gate_catches_a_leak_without_printing_it(self):
        leaked = json.loads(self.text)
        leaked["exchanges"][3]["response"]["body"]["device_challenges"][0]["device_uid"] = "abc"
        leaked["exchanges"][1]["response"]["body"]["primary_action"] = "nat-happy"
        text = json.dumps(leaked)
        result = redact.gate(text, leaked, redact.raw_values(self.raw))
        self.assertEqual(result["by_rule"], {"keyed-not-placeholder:device_uid": 1, "raw-value": 1})
        self.assertNotIn("nat-happy", json.dumps(result))

    def test_byte_relation_survives_redaction(self):
        self.assertEqual(redact.byte_relation(self.raw["capture"], native.ISSUER_ORIGIN),
                         {"checked": True, "executor_requests": 4, "requests_equal": True,
                          "executor_redirects": 1, "redirects_equal": True})
        self.assertEqual(redact.byte_relation(self.redacted["exchanges"], "http://identity.example.test"),
                         {"checked": True, "executor_requests": 4, "requests_equal": True,
                          "executor_redirects": 1, "redirects_equal": True})
        first = dict(self.redacted["exchanges"][0]["response"]["headers"])["Location"]
        self.assertTrue(first.startswith("/if/flow/test-flow/?client_id=test-client&"))
        self.assertIn("state=state-1", first)
        to = self.redacted["exchanges"][4]["response"]["body"]["to"]
        self.assertEqual(to, self.redacted["exchanges"][0]["request"]["url"][len("http://identity.example.test"):])
        callback = dict(self.redacted["exchanges"][5]["response"]["headers"])["Location"]
        self.assertEqual(callback, native.REDIRECT + "?code=code-1&state=state-1")

    def test_allow_list_and_typed_placeholders(self):
        body = self.redacted["exchanges"][1]["response"]["body"]
        self.assertEqual(body["component"], "ak-stage-identification")
        self.assertIs(body["password_fields"], True)
        self.assertEqual(body["user_fields"], ["username"])
        self.assertEqual(body["flow_designation"], "authentication")
        self.assertEqual(body["sources"], [])
        self.assertIsNone(body["captcha_stage"])
        self.assertEqual(body["order"], 0)
        self.assertEqual(body["application_pre"], "redacted")
        self.assertEqual(body["response_errors"], {"non_field_errors": [{"code": "redacted", "string": "redacted"}]})
        validate = self.redacted["exchanges"][3]["response"]["body"]
        self.assertEqual(validate["device_challenges"][0]["device_class"], "totp")
        self.assertEqual(validate["device_challenges"][0]["device_uid"], "redacted")
        self.assertEqual(validate["configuration_stages"], [])
        self.assertEqual(self.redacted["exchanges"][4]["response"]["body"]["final_redirect"], True)
        headers = dict(self.redacted["exchanges"][0]["response"]["headers"])
        self.assertEqual(headers["X-authentik-id"], "redacted")
        self.assertEqual(headers["Date"], "redacted")

    def test_set_cookie_keeps_its_shape(self):
        cookies = [v for e in self.redacted["exchanges"] for k, v in e["response"]["headers"] if k == "Set-Cookie"]
        self.assertEqual(cookies, [
            "cookie-1=redacted; HttpOnly; Path=/; SameSite=Lax",
            "cookie-2=redacted; expires=Fri, 01 Jan 2100 00:00:00 GMT; Max-Age=31449600; Path=/; SameSite=Lax",
            "cookie-3=; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/"])

    def test_unknown_query_parameters_and_hosts_are_dropped(self):
        out = redact.Redactor().url("http://auth.lan/if/flow/x/?secret=1&state=abc#frag")
        self.assertEqual(out, "http://identity.example.test/if/flow/test-flow/?redacted=redacted&state=state-1#redacted")
        self.assertEqual(redact.Redactor().url("http://192.168.3.2/private/"), "http://other.example.test/redacted/")

    def test_keys_and_header_names_are_allow_listed(self):
        raw = synthetic_raw()
        raw["capture"][1]["response"]["body"]["surprise_field"] = "x"
        raw["capture"][1]["response"]["headers"].append(["X-Surprise", "x"])
        redacted, _ = redact.redact_set("happy", raw)
        body = redacted["exchanges"][1]["response"]["body"]
        self.assertIn("redacted_key", body)
        self.assertNotIn("surprise_field", body)
        self.assertIn(["Redacted", "redacted"], redacted["exchanges"][1]["response"]["headers"])
        result = redact.gate(json.dumps(redacted), redacted, redact.raw_values(raw), redact.capture_leaves(raw))
        self.assertEqual(result["by_rule"], {"unlisted-key": 1, "unlisted-name": 1})

    def test_raw_leaves_must_not_come_back(self):
        leaked = json.loads(self.text)
        leaked["exchanges"][1]["response"]["body"]["primary_action"] = "Alkion (animus-lan) commissioning"
        result = redact.gate(json.dumps(leaked), leaked, (), redact.capture_leaves(self.raw))
        self.assertIn("raw-leaf", result["by_rule"])
        self.assertIn("raw-leaf-substring", result["by_rule"])

    def run_cli(self, *args):
        import subprocess
        import sys
        return subprocess.run([sys.executable, "-I", str(ROOT / "redact.py"), *map(str, args)],
                              capture_output=True, text=True)

    def test_failures_exit_non_zero_and_delete_the_redacted_capture(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            raw = synthetic_raw()
            raw["capture"][1]["response"]["body"]["surprise_field"] = "x"  # an unlisted key fails the gate
            source = Path(tmp) / "in.json"
            source.write_text(json.dumps({"happy": raw}))
            result = self.run_cli("split", source, Path(tmp) / "out")
            self.assertEqual(result.returncode, 1)
            self.assertFalse((Path(tmp) / "out" / "redacted" / "happy.json").exists())
            self.assertTrue(json.loads(result.stdout)["happy"]["redacted_deleted"])
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"x": "auth.lan"}))
            self.assertEqual(self.run_cli("gate", bad).returncode, 1)
            good = Path(tmp) / "good.json"
            good.write_text(json.dumps({"x": "redacted"}))
            self.assertEqual(self.run_cli("gate", good).returncode, 0)
            trace = ROOT / "happy.trace.json"
            self.assertEqual(self.run_cli("trace", trace, trace).returncode, 0)
            shorter = Path(tmp) / "short.json"
            shorter.write_text(json.dumps(json.loads(trace.read_text())[:-1]))
            self.assertEqual(self.run_cli("trace", trace, shorter).returncode, 1)

    def test_sha256sums_covers_everything_but_itself_and_the_summary(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "in.json"
            source.write_text(json.dumps({"happy": self.raw}))
            out = Path(tmp) / "out"
            self.assertEqual(self.run_cli("split", source, out).returncode, 0)
            result = self.run_cli("summary", out)
            self.assertEqual(result.returncode, 0)
            printed = json.loads(result.stdout)
            self.assertEqual(printed["summary_json_sha256"],
                             hashlib.sha256((out / "summary.json").read_bytes()).hexdigest())
            sums = (out / "SHA256SUMS").read_text()
            self.assertNotIn("summary.json", sums)
            check = subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=out, capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_split_writes_private_files(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "in.json"
            source.write_text(json.dumps({"happy": self.raw}))
            out = Path(tmp) / "out"
            from contextlib import redirect_stdout
            from io import StringIO
            buffer = StringIO()
            with redirect_stdout(buffer):
                redact.split(str(source), str(out))
            summary = json.loads(buffer.getvalue())["happy"]
            self.assertEqual(summary["gate"]["findings"], 0)
            self.assertEqual(summary["records_gate"]["findings"], 0)
            self.assertGreater(summary["raw_positive_control"], 0)
            for kind in ("raw", "records", "redacted", "gate"):
                path = out / kind / "happy.json"
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(out / kind).st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main(verbosity=1)
