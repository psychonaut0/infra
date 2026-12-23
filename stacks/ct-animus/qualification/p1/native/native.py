"""Python mimic of Alkion's native sign-in (Animus spec 2026-11-29, decision 1).

Runs inside the isolated harness network only: every request goes to
http://auth-server:9000 with Host auth.lan, and a URL whose origin is not the issuer
origin is never sent. It replays the exact native sequence Alkion's NativeAnimusSignIn
will use:

- the SDK's discovery GET, and the authorization endpoint checked to be on the issuer
  origin before any ceremony request;
- a fresh in-memory cookie jar per ceremony (host-only, at most 16 cookies of 4 KiB,
  each Set-Cookie parsed on its own, deletion honoured, Secure only over HTTPS);
- authorize GET; the flow slug derived from its 302 Location in the spec's order
  (resolve, origin, raw path regex, exactly one `next` equal to the authorize path and
  query, no `flow_token` or `inspector`);
- one executor URL, `<issuer origin>/api/v3/flows/executor/<slug>/?query=` + E(q),
  with E the explicit quote_plus encoder below, used for every executor GET and POST;
- only the two known challenge shapes answered; anything else ends `unsupported`;
- the second authorize GET, whose 302 Location is the callback: matched against the
  redirect URI and never fetched;
- the token POST with no Cookie, then the JWKS GET to check the ID token.

Output: one line `T4NATIVE <json>` with, per set, structural records and a capture of
the response sequence. Passwords, TOTP codes, PKCE verifiers, cookie values, the CSRF
value, the authorization code and every token never leave this process: request bodies
are recorded as keys only, Set-Cookie values and the callback `code` are masked before
capture, and the token response is reduced to key names, claim names and booleans.
Usage: python -I native.py SET [SET ...]; sets are listed in SETS.
"""
import base64
import hashlib
import hmac
import http.client
import json
import re
import secrets
import struct
import sys
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote_plus, urlencode, urljoin, urlsplit

HOST = "auth.lan"
ISSUER_ORIGIN = "http://" + HOST
CLIENT_ID = "alkion-lan"
ISSUER = ISSUER_ORIGIN + "/application/o/" + CLIENT_ID + "/"
REDIRECT = "dev.animusstudio.alkion.dev:/oauth2redirect"
EXECUTOR = "/api/v3/flows/executor/"
# Used only to label records (slug_is_expected); the client never builds a URL from it.
EXPECTED_SLUG = "animus-lan-normal"
USERS_FILE = Path("/state/native-users.json")
USERS = json.loads(USERS_FILE.read_text()) if USERS_FILE.exists() else {}
NOTICE = ("Sign-in couldn't be completed. Go back to where you started and try again. "
          "After several tries, wait 15 minutes first.")

WINDOW_SECONDS = 300.0
MIN_LEFT_SECONDS = 5.0
MAX_REQUESTS_PER_ACTION = 12  # spec decision 1.7 as revised after T1 (8 measured, no headroom)
REQUEST_TIMEOUT = 20
BODY_LIMIT = 1 << 20
MAX_COOKIES = 16
MAX_COOKIE_BYTES = 4096
SLUG_PATH = re.compile(r"/if/flow/([A-Za-z0-9_-]{1,64})/")  # used with fullmatch
SAFE_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.-~")
MASKED_CODE = "masked-code"
RETRY_PAUSE_SECONDS = 3
GO = Path("/signal/go")
PARK_LIMIT_SECONDS = 240
REDIRECT_STATUSES = (301, 302, 303, 307, 308)


def encode_query_value(text):
    """Spec decision 1 step 3, pinned to Python's quote_plus: space -> '+', every byte
    other than A-Z a-z 0-9 _ . - ~ -> %XX upper case. Written out, as Alkion's will be."""
    out = []
    for byte in text.encode("utf-8"):
        if byte in SAFE_BYTES:
            out.append(chr(byte))
        elif byte == 0x20:
            out.append("+")
        else:
            out.append("%%%02X" % byte)
    return "".join(out)


