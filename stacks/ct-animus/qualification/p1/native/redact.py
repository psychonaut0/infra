#!/usr/bin/env python3
"""Allow-list redactor and grep gate for native sign-in captures (Animus spec 2026-11-29,
decision 10). Standard library only; runs on the host, never inside the harness.

Redaction keeps only what the client reads:
- JSON: `component`, `password_fields`, `user_fields`, `flow_designation`,
  `device_class`, `final_redirect`, `to` (URL-redacted), dictionary keys
  (`response_errors` keys included), booleans and nulls, so empty lists, nulls and
  `configuration_stages` keep their shape. Every other string becomes "redacted" and
  every other number 0 (typed placeholders).
- URLs (Location, `to`, request URLs, discovery endpoints): the host becomes
  identity.example.test, the flow slug test-flow, the client test-client; state, nonce,
  code challenge, code and flow token become numbered placeholders; `next`, `iss`,
  `redirect_uri` and the executor `query` are redacted recursively and re-encoded with
  quote_plus. Because every placeholder is made of quote_plus-safe characters and the
  same raw value always gets the same placeholder, the byte relation "executor URL ==
  origin + /api/v3/flows/executor/<slug>/?query=" + quote_plus(<q>) survives redaction;
  `byte_relation` checks it on the redacted output.
- Headers: names kept; values only for Content-Type, Location (URL-redacted) and
  Set-Cookie, which keeps its attribute shape (Expires with commas, Max-Age, Path,
  SameSite, HttpOnly, Secure, deletion) with placeholder names and values.
- HTML bodies are never captured; request bodies are keys only.

The gate (mandatory, over the redacted output) reports, without printing any matched
value: fixed strings, UUIDs (dashed or 32 hex digits), the raw values of `device_uid`,
`application_pre` and `X-authentik-id` (and the other per-run values) found verbatim,
and those keys carrying anything but a placeholder.

  redact.py split NATIVE_JSON OUTDIR   # raw/, records/, redacted/, gate/ per set; one JSON line
  redact.py gate REDACTED [--raw RAW]  # one JSON line
  redact.py summary OUTDIR             # re-gate every file, write SHA256SUMS; one JSON line
  redact.py trace LEFT RIGHT           # two client traces (file, records, probe report); exit 1 if unequal

Every command exits non-zero on a gate finding or an unequal trace; `split` then deletes
the redacted capture that failed.
"""
import hashlib
import json
import os
import re
import sys
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote_plus, urlencode, urlsplit, urlunsplit

PLACEHOLDER_HOST = "identity.example.test"
PRIVATE_HOSTS = {"auth.lan"}
KEPT_NETLOCS = {"", "127.0.0.1:43819"}
APP_SCHEMES = {"dev.animusstudio.alkion.dev"}
FIXED = ("alkion-lan", "animus-lan", ".lan", "commissioning", "192.168.", "CT117")
UUID_DASHED = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
HEX32 = re.compile(r"[0-9a-fA-F]{32}")
KEYED = ("device_uid", "application_pre")
KEYED_HEADERS = ("x-authentik-id",)
PLACEHOLDERS = ("redacted", 0, None)

ALLOWED_SEGMENTS = {"", "if", "flow", "api", "v3", "flows", "executor", "application", "o", "authorize", "token",
                    "revoke", "jwks", ".well-known", "openid-configuration", "oauth2redirect", "callback", "userinfo",
                    "end-session", "introspect"}
QUERY_KEYS = {"client_id", "redirect_uri", "response_type", "scope", "state", "nonce", "code_challenge",
              "code_challenge_method", "prompt", "next", "query", "code", "iss", "error", "error_description",
              "flow_token", "inspector", "response_mode", "max_age"}
NUMBERED = {"state": "state", "nonce": "nonce", "code_challenge": "challenge", "code": "code", "flow_token": "flow-token"}
CONSTANTS = {"response_type": {"code"}, "scope": {"openid profile offline_access"},
             "code_challenge_method": {"S256", "plain"}, "prompt": {"login", "none", "consent"},
             "response_mode": {"query", "fragment", "form_post"}, "inspector": {"available"}}
URL_KEYS = {"to", "authorization_endpoint", "token_endpoint", "jwks_uri", "issuer", "userinfo_endpoint",
            "end_session_endpoint", "introspection_endpoint", "revocation_endpoint"}