def hotp(key, step, digits=6):
    """RFC 4226/6238 (SHA-1) code for one time step."""
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return (int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 10 ** digits


USED_STEPS = {}


def totp(name, wrong=False):
    """Code for the current step, never one already used for this account."""
    key = bytes.fromhex(USERS[name]["totp_key"])
    while True:
        step = int(time.time()) // 30
        if step > USED_STEPS.get(name, -1):
            break
        time.sleep(1)
    code = hotp(key, step)
    if wrong:
        return str((code + 1) % 1000000).zfill(6)
    USED_STEPS[name] = step
    return str(code).zfill(6)


def pkce():
    verifier = secrets.token_urlsafe(48)[:64]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def origin_of(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else None


def path_query(url):
    parts = urlsplit(url)
    return parts.path + ("?" + parts.query if parts.query else "")


def shape_of(text):
    """Character classes of a value, never the value: digits -> 9, letters -> a."""
    return re.sub(r"[A-Za-z]", "a", re.sub(r"[0-9]", "9", text))


# ---------------------------------------------------------------- outcomes


class Ending(Exception):
    kind = "ending"

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Refused(Ending):
    kind = "refused"


class Unsupported(Ending):
    kind = "unsupported"


class TimedOut(Ending):
    kind = "timed_out"


class Cancelled(Ending):
    kind = "cancelled"


class Unavailable(Ending):
    kind = "unavailable"


# ---------------------------------------------------------------- cookie jar


def parse_set_cookie(raw):
    """One Set-Cookie header value -> (name, value, [(attribute, value-or-None)])."""
    first, *rest = raw.split(";")
    name, sep, value = first.partition("=")
    if not sep:
        return None
    attrs = []
    for part in rest:
        key, has, val = part.strip().partition("=")
        if key:
            attrs.append((key.strip(), val.strip() if has else None))
    return name.strip(), value.strip(), attrs


class Jar:
    """One ceremony's cookies: memory only, host-only on the issuer origin."""

    def __init__(self, https=False):
        self.https = https
        self.cookies = {}
        self.shapes = []
        self.names_seen = []
        self.rejected = {"secure_over_http": 0, "too_large": 0, "too_many": 0, "foreign_domain": 0, "malformed": 0}
        self.max_size = 0

    def receive(self, values, response_date=None):
        for raw in values:
            parsed = parse_set_cookie(raw)
            if parsed is None:
                self.rejected["malformed"] += 1
                continue
            name, value, attrs = parsed
            lower = {k.lower(): v for k, v in attrs}
            expires = lower.get("expires")
            expires_past = None
            if expires is not None:
                try:
                    when = parsedate_to_datetime(expires)
                    now = parsedate_to_datetime(response_date) if response_date else None
                    expires_past = when.timestamp() <= (now.timestamp() if now else time.time())
                except (TypeError, ValueError):
                    expires_past = None
            max_age = lower.get("max-age")
            try:
                max_age_value = int(max_age) if max_age is not None else None
            except ValueError:
                max_age_value = None
            deleting = (max_age_value is not None and max_age_value <= 0) or (max_age_value is None and expires_past)
            shape = {
                "name": name,
                "value": "empty" if value == "" else "present",
                "attributes": [k for k, _ in attrs],
                "expires_shape": shape_of(expires) if expires is not None else None,
                "expires_has_comma": expires is not None and "," in expires,
                "expires_past": expires_past,
                "max_age": None if max_age is None else ("<=0" if (max_age_value or 0) <= 0 else ">0"),
                "path": lower.get("path"),
                "samesite": lower.get("samesite"),
                "httponly": "httponly" in lower,
                "secure": "secure" in lower,
                "domain": "domain" in lower,
                "deletion": bool(deleting),
            }
            accepted = True
            if "secure" in lower and not self.https:
                self.rejected["secure_over_http"] += 1
                accepted = False
            elif "domain" in lower and (lower["domain"] or "").lstrip(".").lower() != HOST:
                self.rejected["foreign_domain"] += 1
                accepted = False
            elif len(name) + len(value) > MAX_COOKIE_BYTES:
                self.rejected["too_large"] += 1
                accepted = False
            shape["accepted"] = accepted
            self.shapes.append(shape)
            if name not in self.names_seen:
                self.names_seen.append(name)
            if not accepted:
                continue
            if deleting:
                self.cookies.pop(name, None)
            elif name in self.cookies or len(self.cookies) < MAX_COOKIES:
                self.cookies[name] = value
            else:
                self.rejected["too_many"] += 1
            self.max_size = max(self.max_size, len(self.cookies))

    def has(self, name):
        return name in self.cookies

    def header(self):
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items()) or None

    def clear(self):
        self.cookies.clear()


# ---------------------------------------------------------------- transport


class Response:
    def __init__(self, status, headers, ctype, data, length):
        self.status = status
        self.headers = headers
        self.ctype = ctype
        self.data = data
        self.length = length

    def header(self, name):
        return next((v for k, v in self.headers if k.lower() == name.lower()), None)

    @property
    def location(self):
        return self.header("Location")


def mask_location(value):
    """The callback's `code` is a credential: masked in place (every other byte kept)
    before it is captured."""
    return re.sub(r"([?&]code=)[^&#]*", lambda m: m.group(1) + MASKED_CODE, value)


def mask_set_cookie(value):
    parsed = parse_set_cookie(value)
    if parsed is None:
        return "masked-malformed"
    name, val, _ = parsed
    rest = value.split(";", 1)[1] if ";" in value else ""
    masked = "" if val == "" else "masked-cookie-value"
    return f"{name}={masked}" + (";" + rest if rest else "")


class Client:
    """Every request of one ceremony, with the trace and the capture."""

    def __init__(self):
        self.trace = []
        self.capture = []
        # What the ingress adds, not the client: a connection of its own per ceremony, so the
        # sets of one run don't use up each other's tries. Never in the trace or the capture.
        self.address = "2001:db8:%x:%x::1" % (secrets.randbelow(0x8000), secrets.randbelow(0x10000))
        self.since_action = 0
        self.cookie_headers_sent = []

    def action(self):
        self.since_action = 0

    def send(self, kind, method, url, jar=None, body=None, form=False, ceremony=True, keep_body=True):
        if origin_of(url) != ISSUER_ORIGIN:
            raise Unsupported("request_off_issuer_origin")
        self.since_action += 1
        if self.since_action > MAX_REQUESTS_PER_ACTION:
            raise Unsupported("too_many_requests_between_actions")
        target = path_query(url)
        headers = {"Accept": "application/json", "User-Agent": "Alkion"}
        if ceremony:
            headers["Origin"] = ISSUER_ORIGIN
            headers["Referer"] = ISSUER_ORIGIN + "/"
        cookie = jar.header() if jar is not None else None
        if cookie:
            headers["Cookie"] = cookie
        if jar is not None and jar.has("authentik_csrf"):
            headers["X-Authentik-CSRF"] = jar.cookies["authentik_csrf"]
        encoded = None
        if body is not None:
            encoded = (urlencode(body) if form else json.dumps(body)).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        self.cookie_headers_sent.append((kind, "Cookie" in headers))
        names = sorted(headers)
        query_keys = [k for k, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True)]
        self.trace.append({"kind": kind, "method": method, "path": path_template(urlsplit(url).path),
                           "query_keys": query_keys, "header_names": names,
                           "body_keys": sorted(body) if body is not None else []})
        wire = dict(headers, Host=HOST, Connection="close", **{"X-Forwarded-For": self.address})
        conn = http.client.HTTPConnection("auth-server", 9000, timeout=REQUEST_TIMEOUT)
        try:
            try:
                conn.request(method, target, body=encoded, headers=wire)
                response = conn.getresponse()
                raw = response.read(BODY_LIMIT + 1)
            except (OSError, http.client.HTTPException):
                raise Unavailable("transport")
            encoded = None  # the request body is dropped once its response arrived
            pairs = response.getheaders()
            if jar is not None:
                jar.receive([v for k, v in pairs if k.lower() == "set-cookie"],
                            next((v for k, v in pairs if k.lower() == "date"), None))
            ctype = (response.getheader("Content-Type") or "").split(";", 1)[0].strip()
            data = None
            if len(raw) > BODY_LIMIT:
                ctype_note = "over_limit"
            else:
                ctype_note = None
                if ctype == "application/json":
                    try:
                        data = json.loads(raw)
                    except ValueError:
                        data = None
            captured_headers = []
            for k, v in pairs:
                if k.lower() == "set-cookie":
                    v = mask_set_cookie(v)
                elif k.lower() == "location":
                    v = mask_location(v)
                captured_headers.append([k, v])
            if data is not None and keep_body:
                captured_body = data
            elif data is not None:
                captured_body = {"keys": sorted(data) if isinstance(data, dict) else []}
            else:
                captured_body = {"non_json": ctype or None, "length": len(raw), "over_limit": ctype_note is not None}
            self.capture.append({"kind": kind, "request": {"method": method, "url": url, "header_names": names,
                                                           "body_keys": sorted(body) if body is not None else []},
                                 "response": {"status": response.status, "headers": captured_headers,
                                              "body": captured_body}})
            if ctype_note:
                raise Unsupported("body_over_limit")
            return Response(response.status, pairs, ctype, data, len(raw))
        finally:
            conn.close()