ENUMS = {"flow_designation": {"authentication", "authorization", "enrollment", "invalidation", "recovery",
                              "stage_configuration", "unenrollment"},
         "device_class": {"totp", "static", "webauthn", "duo", "sms", "email", "mobile"}}
COMPONENT = re.compile(r"(ak-stage|xak-flow)-[a-z-]{1,48}")
USER_FIELDS = {"username", "email", "upn"}
KINDS = {"discovery", "authorize", "executor", "token", "jwks", "harness-authorize", "token-replay"}
REQUEST_HEADERS = {"Accept", "Content-Type", "Cookie", "Origin", "Referer", "User-Agent", "X-Authentik-CSRF"}
BODY_KEYS = {"component", "uid_field", "password", "code", "grant_type", "redirect_uri", "client_id",
             "code_verifier"}
# Dictionary keys and response header names are allow-listed: the sets seen in the T4
# campaign (2026-11-30) against the pinned 2026.8.5 image, plus the capture's own
# wrapper keys. Anything else becomes "redacted_key" / "Redacted" and fails the gate.
ALLOWED_KEYS = frozenset({
    "acr_values_supported", "alg", "allow_show_password", "application_pre", "application_pre_launch",
    "authorization_endpoint", "backchannel_logout_session_supported", "backchannel_logout_supported",
    "background", "background_themed_urls", "cancel_url", "captcha_stage", "challenge", "choices",
    "claims_parameter_supported", "claims_supported", "code", "code_challenge_methods_supported", "component",
    "configuration_stages", "device_authorization_endpoint", "device_challenges", "device_class", "device_uid",
    "dpop_signing_alg_values_supported", "e", "enable_remember_me", "end_session_endpoint", "error_message",
    "field_key", "fields", "final_redirect", "flow_designation", "flow_info", "frontchannel_logout_session_supported",
    "frontchannel_logout_supported", "grant_types_supported", "id_token_signing_alg_values_supported",
    "initial_value", "introspection_endpoint", "issuer", "jwks_uri", "keys", "kid", "kty", "label", "last_used",
    "layout", "length", "n", "non_field_errors", "non_json", "order", "over_limit", "passkey_challenge",
    "password_fields", "pending_user", "pending_user_avatar", "pending_user_identifier", "placeholder",
    "primary_action", "request_parameter_supported", "required", "response_errors", "response_modes_supported",
    "response_types_supported", "revocation_endpoint", "scopes_supported", "show_source_labels", "sources",
    "string", "sub_text", "subject_types_supported", "title", "to", "token_endpoint",
    "token_endpoint_auth_methods_supported", "type", "use", "user_fields", "userinfo_endpoint", "x5c", "x5t",
    "x5t#S256",
})
ALLOWED_RESPONSE_HEADERS = frozenset({
    "access-control-allow-origin", "allow", "cache-control", "connection", "content-language", "content-length",
    "content-type", "date", "location", "pragma", "referrer-policy", "server", "set-cookie", "vary",
    "x-authentik-id", "x-content-type-options", "x-frame-options", "x-powered-by",
})
UNLISTED_KEY = "redacted_key"
UNLISTED_NAME = "Redacted"
EXPIRED = "Thu, 01 Jan 1970 00:00:00 GMT"
FUTURE = "Fri, 01 Jan 2100 00:00:00 GMT"


class Redactor:
    def __init__(self):
        self.numbered = {}
        self.cookies = {}
        self.noncanonical = 0

    def number(self, kind, raw):
        key = (kind, raw)
        if key not in self.numbered:
            count = sum(1 for k, _ in self.numbered if k == kind) + 1
            if kind == "flow":
                self.numbered[key] = "test-flow" if count == 1 else f"test-flow-{count}"
            elif kind == "client":
                self.numbered[key] = "test-client" if count == 1 else f"test-client-{count}"
            else:
                self.numbered[key] = f"{kind}-{count}"
        return self.numbered[key]

    # ---- URLs

    def url(self, value):
        if not isinstance(value, str):
            return self.scalar(value)
        parts = urlsplit(value)
        scheme = parts.scheme if parts.scheme in ("", "http", "https") or parts.scheme in APP_SCHEMES else "redacted"
        if parts.netloc in KEPT_NETLOCS:
            netloc = parts.netloc
        elif parts.netloc.split(":")[0].lower() in PRIVATE_HOSTS:
            netloc = PLACEHOLDER_HOST
        else:
            netloc = "other.example.test"
        segments, previous = [], None
        for segment in parts.path.split("/"):
            if segment in ALLOWED_SEGMENTS:
                segments.append(segment)
            elif previous in ("flow", "executor"):
                segments.append(self.number("flow", segment))
            elif previous == "o":
                segments.append(self.number("client", segment))
            else:
                segments.append("redacted")
            previous = segment
        return urlunsplit((scheme, netloc, "/".join(segments), self.query(parts.query) if parts.query else "",
                           "redacted" if parts.fragment else ""))

    def query(self, query):
        pairs = parse_qsl(query, keep_blank_values=True)
        if urlencode(pairs) != query:
            self.noncanonical += 1
        out = []
        for key, value in pairs:
            if key not in QUERY_KEYS:
                out.append(("redacted", "redacted"))
                continue
            if key == "client_id":
                value = self.number("client", value)
            elif key in ("redirect_uri", "iss", "next"):
                value = self.url(value)
            elif key == "query":
                value = self.query(value)
            elif key in NUMBERED:
                value = self.number(NUMBERED[key], value)
            elif key in CONSTANTS:
                value = value if value in CONSTANTS[key] else "redacted"
            elif key == "error":
                value = value if re.fullmatch(r"[a-z_]{1,64}", value) else "redacted"
            else:
                value = "redacted"
            out.append((key, value))
        return urlencode(out)

    # ---- JSON

    def scalar(self, value):
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return 0
        return "redacted"

    def key(self, key):
        return key if key in ALLOWED_KEYS else UNLISTED_KEY

    def json(self, value, key=None):
        if isinstance(value, dict):
            return {self.key(k): self.json(v, k) for k, v in value.items()}
        if isinstance(value, list):
            if key == "user_fields":
                return [v if v in USER_FIELDS else "redacted" for v in value]
            return [self.json(v) for v in value]
        if key in URL_KEYS:
            return self.url(value)
        if key == "component" and isinstance(value, str) and COMPONENT.fullmatch(value):
            return value
        if key in ENUMS and value in ENUMS[key]:
            return value
        return self.scalar(value)

    # ---- headers

    def cookie_name(self, name):
        if name not in self.cookies:
            self.cookies[name] = f"cookie-{len(self.cookies) + 1}"
        return self.cookies[name]

    def set_cookie(self, raw, date):
        first, *rest = raw.split(";")
        name, _, value = first.partition("=")
        out = [f"{self.cookie_name(name.strip())}={'' if value.strip() == '' else 'redacted'}"]
        for part in rest:
            key, has, val = part.strip().partition("=")
            lower = key.lower()
            if lower == "expires":
                try:
                    past = parsedate_to_datetime(val) <= parsedate_to_datetime(date) if date else None
                except (TypeError, ValueError):
                    past = None
                val = "redacted" if past is None else (EXPIRED if past else FUTURE)
                if "-" in part:
                    val = val.replace(" Jan ", "-Jan-")
            elif lower == "max-age":
                val = val if re.fullmatch(r"-?[0-9]{1,10}", val) else "redacted"
            elif lower == "path":
                val = val if re.fullmatch(r"/[A-Za-z0-9_./-]{0,64}", val) and not any(
                    s.lower() in val.lower() for s in FIXED) else "/redacted"
            elif lower == "samesite":
                val = val if val.lower() in ("lax", "strict", "none") else "redacted"
            elif lower == "domain":
                val = PLACEHOLDER_HOST
            elif lower in ("httponly", "secure", "partitioned"):
                val = ""
            else:
                key, val = "Redacted", "redacted"
            out.append(key + ("=" + val if has else ""))
        return "; ".join(out)

    def headers(self, pairs):
        date = next((v for k, v in pairs if k.lower() == "date"), None)
        out = []
        for name, value in pairs:
            lower = name.lower()
            if lower == "location":
                value = self.url(value)
            elif lower == "set-cookie":
                value = self.set_cookie(value, date)
            elif lower == "content-type":
                value = value if re.fullmatch(r"[a-z]+/[a-z0-9.+-]+(; ?charset=[A-Za-z0-9-]+)?", value) else "redacted"
            else:
                value = "redacted"
            out.append([name if lower in ALLOWED_RESPONSE_HEADERS else UNLISTED_NAME, value])
        return out

    # ---- one capture

    def capture(self, exchanges):
        out = []
        for exchange in exchanges:
            request, response = exchange["request"], exchange["response"]
            out.append({
                "kind": exchange["kind"] if exchange["kind"] in KINDS else "redacted",
                "request": {"method": request["method"] if request["method"] in ("GET", "POST") else "redacted",
                            "url": self.url(request["url"]),
                            "header_names": [n if n in REQUEST_HEADERS else UNLISTED_NAME for n in request["header_names"]],
                            "body_keys": [k if k in BODY_KEYS else UNLISTED_KEY for k in request["body_keys"]]},
                "response": {"status": response["status"] if isinstance(response["status"], int) else 0,
                             "headers": self.headers(response["headers"]),
                             "body": self.json(response["body"])}})
        return out