SLUG_HOLDER = {}


def path_template(path):
    """A path with the issuer's client and the derived slug as placeholders (records only)."""
    slug = SLUG_HOLDER.get("slug")
    out = path.replace("/application/o/" + CLIENT_ID + "/", "/application/o/{client}/")
    if slug:
        out = out.replace("/if/flow/" + slug + "/", "/if/flow/{slug}/").replace(EXECUTOR + slug + "/", EXECUTOR + "{slug}/")
    return out


def location_shape(value, base):
    """Form, path template and query keys of a Location or `to`, never a value."""
    if value is None:
        return None
    parts = urlsplit(value)
    if parts.scheme and parts.scheme not in ("http", "https"):
        form = "app-scheme"
    elif parts.netloc:
        form = "absolute" if origin_of(value) == ISSUER_ORIGIN else "absolute-other-origin"
    else:
        form = "relative"
    keys = [k for k, _ in parse_qsl(parts.query, keep_blank_values=True)]
    path = path_template(parts.path) if form in ("relative", "absolute") else (
        "{redirect_path}" if (parts.scheme, parts.netloc, parts.path) == redirect_parts() else "other")
    return {"form": form, "path": path, "query_keys": keys}


def redirect_parts():
    parts = urlsplit(REDIRECT)
    return parts.scheme, parts.netloc, parts.path


def is_callback(url):
    parts = urlsplit(url)
    return (parts.scheme, parts.netloc, parts.path) == redirect_parts()


class Window:
    """The 300 s window by the monotonic and the wall clock; the earlier end wins."""

    def __init__(self):
        self.mono = time.monotonic()
        self.wall = time.time()

    def left(self):
        return min(WINDOW_SECONDS - (time.monotonic() - self.mono), WINDOW_SECONDS - (time.time() - self.wall))


# ---------------------------------------------------------------- the ceremony


def challenge_record(data):
    component = data.get("component")
    record = {"component": component, "fields": sorted(data)}
    if "response_errors" in data:
        record["response_errors_keys"] = sorted(data.get("response_errors") or {})
    if component == "ak-stage-identification":
        record.update({"password_fields": data.get("password_fields"), "user_fields": data.get("user_fields"),
                       "flow_designation": data.get("flow_designation"),
                       "captcha_stage": bool(data.get("captcha_stage")),
                       "passkey_challenge": bool(data.get("passkey_challenge")),
                       "sources": len(data.get("sources") or [])})
    elif component == "ak-stage-authenticator-validate":
        record.update({"device_challenges": [{"device_class": c.get("device_class"), "fields": sorted(c)}
                                             for c in data.get("device_challenges") or []],
                       "configuration_stages": len(data.get("configuration_stages") or [])})
    elif component == "xak-flow-redirect":
        record.update({"final_redirect": data.get("final_redirect")})
    elif component in ("ak-stage-access-denied", "ak-stage-flow-error"):
        record["notice_text"] = data.get("error_message") == NOTICE
    elif component == "ak-stage-prompt":
        record["prompt_field_types"] = [f.get("type") for f in data.get("fields") or []]
    return record