def redact_set(name, raw):
    redactor = Redactor()
    exchanges = redactor.capture(raw.get("capture", []))
    return {"set": name if re.fullmatch(r"[a-z0-9-]{1,64}", name) else "redacted", "exchanges": exchanges}, redactor


def byte_relation(exchanges, origin):
    """From the first authorize Location: slug and q; the executor URL built with
    quote_plus must equal every executor request URL and every executor redirect."""
    first = next((e for e in exchanges if e["kind"] == "authorize"), None)
    location = next((v for k, v in (first or {}).get("response", {}).get("headers", []) if k.lower() == "location"), None)
    match = re.fullmatch(r"(?:[a-z]+://[^/]+)?/if/flow/([A-Za-z0-9_-]{1,64})/\?(.*)", location or "", re.S)
    if not match:
        return {"checked": False}
    built = origin + "/api/v3/flows/executor/" + match.group(1) + "/?query=" + quote_plus(match.group(2))
    built_pq = built[len(origin):]
    requests = [e["request"]["url"] for e in exchanges if e["kind"] == "executor"]
    redirects = [v for e in exchanges if e["kind"] == "executor" and e["response"]["status"] in (301, 302, 303, 307, 308)
                 for k, v in e["response"]["headers"] if k.lower() == "location"]
    return {"checked": True, "executor_requests": len(requests), "requests_equal": all(u == built for u in requests),
            "executor_redirects": len(redirects), "redirects_equal": all(v in (built, built_pq) for v in redirects)}


# ---------------------------------------------------------------- the gate


def walk(value, key=None):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from walk(v, k)
    elif isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], str) and value[0].lower() in KEYED_HEADERS:
            yield value[0].lower(), value[1]
        for v in value:
            yield from walk(v, key)
    else:
        yield key, value


def raw_values(raw):
    """Per-run values from the raw capture that must not survive redaction."""
    values = set()
    for key, value in walk(raw):
        if key in KEYED or key in KEYED_HEADERS or key in ("pending_user", "pending_user_avatar", "request_id"):
            if value not in (None, "") and not isinstance(value, bool):
                values.add(str(value))
    for exchange in raw.get("capture", []):
        query = urlsplit(exchange["request"]["url"]).query
        for key, value in parse_qsl(query, keep_blank_values=True):
            if key in ("state", "nonce", "code_challenge", "client_id"):
                values.add(value)
            if key == "query":
                values.update(v for k, v in parse_qsl(value, keep_blank_values=True)
                              if k in ("state", "nonce", "code_challenge"))
        values.update(seg for seg in urlsplit(exchange["request"]["url"]).path.split("/")
                      if seg and seg not in ALLOWED_SEGMENTS)
    return values


# Public protocol names the records list on purpose: token-reply keys, ID-token claim
# names (also in discovery's claims_supported), Prompt field types, the app's public
# callback scheme (echoed in Access-Control-Allow-Origin).
PUBLIC_NAMES = frozenset({
    "access_token", "id_token", "refresh_token", "token_type", "expires_in", "scope", "error", "error_description",
    "request_id", "acr", "amr", "aud", "auth_time", "exp", "given_name", "groups", "hub_authentication_policy",
    "hub_factor_time", "iat", "iss", "jti", "name", "nickname", "nonce", "preferred_username", "sid", "sub",
    "checkbox", "text", "static",
} | APP_SCHEMES | {scheme + ":" for scheme in APP_SCHEMES})
EXEMPT_LITERALS = frozenset(
    ALLOWED_KEYS | ALLOWED_RESPONSE_HEADERS | REQUEST_HEADERS | BODY_KEYS | KINDS | USER_FIELDS | ALLOWED_SEGMENTS
    | {v for values in ENUMS.values() for v in values} | {v for values in CONSTANTS.values() for v in values}
    | PUBLIC_NAMES | {"GET", "POST"})
CONTENT_TYPE = re.compile(r"[a-z]+/[a-z0-9.+-]+(; ?charset=[A-Za-z0-9-]+)?")


def leaves(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from leaves(v)
    elif isinstance(value, list):
        for v in value:
            yield from leaves(v)
    elif isinstance(value, str):
        yield value


def capture_leaves(raw):
    """Every string leaf of the raw capture that the allow-list does not keep by design."""
    return {v for v in leaves(raw.get("capture", [])) if len(v) >= 4 and v not in EXEMPT_LITERALS
            and v.lower() not in ALLOWED_RESPONSE_HEADERS and not COMPONENT.fullmatch(v) and not CONTENT_TYPE.fullmatch(v)}


def keys_of(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from keys_of(v)
    elif isinstance(value, list):
        for v in value:
            yield from keys_of(v)


def gate(text, parsed, secrets_from_raw=(), raw_leaves=()):
    """Findings by rule; never a matched value. `raw_leaves`: every raw string leaf must
    not come back as a leaf, and the long ones (16+ characters) not even inside one."""
    findings = {}

    def hit(rule, count=1):
        if count:
            findings[rule] = findings.get(rule, 0) + count

    lower = text.lower()
    for needle in FIXED:
        hit("fixed:" + needle, lower.count(needle.lower()))
    hit("uuid:dashed", len(UUID_DASHED.findall(text)))
    hit("uuid:32hex", len(HEX32.findall(text)))
    long_values = [v for v in secrets_from_raw if len(v) >= 6]
    for value in long_values:
        hit("raw-value", 1 if value in text else 0)
    output_leaves = set(leaves(parsed))
    hit("raw-leaf", len(output_leaves & set(raw_leaves)))
    hit("raw-leaf-substring", sum(1 for v in raw_leaves if len(v) >= 16 and v in text))
    hit("unlisted-key", sum(1 for k in keys_of(parsed) if k == UNLISTED_KEY))
    hit("unlisted-name", sum(1 for v in output_leaves if v in (UNLISTED_NAME, UNLISTED_KEY)))
    keyed = 0
    for key, value in walk(parsed):
        if key in KEYED or key in KEYED_HEADERS:
            keyed += 1
            hit("keyed-not-placeholder:" + key, 0 if value in PLACEHOLDERS else 1)
    return {"findings": sum(findings.values()), "by_rule": dict(sorted(findings.items())),
            "raw_values_checked": len(long_values), "raw_leaves_checked": len(raw_leaves),
            "keyed_values_checked": keyed}


# ---------------------------------------------------------------- files


def write_private(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(text)
    os.chmod(path, 0o600)
    return hashlib.sha256(text.encode()).hexdigest()


def dump(value):
    return json.dumps(value, indent=1, sort_keys=True) + "\n"


def split(native_json, outdir):
    results = json.loads(Path(native_json).read_text() or "{}")
    out = Path(outdir)
    summary = {}
    for name, raw in sorted(results.items()):
        if not re.fullmatch(r"[a-z0-9-]{1,64}", name):
            raise SystemExit("bad set name")
        raw_text, records = dump(raw), raw.get("records", {"harness_error": raw.get("harness_error")})
        redacted, redactor = redact_set(name, raw)
        redacted_text, records_text = dump(redacted), dump(records)
        secrets_from_raw, raw_leaves = raw_values(raw), capture_leaves(raw)
        result = {
            "raw_sha256": write_private(out / "raw" / f"{name}.json", raw_text),
            "records_sha256": write_private(out / "records" / f"{name}.json", records_text),
            "redacted_sha256": write_private(out / "redacted" / f"{name}.json", redacted_text),
            "gate": gate(redacted_text, redacted, secrets_from_raw, raw_leaves),
            "records_gate": gate(records_text, records, secrets_from_raw, raw_leaves),
            "raw_positive_control": gate(raw_text, raw)["findings"],
            "redacted_byte_relation": byte_relation(redacted["exchanges"], "http://" + PLACEHOLDER_HOST),
            "raw_byte_relation": byte_relation(raw.get("capture", []), "http://auth.lan"),
            "noncanonical_queries": redactor.noncanonical,
        }
        if "harness_error" in raw:
            result["harness_error"] = raw["harness_error"]
        else:
            result.update({key: records.get(key) for key in ("outcome", "screens", "distinct_screens", "ceremonies",
                                                              "posts", "byte_match")})
        if result["gate"]["findings"] or result["records_gate"]["findings"]:
            # Fail closed: a redacted capture that did not pass the gate is never kept.
            (out / "redacted" / f"{name}.json").unlink()
            result["redacted_sha256"] = None
            result["redacted_deleted"] = True
        write_private(out / "gate" / f"{name}.json", dump(result))
        summary[name] = result
    print(json.dumps(summary, sort_keys=True))
    if any(r.get("redacted_deleted") for r in summary.values()):
        raise SystemExit(1)


def summarize(outdir):
    out = Path(outdir)
    redactor_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    totals = {"redacted": 0, "records": 0}
    files = {}
    for kind in ("redacted", "records"):
        for path in sorted((out / kind).glob("*.json")):
            text = path.read_text()
            raw_path = out / "raw" / path.name
            raw = json.loads(raw_path.read_text()) if raw_path.exists() else {}
            result = gate(text, json.loads(text), raw_values(raw), capture_leaves(raw))
            totals[kind] += result["findings"]
            files[f"{kind}/{path.name}"] = result["findings"]
    # SHA256SUMS covers every receipt written so far. Outside it: SHA256SUMS itself,
    # summary.json (written here, after it, holding its hash) and down.json (written later
    # by `run.sh down`).
    lines = []
    for path in sorted(p for p in out.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS", "summary.json")):
        lines.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(out)}")
    sums = "\n".join(lines) + "\n"
    sums_sha = write_private(out / "SHA256SUMS", sums)
    text = json.dumps({"redact_py_sha256": redactor_sha, "gate_findings": totals, "files_gated": files,
                       "sha256sums_sha256": sums_sha, "files_summed": len(lines)}, sort_keys=True) + "\n"
    summary_sha = write_private(out / "summary.json", text)
    print(json.dumps({"summary_json_sha256": summary_sha, **json.loads(text)}, sort_keys=True))
    if sum(totals.values()):
        raise SystemExit(1)


def client_trace(path):
    """The client's own requests (authorize, executor) from a trace file, a records file
    or a probe report."""
    data = json.loads(Path(path).read_text())
    trace = data if isinstance(data, list) else data.get("trace", [])
    return [entry for entry in trace if entry.get("kind") in ("authorize", "executor")]


def compare_trace(left_path, right_path):
    """Spec decision 10: two client traces must be equal (Alkion's T2 file, the mimic's
    records, the Dart probe's report). Exits non-zero when they differ."""
    left, right = client_trace(left_path), client_trace(right_path)
    first = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), None)
    equal = left == right and bool(left)
    print(json.dumps({"left_entries": len(left), "right_entries": len(right), "equal": equal,
                      "first_difference": None if equal else (first if first is not None else min(len(left), len(right))),
                      "left_sha256": hashlib.sha256(Path(left_path).read_bytes()).hexdigest(),
                      "right_sha256": hashlib.sha256(Path(right_path).read_bytes()).hexdigest()},
                     sort_keys=True))
    if not equal:
        raise SystemExit(1)


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "split" and len(sys.argv) == 4:
        split(sys.argv[2], sys.argv[3])
    elif command == "gate" and len(sys.argv) in (3, 5):
        text = Path(sys.argv[2]).read_text()
        raw = json.loads(Path(sys.argv[4]).read_text()) if len(sys.argv) == 5 and sys.argv[3] == "--raw" else {}
        result = gate(text, json.loads(text), raw_values(raw), capture_leaves(raw))
        print(json.dumps(result, sort_keys=True))
        if result["findings"]:
            raise SystemExit(1)
    elif command == "trace" and len(sys.argv) == 4:
        compare_trace(sys.argv[2], sys.argv[3])
    elif command == "summary" and len(sys.argv) == 3:
        summarize(sys.argv[2])
    else:
        raise SystemExit(__doc__)