def identification_ok(data, first):
    if data.get("password_fields") is not True or data.get("user_fields") != ["username"]:
        return False
    if data.get("captcha_stage") or data.get("passkey_challenge") or data.get("sources"):
        return False
    if first and data.get("flow_designation") != "authentication":
        return False
    return True


def validate_ok(data):
    challenges = data.get("device_challenges") or []
    return (len(challenges) == 1 and challenges[0].get("device_class") == "totp"
            and not data.get("configuration_stages"))


class Ceremony:
    """One Connect: `answers` are what the user types, in order, as (screen, user, which,
    options); when they run out the user closes the screen. Options, all harness-only:
    `pause_before` (seconds before submitting), `pause_after` (seconds after the answer was
    accepted), `park_after` (after acceptance, wait for /signal/go while run.sh acts) and
    `drop_query` ("post-strict": this POST without `query`, then the client's own checks;
    "post": the same, but the harness puts `query` back on the next GET; "rest": this POST
    and every later executor request without it). `enforce_window=False` lets a late answer reach the
    server (capture only). `retry_pause` is the time a person takes to answer a retry
    screen. `authorize_extra` changes the authorize parameters (None removes one).
    `harness` lists extra authorize GETs that are evidence, never client behaviour:
    "authorize_after" (after a failure, same jar), "authorize_replay" (after the code, same
    jar and a fresh one) and "silent_new_request" (a new request without `prompt`, same jar).
    `code_replay` sends the token POST a second time with the same code."""

    def __init__(self, label, answers, enforce_window=True, retry_pause=RETRY_PAUSE_SECONDS,
                 authorize_extra=None, harness=(), code_replay=False, second_authorize_extra=None):
        self.label = label
        self.retry_pause = retry_pause
        self.answers = list(answers)
        self.enforce_window = enforce_window
        self.authorize_extra = authorize_extra or {}
        self.harness = tuple(harness)
        self.code_replay = code_replay
        self.second_authorize_extra = second_authorize_extra or {}
        self.query_dropped = None
        self.waits = []
        self.client = Client()
        self.jar = Jar(https=False)
        self.steps = []
        self.screens = []
        self.ceremonies = 0
        self.posts = 0
        self.byte_matches = []
        self.flow_redirects = []
        self.csrf_header_sent = False
        self.records = {}

    def step(self, response, note=None):
        record = {"n": len(self.client.trace), "kind": self.client.trace[-1]["kind"],
                  "method": self.client.trace[-1]["method"], "status": response.status,
                  "content_type": response.ctype or None,
                  "location": location_shape(response.location, None),
                  "set_cookie": [parse_set_cookie(v)[0] for k, v in response.headers
                                 if k.lower() == "set-cookie" and parse_set_cookie(v)]}
        if isinstance(response.data, dict) and record["kind"] == "executor":
            record["challenge"] = challenge_record(response.data)
        if note:
            record.update(note)
        self.steps.append(record)
        return record

    def ask(self, screen, error):
        self.screens.append(screen + (":error" if error else ""))
        if not self.answers or self.answers[0][0] != screen:
            raise Cancelled("closed_on_" + screen + ("_retry" if error else ""))
        answer = self.answers.pop(0)
        if error:
            # A person reads the error and types again; TOTP verification is throttled
            # for 1 s after the first failure (2, 4, ... after more), even for a right code.
            time.sleep(self.retry_pause)
        self.client.action()
        options = answer[3]
        if options.get("pause_before"):
            time.sleep(options["pause_before"])
            self.waits.append({"screen": screen, "pause_before_seconds": options["pause_before"]})
        if self.enforce_window and self.window.left() < MIN_LEFT_SECONDS:
            raise TimedOut("window")
        return answer

    def after_accepted(self, screen, options):
        if options.get("pause_after"):
            time.sleep(options["pause_after"])
            self.waits.append({"screen": screen, "pause_after_seconds": options["pause_after"]})
        if options.get("park_after"):
            before = not GO.exists()
            started = time.time()
            while not GO.exists() and time.time() - started < PARK_LIMIT_SECONDS:
                time.sleep(1)
            self.waits.append({"screen": screen, "parked_before_action": before, "released": GO.exists()})

    def authorize_check(self, jar, url):
        """A harness-only authorize GET: what the server gives this jar now. Never a client
        step; its code, if any, is masked in the capture and never redeemed."""
        self.client.action()
        response = self.send("harness-authorize", "GET", url, jar=jar)
        if response.status in REDIRECT_STATUSES and response.location is not None:
            target = urljoin(url, response.location)
            if is_callback(target):
                query = dict(parse_qsl(urlsplit(target).query, keep_blank_values=True))
                result = "code_issued" if "code" in query else "error_callback:" + str(query.get("error"))
            elif urlsplit(target).path.startswith("/if/flow/"):
                result = "new_ceremony"
            else:
                result = "redirect_other"
        else:
            result = ("html" if response.ctype == "text/html" else "other") + ":" + str(response.status)
        return result

    def authorize_url_new(self, prompt=None):
        params = [("client_id", CLIENT_ID), ("redirect_uri", REDIRECT), ("response_type", "code"),
                  ("scope", "openid profile offline_access"), ("state", secrets.token_urlsafe(16)),
                  ("nonce", secrets.token_urlsafe(16)), ("code_challenge", pkce()[1]),
                  ("code_challenge_method", "S256")] + ([("prompt", prompt)] if prompt else [])
        return (self.meta.get("authorization_endpoint") or "") + "?" + urlencode(params)

    def send(self, kind, method, url, **kwargs):
        if kwargs.get("jar") is not None and kwargs["jar"].has("authentik_csrf"):
            self.csrf_header_sent = True
        return self.client.send(kind, method, url, **kwargs)

    def run(self):
        outcome = {"kind": "code"}
        try:
            self.callback = self.drive()
        except Ending as ending:
            outcome = {"kind": ending.kind, "reason": ending.reason}
            self.callback = None
        checks = {}
        try:
            if getattr(self, "authorize_url", None):
                if "authorize_after" in self.harness and outcome["kind"] != "code":
                    checks["authorize_after_same_jar"] = self.authorize_check(self.jar, self.authorize_url)
                if "authorize_replay" in self.harness and outcome["kind"] == "code":
                    checks["authorize_replay_same_jar"] = self.authorize_check(self.jar, self.authorize_url)
                    checks["authorize_replay_fresh_jar"] = self.authorize_check(Jar(), self.authorize_url)
                if "silent_new_request" in self.harness and outcome["kind"] == "code":
                    checks["silent_new_request_no_prompt_same_jar"] = self.authorize_check(
                        self.jar, self.authorize_url_new(prompt=None))
        except Ending as ending:
            checks["harness_check_ended"] = ending.kind + ":" + ending.reason
        self.jar.clear()
        self.records = {
            "outcome": outcome,
            "screens": self.screens,
            "distinct_screens": len({s.split(":")[0] for s in self.screens}),
            "ceremonies": self.ceremonies,
            "posts": self.posts,
            "steps": self.steps,
            "cookies": {"names": self.jar.names_seen, "set_cookie_shapes": self.jar.shapes,
                        "rejected": self.jar.rejected, "max_jar_size": self.jar.max_size,
                        "authentik_csrf_seen": "authentik_csrf" in self.jar.names_seen,
                        "csrf_header_sent": self.csrf_header_sent,
                        "jar_empty_after": not self.jar.cookies},
            "executor_byte_match": self.byte_matches,
            "xak_flow_redirects": self.flow_redirects,
            "cookie_header_by_request": [[k, sent] for k, sent in self.client.cookie_headers_sent],
            "client_window_enforced": self.enforce_window,
            "retry_pause_seconds": self.retry_pause,
            "authorize_extra": sorted(self.authorize_extra),
            "query_dropped": self.query_dropped,
            "second_authorize_mutated": sorted(self.second_authorize_extra),
            "waits": self.waits,
            "harness_checks": checks,
        }
        return self

    def drive(self):
        self.window = Window()
        discovery = self.send("discovery", "GET", ISSUER + ".well-known/openid-configuration", ceremony=False)
        self.step(discovery)
        meta = discovery.data if isinstance(discovery.data, dict) else {}
        self.meta = meta
        authorize_endpoint = meta.get("authorization_endpoint") or ""
        self.records_meta = {"authorization_endpoint_on_issuer_origin": origin_of(authorize_endpoint) == ISSUER_ORIGIN,
                             "token_endpoint_on_issuer_origin": origin_of(meta.get("token_endpoint") or "") == ISSUER_ORIGIN,
                             "issuer_matches": meta.get("issuer") == ISSUER}
        if origin_of(authorize_endpoint) != ISSUER_ORIGIN:
            raise Unsupported("authorization_endpoint_off_issuer_origin")
        self.state = secrets.token_urlsafe(16)
        self.verifier, challenge = pkce()
        params = [("client_id", CLIENT_ID), ("redirect_uri", REDIRECT), ("response_type", "code"),
                  ("scope", "openid profile offline_access"), ("state", self.state),
                  ("nonce", secrets.token_urlsafe(16)), ("code_challenge", challenge),
                  ("code_challenge_method", "S256"), ("prompt", "login")]
        for key, value in self.authorize_extra.items():  # harness variants only
            params = [(k, v) for k, v in params if k != key] + ([(key, value)] if value is not None else [])
        authorize_url = authorize_endpoint + "?" + urlencode(params)
        self.authorize_url = authorize_url
        authorize_pq = path_query(authorize_url)

        first = self.send("authorize", "GET", authorize_url, jar=self.jar)
        executor_url = self.derive(first, authorize_url, authorize_pq)
        executor_pq = path_query(executor_url)

        response = self.send("executor", "GET", executor_url, jar=self.jar)
        first_identification = True
        while True:
            if response.status in REDIRECT_STATUSES:
                # As Alkion: a callback here is refused; otherwise only a 302 back to the
                # same executor URL is followed (any other 3xx or target: unsupported).
                if response.location is not None and is_callback(urljoin(executor_url, response.location)):
                    self.step(response)
                    raise Refused("callback_from_executor")
                same = response.status == 302 and response.location in (executor_pq, executor_url)
                self.byte_matches.append({"step": len(self.client.trace), "status": response.status,
                                          "location_form": (location_shape(response.location, None) or {}).get("form"),
                                          "equals_built_executor_url": same,
                                          "equals_built_path_and_query": response.location == executor_pq})
                self.step(response)
                if not same:
                    raise Unsupported("executor_redirect_elsewhere")
                response = self.send("executor", "GET", executor_url, jar=self.jar)
                continue
            if not isinstance(response.data, dict):
                self.step(response)
                raise Unsupported(f"executor_not_json:{response.status}")
            data = response.data
            component = data.get("component")
            record = self.step(response)
            if component == "xak-flow-redirect":
                to, final = data.get("to"), data.get("final_redirect")
                if isinstance(to, str) and is_callback(urljoin(executor_url, to)):
                    # As Alkion: a callback reached through a flow redirect is refused.
                    raise Refused("callback_in_flow_redirect")
                entry = {"final_redirect": final, "to": location_shape(to, None),
                         "to_equals_executor": to in (executor_pq, executor_url),
                         "to_equals_authorize_path_and_query": to == authorize_pq}
                self.flow_redirects.append(entry)
                record["flow_redirect"] = entry
                if final is False and to in (executor_pq, executor_url):
                    response = self.send("executor", "GET", executor_url, jar=self.jar)
                    continue
                if final is True and to == authorize_pq:
                    break
                raise Unsupported("unexpected_flow_redirect")
            if component in ("ak-stage-access-denied", "ak-stage-flow-error"):
                raise Refused(component.removeprefix("ak-stage-"))
            errors = bool(data.get("response_errors"))
            if component == "ak-stage-identification":
                if not identification_ok(data, first_identification):
                    raise Unsupported("identification_shape")
                first_identification = False
                screen = "credentials"
                _, user, which, options = self.ask(screen, errors)
                if which == "unknown":
                    user = "nat-unknown-" + secrets.token_hex(4)
                password = USERS[user]["password"] if which == "right" else "wrong-" + secrets.token_urlsafe(12)
                body = {"component": component, "uid_field": user, "password": password}
                del password
            elif component == "ak-stage-authenticator-validate":
                if not validate_ok(data):
                    raise Unsupported("validate_shape")
                screen = "code"
                _, user, which, options = self.ask(screen, errors)
                body = {"component": component, "code": totp(user, wrong=which == "wrong")}
            else:
                raise Unsupported("component:" + str(component))
            self.posts += 1
            target = executor_url
            if options.get("drop_query"):  # harness mutation: `query` left off
                self.query_dropped = options["drop_query"]
                target = ISSUER_ORIGIN + EXECUTOR + SLUG_HOLDER["slug"] + "/"
                if options["drop_query"] == "rest":
                    executor_url, executor_pq = target, path_query(target)
            response = self.send("executor", "POST", target, jar=self.jar, body=body)
            body.clear()
            if (options.get("drop_query") == "post" and response.status in REDIRECT_STATUSES
                    and response.location == path_query(target)):
                self.step(response, {"query_dropped_redirect": True})
                response = self.send("executor", "GET", executor_url, jar=self.jar)
            if response.status in REDIRECT_STATUSES:
                self.after_accepted(screen, options)

        second_url = authorize_url
        if self.second_authorize_extra:  # harness mutation: not the request the login was bound to
            pairs = parse_qsl(urlsplit(authorize_url).query, keep_blank_values=True)
            pairs = [(k, self.second_authorize_extra.get(k, v)) for k, v in pairs]
            second_url = authorize_url.split("?", 1)[0] + "?" + urlencode(pairs)
        second = self.send("authorize", "GET", second_url, jar=self.jar)
        self.step(second)
        if second.status not in REDIRECT_STATUSES or second.location is None:
            raise Refused("second_authorize_" + ("html" if second.ctype == "text/html" else str(second.status)))
        callback = urljoin(authorize_url, second.location)
        if not is_callback(callback):
            raise Refused("second_authorize_not_callback")
        query = dict(parse_qsl(urlsplit(callback).query, keep_blank_values=True))
        if "code" not in query:
            raise Refused("error_callback" if "error" in query else "callback_without_code")
        self.callback_record = {"state_matches": query.get("state") == self.state,
                                "iss_present": "iss" in query, "iss_matches_issuer": query.get("iss") == ISSUER,
                                "query_keys": sorted(query)}
        if query.get("state") != self.state:
            raise Refused("callback_state_mismatch")
        return query

    def derive(self, first, authorize_url, authorize_pq):
        """Spec decision 1 step 2: the slug from the first Location, checked in order."""
        # As Alkion: any 3xx to the callback is refused (silent issuance or an error
        # callback); otherwise only a 302 goes on to the checks.
        if first.status in REDIRECT_STATUSES and first.location is not None:
            if is_callback(urljoin(authorize_url, first.location)):
                self.step(first)
                query = dict(parse_qsl(urlsplit(urljoin(authorize_url, first.location)).query, keep_blank_values=True))
                raise Refused("error_callback_on_first_authorize" if "error" in query else "callback_on_first_authorize")
        if first.status != 302 or first.location is None:
            self.step(first)
            html = first.ctype == "text/html" and first.status not in REDIRECT_STATUSES
            raise Unsupported("first_authorize_" + ("html" if html else str(first.status)))
        if any(c in first.location for c in "\\#") or any(ord(c) < 0x20 or ord(c) == 0x7F for c in first.location):
            # As Alkion, before resolving: a backslash or a fragment is never a flow URL.
            # Control characters too: urlsplit would silently drop tab, CR and LF.
            self.step(first)
            raise Unsupported("location_check:path")
        location = urljoin(authorize_url, first.location)  # 1. resolve
        checks = {}
        checks["origin"] = origin_of(location) == ISSUER_ORIGIN  # 2. origin
        parts = urlsplit(location)
        match = SLUG_PATH.fullmatch(parts.path)  # 3. raw path
        checks["path"] = bool(match)
        q = parts.query
        pairs = parse_qsl(q, keep_blank_values=True)
        nexts = [v for k, v in pairs if k == "next"]
        checks["exactly_one_next"] = len(nexts) == 1
        checks["next_equals_authorize"] = nexts == [authorize_pq]
        checks["no_flow_token_or_inspector"] = not any(k in ("flow_token", "inspector") for k, _ in pairs)
        if match:
            SLUG_HOLDER["slug"] = match.group(1)
        self.ceremonies += 1
        self.step(first, {"slug_checks": checks, "slug_is_expected": bool(match) and match.group(1) == EXPECTED_SLUG,
                          "location_is_relative": not urlsplit(first.location).netloc})
        for name in ("origin", "path", "exactly_one_next", "next_equals_authorize", "no_flow_token_or_inspector"):
            if not checks[name]:
                raise Unsupported("location_check:" + name)
        executor_url = ISSUER_ORIGIN + EXECUTOR + match.group(1) + "/?query=" + encode_query_value(q)
        self.encoder_matches_quote_plus = encode_query_value(q) == quote_plus(q)
        return executor_url

    def exchange(self, user):
        """The token POST (no Cookie: no jar is passed), then JWKS and the ID token check."""
        if self.callback is None:
            return {"redeemed": False}
        self.client.action()
        form = lambda: {"grant_type": "authorization_code", "code": self.callback["code"], "redirect_uri": REDIRECT,
                        "client_id": CLIENT_ID, "code_verifier": self.verifier}
        token_url = self.meta.get("token_endpoint") or ""
        body = form()
        response = self.client.send("token", "POST", token_url, body=body, form=True, ceremony=False, keep_body=False)
        body.clear()
        data = response.data if isinstance(response.data, dict) else {}
        result = {"status": response.status, "response_keys": sorted(data),
                  "cookie_header_sent": self.client.cookie_headers_sent[-1][1]}
        if self.code_replay:  # harness: the same code again, single use at the token endpoint
            body = form()
            again = self.client.send("token-replay", "POST", token_url, body=body, form=True, ceremony=False,
                                     keep_body=False)
            body.clear()
            again_data = again.data if isinstance(again.data, dict) else {}
            result["code_replay"] = {"status": again.status, "response_keys": sorted(again_data),
                                     "tokens_issued": any(k in again_data for k in ("access_token", "id_token"))}
            again_data.clear()
        self.callback = None
        if response.status != 200 or "id_token" not in data:
            result["redeemed"] = False
            return result
        import jwt  # provided by the Authentik image
        jwks = self.client.send("jwks", "GET", self.meta.get("jwks_uri") or "", ceremony=False)
        try:
            header = jwt.get_unverified_header(data["id_token"])
            key = next(k for k in jwks.data["keys"] if k.get("kid") == header.get("kid"))
            claims = jwt.decode(data["id_token"], jwt.PyJWK(key).key, algorithms=["RS256"], audience=CLIENT_ID,
                                issuer=ISSUER)
        except Exception as exc:  # the class only, never the token
            result.update({"redeemed": True, "signature_verified": False, "verify_error": type(exc).__name__})
            return result
        finally:
            data.clear()
        factor = claims.get("hub_factor_time")
        result.update({"redeemed": True, "signature_verified": True, "claim_names": sorted(claims),
                       "hub_policy": claims.get("hub_authentication_policy") == "animus-password-totp-mechanism-v2",
                       "factor_before_auth_time": type(factor) is int and factor <= claims.get("auth_time", 0),
                       "subject_is_connecting_user": claims.get("preferred_username") == user})
        return result


def run_set(label, user, answers, **kwargs):
    SLUG_HOLDER.clear()
    ceremony = Ceremony(label, [(a[0], user, a[1], a[2] if len(a) > 2 else {}) for a in answers], **kwargs)
    ceremony.run()
    token = ceremony.exchange(user)
    records = dict(ceremony.records)
    records["discovery"] = getattr(ceremony, "records_meta", None)
    records["encoder_matches_quote_plus"] = getattr(ceremony, "encoder_matches_quote_plus", None)
    records["callback"] = getattr(ceremony, "callback_record", None)
    records["token"] = token
    records["trace"] = ceremony.client.trace
    # None when the run saw no executor 302 to compare (a rejected first answer, a Prompt).
    records["byte_match"] = (all(m["equals_built_path_and_query"] for m in ceremony.byte_matches)
                             if ceremony.byte_matches else None)
    return {"records": records, "capture": ceremony.client.capture}


RIGHT_CREDENTIALS = ("credentials", "right")
RIGHT_CODE = ("code", "right")
AFTER = ("authorize_after",)  # every refusal: does the same jar get a code afterwards?
OVER = 305  # the server's 300 s limit, by waiting (the harness's time approach)


def slow(label, user, answers):
    """Alkion ends these itself first ("timed out", nothing sent); the client window is
    off here only so the late answer reaches the server and its reply is captured."""
    return run_set(label, user, answers, enforce_window=False, harness=AFTER)


SETS = {
    # T1 captures (fixtures in Alkion come from these shapes).
    "happy": lambda: run_set("happy", "nat-happy", [RIGHT_CREDENTIALS, RIGHT_CODE]),
    "wrong-password": lambda: run_set("wrong-password", "nat-retry-pw",
                                      [("credentials", "wrong"), RIGHT_CREDENTIALS, RIGHT_CODE]),
    "wrong-code": lambda: run_set("wrong-code", "nat-retry-code",
                                  [RIGHT_CREDENTIALS, ("code", "wrong"), RIGHT_CODE]),
    "notice-outside-group": lambda: run_set("notice-outside-group", "nat-nogroup", [RIGHT_CREDENTIALS, RIGHT_CODE],
                                            harness=AFTER),
    "notice-over-300s": lambda: slow("notice-over-300s", "nat-slow",
                                     [RIGHT_CREDENTIALS, ("code", "right", {"pause_before": OVER})]),
    "no-device": lambda: run_set("no-device", "nat-nodevice", [RIGHT_CREDENTIALS], harness=AFTER),
    "inactive": lambda: run_set("inactive", "nat-inactive", [RIGHT_CREDENTIALS], harness=AFTER),
    "rollback": lambda: run_set("rollback", "nat-rollback", [RIGHT_CREDENTIALS, RIGHT_CODE]),
    "reforward": lambda: run_set("reforward", "nat-reforward", [RIGHT_CREDENTIALS, RIGHT_CODE]),
    # The guess limit: ten wrong passwords, then the right one is refused with the notice.
    "eleventh-try": lambda: run_set("eleventh-try", "nat-limit", [("credentials", "wrong")] * 10 + [RIGHT_CREDENTIALS],
                                    harness=AFTER),
    # T4: the rest of N4.
    "unknown-user": lambda: run_set("unknown-user", "nat-unknown", [("credentials", "unknown")], harness=AFTER),
    "superuser": lambda: run_set("superuser", "nat-admin", [RIGHT_CREDENTIALS, RIGHT_CODE], harness=AFTER),
    "deactivated-after-password": lambda: run_set(
        "deactivated-after-password", "nat-deact-pw",
        [("credentials", "right", {"park_after": True}), RIGHT_CODE], harness=AFTER),
    "deactivated-after-code": lambda: run_set(
        "deactivated-after-code", "nat-deact-code",
        [RIGHT_CREDENTIALS, ("code", "right", {"park_after": True})], harness=AFTER),
    "over-300s-after-code": lambda: slow("over-300s-after-code", "nat-slow-code",
                                         [RIGHT_CREDENTIALS, ("code", "right", {"pause_after": OVER})]),
    "over-300s-on-screen-1": lambda: slow("over-300s-on-screen-1", "nat-slow-page",
                                          [("credentials", "right", {"pause_before": OVER}), RIGHT_CODE]),
    # `query` left off the code POST. As the client: the server's 302 then points at the
    # query-less URL, which fails the same-URL check, so the ceremony ends there.
    "query-dropped-code-post": lambda: run_set(
        "query-dropped-code-post", "nat-query-c",
        [RIGHT_CREDENTIALS, ("code", "right", {"drop_query": "post-strict"})], harness=AFTER),
    # Server fact: the harness puts `query` back on the next GET; the executor stores it
    # again on every request, so the login request is bound again.
    "query-dropped-code-post-restored": lambda: run_set(
        "query-dropped-code-post-restored", "nat-query-a",
        [RIGHT_CREDENTIALS, ("code", "right", {"drop_query": "post"})], harness=AFTER + ("authorize_replay",)),
    # `query` left off from the code POST on: the login is not bound to the request.
    "query-dropped-from-code-post": lambda: run_set(
        "query-dropped-from-code-post", "nat-query-b",
        [RIGHT_CREDENTIALS, ("code", "right", {"drop_query": "rest"})], harness=AFTER),
    # The second authorize changed. The login proof binds client_id, redirect_uri,
    # code_challenge and code_challenge_method (blueprint alkion-lan.yaml:715, the login
    # gate's label, and :401, the application policy), not `state`: another `state` still
    # gets the (PKCE-bound) code, and the client refuses the callback on its own state
    # check. Another code_challenge is not the bound request: the server answers with a
    # 302 into a new ceremony, which the client refuses (second_authorize_not_callback).
    "second-authorize-mutated-state": lambda: run_set(
        "second-authorize-mutated-state", "nat-mutated", [RIGHT_CREDENTIALS, RIGHT_CODE],
        second_authorize_extra={"state": secrets.token_urlsafe(16)}, harness=AFTER),
    "second-authorize-mutated-challenge": lambda: run_set(
        "second-authorize-mutated-challenge", "nat-mutated-b", [RIGHT_CREDENTIALS, RIGHT_CODE],
        second_authorize_extra={"code_challenge": pkce()[1]}, harness=AFTER),
    "replays": lambda: run_set("replays", "nat-replay", [RIGHT_CREDENTIALS, RIGHT_CODE], code_replay=True,
                               harness=("authorize_replay", "silent_new_request")),
    # First-authorize variants the server can be asked for: what reaches the client.
    **{"first-authorize-" + name: (lambda name=name, extra=extra: run_set(
        "first-authorize-" + name, "nat-happy", [], authorize_extra=extra)) for name, extra in {
        "prompt-none": {"prompt": "none"},
        "no-prompt": {"prompt": None},
        "response-type-token": {"response_type": "token"},
        "scope-without-openid": {"scope": "profile"},
        "plain-pkce": {"code_challenge_method": "plain"},
        "response-mode-fragment": {"response_mode": "fragment"},
        "unregistered-redirect": {"redirect_uri": REDIRECT + "/"},
    }.items()},
}

if __name__ == "__main__":
    results = {}
    for name in sys.argv[1:]:
        try:
            results[name] = SETS[name]()
        except Exception as exc:  # report the class only; never request data
            results[name] = {"harness_error": type(exc).__name__}
    print("T4NATIVE " + json.dumps(results, sort_keys=True))
