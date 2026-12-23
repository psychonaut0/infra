"""Synthetic browser actor for the isolated P1 sign-in redesign qualification.

Runs inside the harness network only (http://auth-server:9000 with Host auth.lan).
It drives the flow executor API the way the web UI does, never auto-follows,
and reports only structural facts: components seen, page counts, outcome
classes and booleans. It never prints passwords, TOTP codes, cookies, codes or
tokens. Usage: python -I actor.py SET [SET ...]; sets are listed in SCENARIOS.
"""
import base64
import hashlib
import hmac
import http.client
import http.cookiejar
import json
import secrets
import struct
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request

HOST = "auth.lan"
ORIGIN = "http://" + HOST
EXECUTOR = "/api/v3/flows/executor/"
NATIVE = "dev.animusstudio.alkion.dev:/oauth2redirect"
LOOPBACK = "http://127.0.0.1:43819/callback"
ACCOUNT = "https://hub.example.org/account/callback"
STATE = Path("/state/users.json")
USERS = json.loads(STATE.read_text()) if STATE.exists() else {}
INTERACTIVE = {"ak-stage-prompt", "ak-stage-identification", "ak-stage-password",
               "ak-stage-authenticator-validate", "ak-stage-consent", "ak-stage-user-login"}
# Another actor process may have used any step up to now+1 for the same user, and a
# TOTP step is single-use: start every user's counter there.
USED_STEPS = {name: int(time.time()) // 30 + 1 for name in USERS}
NOTICES = {"Sign-in couldn't be completed. Go back to Alkion and tap Connect again.": "before-public-access",
           "Sign-in couldn't be completed. Go back to where you started and try again. "
           "After several tries, wait 15 minutes first.": "current"}
GO = Path("/signal/go")


def hotp(key, step, digits=6):
    """RFC 4226/6238 (SHA-1) code for one time step."""
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return (int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 10 ** digits


def totp(name, wrong=False):
    """Code for the first unused past or current step (future steps are refused)."""
    key = bytes.fromhex(USERS[name]["totp_key"])
    while True:
        now = int(time.time()) // 30
        step = next((s for s in (now - 1, now) if s > USED_STEPS.get(name, 0)), None)
        if step is not None:
            break
        time.sleep(1)
    USED_STEPS[name] = step
    code = hotp(key, step)
    return str((code + 1) % 1000000 if wrong else code).zfill(6)


def own_network():
    """A made-up client address in a /64 nobody else has."""
    return "2001:db8:%x:%x::1" % (secrets.randbelow(0x8000), secrets.randbelow(0x10000))


class Browser:
    """One cookie jar = one browser profile (Custom Tab), at one client address.

    The address is sent as X-Forwarded-For, which Authentik accepts from the harness network
    like it does from the ingress. By default each profile has a /64 of its own, so only the
    scenarios about the guess limit share its slots. `address=False` sends no header."""

    def __init__(self, address=None):
        self.jar = http.cookiejar.CookieJar()
        self.fixed = address
        self.address = own_network() if address is None else address

    def clear(self):
        self.jar.clear()
        if self.fixed is None:
            self.address = own_network()

    def snapshot(self):
        return list(self.jar)

    def restore(self, cookies):
        self.jar.clear()
        for cookie in cookies:
            self.jar.set_cookie(cookie)

    def request(self, method, path, body=None, form=False, extra=None):
        encoded = None if body is None else (urlencode(body).encode() if form else json.dumps(body).encode())
        canonical = Request(ORIGIN + path, data=encoded, method=method)
        self.jar.add_cookie_header(canonical)
        headers = dict(canonical.header_items())
        headers.update({"Host": HOST, "Accept": "application/json", "Accept-Encoding": "identity",
                        "Origin": ORIGIN, "Referer": ORIGIN + "/", "Connection": "close"})
        if self.address is not False:
            headers["X-Forwarded-For"] = self.address
        if encoded is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        csrf = next((c.value for c in self.jar if c.name == "authentik_csrf"), None)
        if csrf:
            headers["X-Authentik-CSRF"] = csrf
        headers.update(extra or {})
        conn = http.client.HTTPConnection("auth-server", 9000, timeout=30)
        try:
            conn.request(method, path, body=encoded, headers=headers)
            response = conn.getresponse()
            self.jar.extract_cookies(response, canonical)
            self.headers = response.getheaders()
            raw = response.read(4 * 1048576)
            ctype = (response.getheader("Content-Type") or "").split(";", 1)[0].strip()
            try:
                data = json.loads(raw) if ctype == "application/json" else None
            except ValueError:
                data = None
            return response.status, response.getheader("Location"), ctype, data, raw
        finally:
            conn.close()


def pkce():
    verifier = secrets.token_urlsafe(48)[:64]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_path(state, challenge, prompt=None, client_id="alkion-lan", redirect=NATIVE, method="S256",
                   omit_challenge=False, extra=None):
    query = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
             "scope": "openid profile offline_access", "state": state, "nonce": secrets.token_urlsafe(16)}
    if not omit_challenge:
        query.update(code_challenge=challenge, code_challenge_method=method)
    if prompt:
        query["prompt"] = prompt
    query.update(extra or {})
    return "/application/o/authorize/?" + urlencode(query, quote_via=quote)


def classify_html(raw):
    if b"Redirect URI Error" in raw:
        return "redirect_uri_error"
    if b"Request has been denied." in raw or b"Permission denied" in raw:
        return "access_denied_page"
    return "html_other"



class Run:
    """One Connect (or direct login) through the executor, with page accounting.

    A page is one interactive challenge the user must answer (User Login without
    remember-me never renders one and is not counted). `hook(run, when, tag)` is called
    "before" answering and "after" a page was accepted, before its redirect is followed.
    """

    def __init__(self, browser, credentials, hook=None, totp_wrong=False, max_pages=12, max_ceremonies=None,
                 burst=0, final_post=False):
        self.browser = browser
        self.credentials = list(credentials)
        self.hook = hook
        self.totp_wrong = totp_wrong
        self.max_pages = max_pages
        self.max_ceremonies = max_ceremonies
        self.burst = burst
        self.burst_result = None
        self.final_post = final_post
        self.post_result = None
        self.pages = []
        self.outcome = None
        self.callback = None
        self.ceremony_user = None
        self.ceremonies = 0
        self.executions = []
        self.deny_message = None

    def tag(self, slug, component, challenge):
        if component == "ak-stage-identification":
            return slug + ":" + ("identification+password" if challenge.get("password_fields") else "identification")
        return slug + ":" + component.removeprefix("ak-stage-")

    def answer(self, slug, component, challenge):
        body = {"component": component}
        if component == "ak-stage-prompt":
            for field in challenge.get("fields", []):
                if field.get("type") == "checkbox":
                    body[field["field_key"]] = True
            return body
        if component == "ak-stage-identification":
            if self.ceremony_user is None:
                self.ceremony_user = self.credentials.pop(0) if len(self.credentials) > 1 else self.credentials[0]
            body["uid_field"] = self.ceremony_user
            if challenge.get("password_fields"):
                body["password"] = USERS[self.ceremony_user]["password"]
            return body
        if component == "ak-stage-password":
            body["password"] = USERS[self.ceremony_user]["password"]
            return body
        if component == "ak-stage-authenticator-validate":
            user = self.ceremony_user or self.credentials[0]
            if not USERS[user]["totp_key"]:
                return None
            body["code"] = totp(user, wrong=self.totp_wrong)
            return body
        if component == "ak-stage-consent":
            body["token"] = challenge["token"]
            return body
        if component == "ak-stage-user-login":
            body["remember_me"] = False
            return body
        return None

    def location(self, target):
        if target.startswith(("dev.animusstudio.alkion.dev:", LOOPBACK, ACCOUNT)):
            query = parse_qs(urlsplit(target).query)
            self.callback = {"code": query.get("code", [None])[0], "error": query.get("error", [None])[0],
                             "state": query.get("state", [None])[0]}
            self.outcome = "code" if self.callback["code"] else "oauth_error:" + str(self.callback["error"])
            return None
        parts = urlsplit(target)
        if parts.netloc not in ("", HOST):
            self.outcome = "external_redirect"
            return None
        if parts.path.startswith("/if/flow/"):
            slug = parts.path.removeprefix("/if/flow/").strip("/")
            self.executions.append(slug)
            if slug == "animus-lan-normal":
                self.ceremonies += 1
                self.ceremony_user = None
                if self.max_ceremonies is not None and self.ceremonies > self.max_ceremonies:
                    self.outcome = "another_ceremony"
                    return None
            return EXECUTOR + slug + "/?" + urlencode({"query": parts.query})
        if parts.path.startswith(EXECUTOR) or parts.path == "/application/o/authorize/":
            return parts.path + ("?" + parts.query if parts.query else "")
        self.outcome = "terminal_ui:" + parts.path
        return None

    def drive(self, path):
        hops = 0
        while path and hops < 200:
            hops += 1
            if path.startswith("/application/o/authorize/") and self.burst and self.ceremonies:
                return self.fire_burst(path)
            if path.startswith("/application/o/authorize/") and self.final_post and self.ceremonies:
                # Non-GET: the request a qualified login returns to, as a POST; then the GET.
                status, location, ctype, _, raw = self.browser.request("POST", path, {}, form=True)
                self.post_result = self.classify_authorize(status, location, ctype, raw)
                self.final_post = False
            status, location, ctype, data, raw = self.browser.request("GET", path)
            if path.startswith("/application/o/authorize/"):
                if status in (301, 302, 303) and location:
                    path = self.location(location)
                    continue
                self.outcome = (classify_html(raw) + f":{status}") if ctype == "text/html" else f"authorize_status:{status}"
                return self
            path = self.executor(path, status, location, data)
        if path:
            self.outcome = "hop_limit"
        return self

    def classify_authorize(self, status, location, ctype, raw):
        if status in (301, 302, 303) and location:
            if location.startswith((NATIVE, LOOPBACK, ACCOUNT)):
                return "code" if parse_qs(urlsplit(location).query).get("code") else "oauth_error"
            return "redirect:" + urlsplit(location).path
        return (classify_html(raw) + f":{status}") if ctype == "text/html" else f"authorize_status:{status}"

    def fire_burst(self, path):
        """The request a qualified login returns to, sent `burst` times at once with the same
        session; then once more. Single use (B4): exactly one may carry a code."""
        barrier = threading.Barrier(self.burst)
        results = [None] * self.burst
        winner = []

        def one(index):
            barrier.wait()
            status, location, ctype, _, raw = self.browser.request("GET", path)
            results[index] = self.classify_authorize(status, location, ctype, raw)
            if results[index] == "code":
                winner.append(location)
        threads = [threading.Thread(target=one, args=(i,)) for i in range(self.burst)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        status, location, ctype, _, raw = self.browser.request("GET", path)
        self.burst_result = {"parallel": self.burst, "codes": results.count("code"),
                             "outcomes": sorted(set(results)), "afterwards": self.classify_authorize(status, location, ctype, raw)}
        if winner:
            self.location(winner[0])
        else:
            self.outcome = "burst_without_code"
        return None

    def executor(self, path, status, location, data):
        slug = urlsplit(path).path.removeprefix(EXECUTOR).strip("/")
        while True:
            if status in (301, 302, 303) and location:
                return self.location(location)
            if not isinstance(data, dict):
                self.outcome = f"executor_status:{status}"
                return None
            component = data.get("component")
            if component == "xak-flow-redirect":
                return self.location(data.get("to", ""))
            if component in ("ak-stage-access-denied", "ak-stage-flow-error"):
                self.outcome = component.removeprefix("ak-stage-")
                self.deny_message = NOTICES.get(data.get("error_message"), "other")
                return None
            if component not in INTERACTIVE:
                self.outcome = "unexpected:" + str(component)
                return None
            tag = self.tag(slug, component, data)
            if component != "ak-stage-user-login":
                self.pages.append(tag)
            if len(self.pages) > self.max_pages:
                self.outcome = "page_limit"
                return None
            if self.hook:
                self.hook(self, "before", tag)
            body = self.answer(slug, component, data)
            if body is None:
                self.outcome = "stopped:" + tag
                return None
            status, location, _, data, _ = self.browser.request("POST", path, body)
            if status == 200 and isinstance(data, dict) and data.get("component") == component:
                self.outcome = "rejected:" + tag
                return None
            if self.hook:
                self.hook(self, "after", tag)


def connect(browser, users, prompt=None, path=None, **kwargs):
    state = secrets.token_urlsafe(16)
    verifier, challenge = pkce()
    keys = ("client_id", "redirect", "method", "omit_challenge", "extra")
    extra = {k: kwargs.pop(k) for k in keys if k in kwargs}
    run = Run(browser, users, **kwargs)
    run.path = path or authorize_path(state, challenge, prompt=prompt, **extra)
    run.drive(run.path)
    run.verifier = verifier
    run.state = state
    run.redirect = extra.get("redirect", NATIVE)
    return run


def direct_login(browser, users, flow="animus-lan-normal", query="", **kwargs):
    run = Run(browser, users, **kwargs)
    run.drive(EXECUTOR + flow + "/?" + urlencode({"query": query}))
    return run


def session_user(browser):
    """Username of the browser's authenticated Authentik session, or None."""
    status, _, _, data, _ = browser.request("GET", "/api/v3/core/users/me/")
    if status == 200 and isinstance(data, dict):
        return (data.get("user") or {}).get("username")
    return None


def verify_id_token(browser, token):
    import jwt  # provided by the Authentik image
    _, _, _, jwks, _ = browser.request("GET", "/application/o/alkion-lan/jwks/")
    header = jwt.get_unverified_header(token)
    key = next(k for k in jwks["keys"] if k.get("kid") == header.get("kid"))
    return jwt.decode(token, jwt.PyJWK(key).key, algorithms=["RS256"], audience="alkion-lan",
                      issuer=ORIGIN + "/application/o/alkion-lan/")


def token_request(browser, body):
    status, _, _, data, _ = browser.request("POST", "/application/o/token/", body, form=True)
    return status, data if isinstance(data, dict) else {}


def redeem(browser, run, expected=None, refresh=0):
    """Token exchange (and `refresh` real refresh exchanges); report only booleans and claim
    names about the signed ID tokens, never a value."""
    if run.outcome != "code" or run.callback.get("state") != run.state:
        return {"redeemed": False}
    status, data = token_request(browser, {
        "grant_type": "authorization_code", "code": run.callback["code"], "redirect_uri": run.redirect,
        "client_id": "alkion-lan", "code_verifier": run.verifier})
    if status != 200 or "id_token" not in data:
        return {"redeemed": False, "token_status": status}
    claims = verify_id_token(browser, data["id_token"])
    factor = claims.get("hub_factor_time")
    result = {"redeemed": True, "signature_verified": True,
              "hub_policy": claims.get("hub_authentication_policy") == "animus-password-totp-mechanism-v2",
              "factor_time_int": type(factor) is int,
              "factor_before_auth_time": type(factor) is int and factor <= claims.get("auth_time", 0),
              "refresh_token": "refresh_token" in data,
              "subject_is_connecting_user": expected is not None and claims.get("preferred_username") == expected,
              "claim_names": sorted(claims)}
    # The same code again: single use at the token endpoint too.
    again, _ = token_request(browser, {
        "grant_type": "authorization_code", "code": run.callback["code"], "redirect_uri": run.redirect,
        "client_id": "alkion-lan", "code_verifier": run.verifier})
    result["code_reuse_refused"] = again != 200
    refresh_token = data.get("refresh_token")
    exchanges = []
    for _ in range(refresh):
        status, fresh = token_request(browser, {"grant_type": "refresh_token", "refresh_token": refresh_token,
                                                "client_id": "alkion-lan"})
        if status != 200 or "id_token" not in fresh:
            exchanges.append({"refreshed": False, "status": status})
            break
        renewed = verify_id_token(browser, fresh["id_token"])
        exchanges.append({"refreshed": True, "signature_verified": True,
                          "claim_names_only_in_original": sorted(set(claims) - set(renewed)),
                          "claim_names_only_in_refreshed": sorted(set(renewed) - set(claims)),
                          **{"same_" + name: renewed.get(name) == claims.get(name)
                             for name in ("sub", "hub_authentication_policy", "hub_factor_time", "auth_time")},
                          "factor_before_auth_time": type(renewed.get("hub_factor_time")) is int
                          and renewed["hub_factor_time"] <= renewed.get("auth_time", 0),
                          "new_refresh_token": fresh.get("refresh_token") not in (None, refresh_token)})
        refresh_token = fresh.get("refresh_token") or refresh_token
    if refresh:
        result["refresh_exchanges"] = exchanges
    return result


def summary(run, redeem_result=None, browser=None):
    result = {"outcome": run.outcome, "pages": len(run.pages), "sequence": run.pages,
              "normal_ceremonies": run.ceremonies, "executions": run.executions}
    if run.burst_result is not None:
        result["burst"] = run.burst_result
    if run.post_result is not None:
        result["post_before_get"] = run.post_result
    if run.deny_message is not None:
        result["deny_notice_text"] = run.deny_message
    if redeem_result is not None:
        result["token"] = redeem_result
    if browser is not None:
        result["session_user"] = session_user(browser)
    return result


def ok_connect(browser, users, prompt="login", refresh=0, **kwargs):
    run = connect(browser, users, prompt=prompt, **kwargs)
    result = summary(run, redeem(browser, run, users[-1], refresh=refresh), browser)
    result["_path"] = run.path
    return result


def strip(result):
    return {k: v for k, v in result.items() if not k.startswith("_")}


def denied(browser, users, prompt="login", **kwargs):
    return summary(connect(browser, users, prompt=prompt, **kwargs), browser=browser)


def wait_for_stale(seconds=305):
    time.sleep(seconds)


def scenario_deployed():
    """Deployed blueprint before the forward apply: reference page counts."""
    b = Browser()
    out = {"deployed_no_session_first": strip(ok_connect(b, ["t4-owner"]))}
    b.clear()
    out["deployed_no_session_again"] = strip(ok_connect(b, ["t4-owner"]))
    return out


def scenario_main():
    out = {}
    b = Browser()
    out["no_session_first_connect"] = strip(ok_connect(b, ["t4-owner"]))
    b.clear()
    out["no_session_again"] = strip(ok_connect(b, ["t4-owner"]))
    out["same_user_live_session"] = strip(ok_connect(b, ["t4-owner"]))
    out["same_user_live_session_again"] = strip(ok_connect(b, ["t4-owner"]))
    b.clear()
    out["other_user_first"] = strip(ok_connect(b, ["t4-other"]))
    out["other_user_live_then_owner"] = strip(ok_connect(b, ["t4-owner"]))
    b.clear()
    out["no_prompt_no_session"] = strip(ok_connect(b, ["t4-owner"], prompt=None))
    # Silent authorization: a fresh (<300 s) qualified session, a NEW request.
    out["silent_new_request_no_prompt"] = denied(b, ["t4-owner"], prompt=None, max_pages=0)
    out["new_request_prompt_login_needs_ceremony"] = denied(b, ["t4-owner"], max_pages=0)
    # Exact replay of an already fulfilled request (same PKCE challenge) within 300 s.
    b.clear()
    first = ok_connect(b, ["t4-owner"])
    out["replay_source"] = strip(first)
    out["replay_same_request_prompt_login"] = summary(connect(b, ["t4-owner"], path=first["_path"], max_pages=0), browser=b)
    b.clear()
    first = ok_connect(b, ["t4-owner"], prompt=None)
    out["replay_source_no_prompt"] = strip(first)
    out["replay_same_request_no_prompt"] = summary(connect(b, ["t4-owner"], path=first["_path"], max_pages=0), browser=b)
    # prompt=none, prompt=consent and executor-only response modes.
    b.clear()
    out["prompt_none_no_session"] = denied(b, ["t4-owner"], prompt="none", max_pages=0)
    ok_connect(b, ["t4-owner"])
    for label, kwargs in {
        "prompt_none_live": {"prompt": "none"},
        "prompt_consent_live": {"prompt": "consent"},
        "prompt_login_consent_live": {"prompt": "login consent"},
        "prompt_none_login_live": {"prompt": "none login"},
        "response_mode_form_post_live": {"extra": {"response_mode": "form_post"}},
        "response_mode_fragment_live": {"extra": {"response_mode": "fragment"}},
    }.items():
        kwargs.setdefault("prompt", "login")
        out[label] = denied(b, ["t4-owner"], max_pages=0, **kwargs)
    # The same refused options on the request that STARTED the ceremony, so the login is
    # bound to exactly this request: still no code after a full, valid ceremony.
    for label, kwargs in {
        "bound_prompt_consent": {"prompt": "consent"},
        "bound_prompt_login_consent": {"prompt": "login consent"},
        "bound_response_mode_form_post": {"extra": {"response_mode": "form_post"}},
        "bound_response_mode_fragment": {"extra": {"response_mode": "fragment"}},
        "bound_request_object": {"extra": {"request": "eyJhbGciOiJub25lIn0.e30."}},
        "bound_request_uri": {"extra": {"request_uri": "urn:ietf:params:oauth:request_uri:p1g"}},
    }.items():
        kwargs.setdefault("prompt", "login")
        b.clear()
        out[label] = denied(b, ["t4-other"], max_pages=2, max_ceremonies=1, **kwargs)
    # Non-GET: a POST of the bound request is refused; the GET after it still works.
    b.clear()
    out["bound_post_then_get"] = strip(ok_connect(b, ["t4-other"], final_post=True))
    return out


def scenario_negatives():
    out = {}
    b = Browser()
    for name in ("t4-notp", "t4-nogroup", "t4-inactive", "t4-admin"):
        b.clear()
        out[name] = denied(b, [name])
    b.clear()
    out["wrong_totp"] = denied(b, ["t4-owner"], totp_wrong=True)
    for label, kwargs in {
        "other_client": {"client_id": "other-client"},
        "unregistered_redirect": {"redirect": "dev.animusstudio.alkion.dev:/oauth2redirect/"},
        "near_miss_loopback": {"redirect": "http://localhost:43819/callback"},
        "plain_pkce": {"method": "plain"},
        "missing_pkce": {"omit_challenge": True},
    }.items():
        for prompt in ("login", None):
            b.clear()
            ok_connect(b, ["t4-owner"])  # live qualified session: only the request is wrong
            out[f"{label}_prompt_{prompt}"] = denied(b, ["t4-owner"], prompt=prompt, max_pages=4, **kwargs)
    b.clear()
    out["loopback_callback"] = strip(ok_connect(b, ["t4-owner"], redirect=LOOPBACK))
    # Another flow's login event.
    b.clear()
    out["default_flow_login"] = summary(direct_login(b, ["t4-owner"], flow="default-authentication-flow"), browser=b)
    out["after_other_flow_event_no_prompt"] = denied(b, ["t4-owner"], prompt=None, max_pages=0)
    out["after_other_flow_event_prompt_login"] = strip(ok_connect(b, ["t4-owner"]))
    # Direct normal-flow login (no authorize request): marker has no request label.
    b.clear()
    out["direct_normal_login"] = summary(direct_login(b, ["t4-owner"]), browser=b)
    out["after_direct_normal_login_no_prompt"] = denied(b, ["t4-owner"], prompt=None, max_pages=0)
    # Ineligible live sessions with prompt=login: re-authentication, then denial.
    for name in ("t4-nogroup", "t4-admin"):
        b.clear()
        out[name + "_session_then_prompt_login"] = {
            "direct": summary(direct_login(b, [name], flow="default-authentication-flow"), browser=b),
            "connect": denied(b, [name])}
    # Replay: park the cookies after TOTP was accepted (before the login gate), finish,
    # then replay the parked cookies.
    b.clear()
    parked = {}

    def park(run, when, tag):
        if when == "after" and tag.endswith("authenticator-validate") and "cookies" not in parked:
            parked["cookies"] = b.snapshot()
    first = connect(b, ["p1r-replay"], hook=park)
    out["replay_parked_source"] = summary(first, redeem(b, first, "p1r-replay"), b)
    b.restore(parked["cookies"])
    out["replay_parked_session"] = summary(connect(b, ["p1r-replay"], max_pages=0), browser=b)
    return out


def scenario_forged():
    """Restored plan contexts from forged FlowTokens (created by `seed forge:*`)."""
    out = {}
    for variant in ("login", "full"):
        b = Browser()
        key = Path("/state/forged-" + variant).read_text().strip()
        run = direct_login(b, ["p1r-forge"], query=urlencode({"flow_token": key}))
        out["restored_plan_" + variant] = summary(run, browser=b)
        out["restored_plan_" + variant + "_then_connect_no_prompt"] = denied(b, ["p1r-forge"], prompt=None, max_pages=0)
    return out


def pause_on(tag_suffix, when):
    def hook(run, now, tag):
        if now == when and tag.endswith(tag_suffix) and not getattr(run, "paused", False):
            run.paused = True
            time.sleep(305)
    return hook


def scenario_slow_password():
    """Password accepted, then more than 300 s before the TOTP answer."""
    b = Browser()
    return {"pause_after_password": denied(b, ["t4-slow-a"], hook=pause_on("authenticator-validate", "before"))}


def scenario_slow_after_totp():
    """Both factors accepted, then more than 300 s before the login gate runs."""
    b = Browser()
    return {"pause_after_totp": denied(b, ["p1r-slow-d"], hook=pause_on("authenticator-validate", "after"))}


def scenario_slow_on_page():
    """More than 300 s on the username+password page before submitting it."""
    b = Browser()
    return {"pause_on_password_page": denied(b, ["p1r-slow-e"], hook=pause_on("identification+password", "before"))}


def scenario_slow_stale():
    b = Browser()
    out = {"login": strip(ok_connect(b, ["t4-slow-b"]))}
    wait_for_stale()
    out["stale_no_prompt"] = denied(b, ["t4-slow-b"], prompt=None, max_pages=0)
    out["stale_prompt_login"] = strip(ok_connect(b, ["t4-slow-b"]))
    return out


def scenario_slow_other_stale():
    b = Browser()
    out = {"other_login": strip(ok_connect(b, ["t4-slow-c-other"]))}
    wait_for_stale()
    out["owner_prompt_login_over_stale_other"] = strip(ok_connect(b, ["t4-slow-c"]))
    return out


def account_connects():
    """The website's return address, near misses of it, and the app's own address."""
    out = {}
    b = Browser()
    for label, redirect in {
        "account": ACCOUNT, "account_trailing_slash": ACCOUNT + "/", "account_query": ACCOUNT + "?x=1",
        "account_other_port": "https://hub.example.org:8443/account/callback",
        "account_other_host": "https://other.example.org/account/callback",
        "account_plain_http": "http://hub.example.org/account/callback", "app": NATIVE,
    }.items():
        b.clear()
        out[label] = strip(ok_connect(b, ["pa-account"], redirect=redirect, max_pages=4, max_ceremonies=1))
    return out


PASSWORD_PAGE = EXECUTOR + "animus-lan-normal/?query="


def try_password(browser, user, right=False, name=None, extra=None):
    """One sent username+password form, also as the very first request of a session."""
    status, location, _, data, _ = browser.request("POST", PASSWORD_PAGE, {
        "component": "ak-stage-identification", "uid_field": name or user,
        "password": USERS[user]["password"] if right else secrets.token_urlsafe(12)}, extra=extra)
    if status == 302 and (location or "").startswith(EXECUTOR):  # accepted: the next page
        status, _, _, data, _ = browser.request("GET", location)
    component = data.get("component") if isinstance(data, dict) else None
    if component == "ak-stage-identification":
        return "wrong_password" if data.get("response_errors") else "page_again"
    if component == "ak-stage-access-denied":
        return "refused:" + NOTICES.get(data.get("error_message"), "other")
    if component == "ak-stage-authenticator-validate":
        return "code_page"
    return f"other:{status}:{component}"


def count(values):
    return {value: values.count(value) for value in sorted(set(values))}


def at_once(browsers, user, right=False):
    """One try per given browser, all sent at the same moment."""
    barrier = threading.Barrier(len(browsers))
    results = [None] * len(browsers)

    def one(index):
        barrier.wait()
        results[index] = try_password(browsers[index], user, right)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(len(browsers))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return count(results)


def scenario_limit():
    """Ten sent forms per connection in 15 minutes. `seed failed-logins` then says how many
    passwords Authentik really looked at, per made-up user."""
    out = {}
    b = Browser()
    b.request("GET", PASSWORD_PAGE)
    out["30_at_once_one_session"] = at_once([b] * 30, "pa-limit-session")
    shared = own_network()
    out["30_at_once_new_sessions"] = at_once([Browser(shared) for _ in range(30)], "pa-limit-new")
    shared = own_network()
    out["30_at_once_new_sessions_right_password"] = at_once([Browser(shared) for _ in range(30)], "pa-limit-right", right=True)
    # Ten wrong ones, then the right password: in the same session, in a whole new Connect
    # from the same connection, and from another connection.
    b = Browser(own_network())
    b.request("GET", PASSWORD_PAGE)
    out["ten_wrong"] = count([try_password(b, "pa-limit-eleventh") for _ in range(10)])
    out["eleventh_right"] = try_password(b, "pa-limit-eleventh", right=True)
    out["eleventh_right_whole_connect"] = denied(b, ["pa-limit-eleventh"], max_ceremonies=1)
    out["other_connection_meanwhile"] = strip(ok_connect(Browser(), ["pa-limit-eleventh"]))
    b = Browser(own_network())
    out["ten_unknown_names"] = count([try_password(b, "pa-limit-names", name="nobody-%d" % i) for i in range(10)])
    out["then_right"] = try_password(b, "pa-limit-names", right=True)
    # One IPv6 /64 is one connection; the next /64 is another one.
    out["ten_from_one_64"] = count([try_password(Browser("2001:db8:ffff:a::%x" % (i + 1)), "pa-limit-network") for i in range(10)])
    out["same_64_right"] = try_password(Browser("2001:db8:ffff:a:ffff:ffff:ffff:ffff"), "pa-limit-network", right=True)
    out["next_64_right"] = try_password(Browser("2001:db8:ffff:b::1"), "pa-limit-network", right=True)
    out["ten_from_one_ipv4"] = count([try_password(Browser("192.0.2.10"), "pa-limit-ipv4") for _ in range(10)])
    out["same_ipv4_mapped_right"] = try_password(Browser("::ffff:192.0.2.10"), "pa-limit-ipv4", right=True)
    out["next_ipv4_right"] = try_password(Browser("192.0.2.11"), "pa-limit-ipv4", right=True)
    b = Browser(own_network())
    out["page_opened_30_times"] = count([b.request("GET", PASSWORD_PAGE)[0] for _ in range(30)])
    out["then_connect"] = strip(ok_connect(b, ["pa-limit-open"]))
    # Authentik's stand-in for "no usable address": refused, whatever the password.
    for label, address in {"placeholder": "255.255.255.255", "placeholder_mapped": "::ffff:255.255.255.255"}.items():
        out["address_" + label] = [try_password(Browser(address), "pa-limit-address"),
                                   try_password(Browser(address), "pa-limit-address", right=True)]
    # A proxy that sends no header, an empty or a broken one: Authentik then takes the proxy
    # itself (here this container) as the client, so these share the ten tries of one address.
    out["address_missing_empty_broken"] = count([try_password(Browser(address), "pa-limit-peer")
                                                 for address in (False, "", "nobody") * 5])
    # A hidden form on another website: refused, and none of the visitor's ten tries used.
    shared = own_network()
    out["from_another_website"] = count([try_password(Browser(shared), "pa-limit-cross", right=True,
                                                      extra={"Sec-Fetch-Site": "cross-site"}) for _ in range(12)])
    out["then_ten_of_our_own_page"] = count([try_password(Browser(shared), "pa-limit-cross",
                                                          extra={"Sec-Fetch-Site": "same-origin"}) for _ in range(11)])
    return out


def answer(browser, method, name=None):
    """All an onlooker sees of one answer: status, headers and body. A cookie counts with its
    name and attributes; the time and the request's number are left out."""
    body = None if name is None else {"component": "ak-stage-identification", "uid_field": name,
                                      "password": secrets.token_urlsafe(12)}
    status, _, _, _, raw = browser.request(method, PASSWORD_PAGE, body)
    seen = []
    for key, value in browser.headers:
        if key.lower() in ("date", "x-authentik-id"):
            continue
        if key.lower() == "set-cookie":
            parts = value.split("; ")
            value = "; ".join([parts[0].split("=")[0]] + [p for p in parts[1:] if not p.lower().startswith("expires=")])
        seen.append((key, value))
    return {"status": status, "headers": sorted(seen), "body": raw.decode()}


def scenario_names():
    """Whoever is typed in, the answers are the same: nobody learns which names exist."""
    typed = {"existing": "t4-owner", "unknown": "t4-nobody", "other_spelling": "T4-Owner",
             "inactive": "t4-inactive", "no_code_app": "t4-notp"}
    seen = {}
    for label, name in typed.items():
        shared = own_network()
        b = Browser(shared)
        seen[label] = {"page": answer(b, "GET"), "first": answer(b, "POST", name), "page_after_first": answer(b, "GET"),
                       "later": answer(b, "POST", name)}
        for _ in range(8):
            answer(Browser(shared), "POST", name)
        fresh = Browser(shared)
        seen[label].update({"refused_same_session": answer(b, "POST", name), "refused_page_after": answer(b, "GET"),
                            "refused_new_session": answer(fresh, "POST", name)})
    out = {"steps": {}}
    for step, wanted in seen["existing"].items():
        body = json.loads(wanted["body"])
        out["steps"][step] = {
            "component": body.get("component"),
            "names_the_person": any(name in json.dumps([seen[label][step][part] for part in ("headers", "body")])
                                    for label, name in typed.items()),
            "differs": sorted(label + ":" + part for label in seen for part in wanted if seen[label][step][part] != wanted[part])}
    return out


WINDOW = "2001:db8:ffff:c::1"  # seed.py ages the slots of this /64


def scenario_limit_window_fill():
    return {"ten_wrong": count([try_password(Browser(WINDOW), "pa-limit-window") for _ in range(10)]),
            "eleventh_right": try_password(Browser(WINDOW), "pa-limit-window", right=True)}


def scenario_limit_window_closed():
    return {"right": try_password(Browser(WINDOW), "pa-limit-window", right=True)}


def scenario_limit_window_three():
    return {"five_wrong": count([try_password(Browser(WINDOW), "pa-limit-window") for _ in range(5)])}


def scenario_limit_window_burst():
    """Thirty at once while old slots of the connection have ended but are still stored."""
    return {"30_at_once": at_once([Browser(WINDOW) for _ in range(30)], "pa-limit-burst")}


def scenario_limit_window_open():
    return {"connect": strip(ok_connect(Browser(WINDOW), ["pa-limit-window"]))}


def code_page_fault():
    """The rule that skips the empty code page fails or is inverted: nobody gets in who
    would not have, and a form the entry gate refused still ends without a session."""
    out = fault(["p1r-inj-a"], ["p1r-inj-nogroup"])
    b = Browser("255.255.255.255")
    out["refused_form"] = denied(b, ["p1r-inj-b"], max_ceremonies=1)
    return out


def fault(users_ok, users_bad=()):
    out = {}
    b = Browser()
    for name in users_ok:
        b.clear()
        out["eligible:" + name] = strip(ok_connect(b, [name]))
    for name in users_bad:
        b.clear()
        out["ineligible:" + name] = denied(b, [name])
    return out


def scenario_restored():
    """After every fault and residual case was reverted by re-applying the blueprint."""
    b = Browser()
    return {"owner": strip(ok_connect(b, ["t4-owner"]))}


def scenario_rollback():
    b = Browser()
    return {"rollback_no_session": strip(ok_connect(b, ["t4-owner"], max_pages=12))}


def scenario_reforward():
    b = Browser()
    return {"reforward_no_session": strip(ok_connect(b, ["t4-owner"]))}


def scenario_single_use():
    """B4: one qualified login, the request it returns to sent 8 times at once."""
    b = Browser()
    return {"parallel_burst": strip(ok_connect(b, ["p1g-burst"], burst=8))}


def scenario_refresh():
    """B6: a real refresh exchange (twice, with rotation) keeps the original claims."""
    b = Browser()
    return {"connect_and_refresh": strip(ok_connect(b, ["p1g-refresh"], refresh=2))}


def park_until_go(tag_suffix, when):
    """Hook that parks once at a page until run.sh creates /signal/go (max 240 s)."""
    def hook(run, now, tag):
        if now == when and tag.endswith(tag_suffix) and not getattr(run, "parked", False):
            run.parked = True
            run.parked_before_action = not GO.exists()
            started = time.time()
            while not GO.exists() and time.time() - started < 240:
                time.sleep(1)
            run.released = GO.exists()
    return hook


def parked_connects(cases):
    """Several Connects in parallel, each parked at its own point, all released by one GO."""
    results = {}

    def one(label, user, tag_suffix, when):
        b = Browser()
        run = connect(b, [user], prompt="login", hook=park_until_go(tag_suffix, when), max_ceremonies=1)
        result = summary(run, redeem(b, run, user), b)
        result["parked_before_action"] = getattr(run, "parked_before_action", False)
        result["released_after_action"] = getattr(run, "released", False)
        results[label] = result
    threads = [threading.Thread(target=one, args=case) for case in cases]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def scenario_across_rollback():
    """B5: ceremonies under the redesign, parked while the rollback is applied."""
    return parked_connects([("parked_after_password", "p1g-across-a", "identification+password", "after"),
                            ("parked_after_totp", "p1g-across-b", "authenticator-validate", "after")])


def scenario_across_apply():
    """B5: ceremonies under the rolled-back (deployed) flow, parked while the redesign is applied."""
    return parked_connects([("parked_after_password", "p1g-across-c", "identification+password", "after"),
                            ("parked_after_totp", "p1g-across-d", "authenticator-validate", "after")])


def scenario_deactivate_mid():
    """B2: the account is deactivated between the password and the TOTP page, and another
    one between the accepted TOTP and the login gate."""
    return parked_connects([("deactivated_after_password", "p1g-deact", "identification+password", "after"),
                            ("deactivated_after_totp", "p1g-deact-b", "authenticator-validate", "after")])


def follow(browser, redirect, users, **kwargs):
    run = Run(browser, users, **kwargs)
    path = run.location(redirect or "")
    if path:
        run.drive(path)
    return run


def switch(browser, body):
    status, _, _, data, _ = browser.request("POST", "/api/v3/core/users/switch/", body)
    redirect = data.get("redirect") if isinstance(data, dict) else None
    return status, redirect, urlsplit(redirect or "").path


def scenario_user_switch_add():
    """B2: brand.flow_authentication points at the Alkion flow (misconfiguration); a signed-in
    user's "add user" plans it with user_switch_add_user."""
    b = Browser()
    first = direct_login(b, ["p1g-switch-a"], flow="default-authentication-flow")
    out = {"login_default_flow": summary(first, browser=b)}
    status, redirect, path = switch(b, {"action": "add"})
    out["switch_add"] = {"status": status, "flow_path": path}
    out["add_user_ceremony"] = summary(follow(b, redirect, ["p1g-switch-b"], max_ceremonies=1), browser=b)
    out["connect_no_prompt_after"] = denied(b, ["p1g-switch-b"], prompt=None, max_pages=0)
    return out


def scenario_user_switch_target():
    """B2: brand.flow_user_switch points at the Alkion flow (misconfiguration); switching to
    another live session plans it with pending_user and user_switch_* preset."""
    b = Browser()
    first = direct_login(b, ["p1g-switch-a"], flow="default-authentication-flow")
    out = {"login_default_flow": summary(first, browser=b)}
    status, redirect, path = switch(b, {"action": "add"})
    out["switch_add"] = {"status": status, "flow_path": path}
    out["add_second_user_default_flow"] = summary(follow(b, redirect, ["p1g-switch-b"]), browser=b)
    status, redirect, path = switch(b, {"action": "switch", "user_pk": USERS["p1g-switch-a"]["pk"]})
    out["switch_target"] = {"status": status, "flow_path": path}
    out["switch_ceremony"] = summary(follow(b, redirect, ["p1g-switch-a"], max_ceremonies=1), browser=b)
    out["connect_no_prompt_after"] = denied(b, ["p1g-switch-a"], prompt=None, max_pages=0)
    return out


def scenario_redirected():
    """B2: the normal flow planned from another flow's redirect stage (is_redirected)."""
    b = Browser()
    out = {"redirected_into_normal_flow": summary(direct_login(b, ["p1g-redir"], flow="p1g-redirector", max_pages=4),
                                                  browser=b)}
    out["connect_no_prompt_after"] = denied(b, ["p1g-redir"], prompt=None, max_pages=0)
    return out


def residual_gate():
    """A gate removed by drift: what eligible and ineligible accounts get (recorded, not a pass)."""
    out = {}
    for label, name in (("eligible", "p1g-res-a"), ("ineligible_nogroup", "p1g-res-nogroup")):
        b = Browser()
        out[label] = strip(ok_connect(b, [name], max_ceremonies=1))
    return out


def residual_application():
    """The application check removed by drift: a session from another flow, no prompt."""
    out = {}
    b = Browser()
    out["default_flow_login_nogroup"] = summary(direct_login(b, ["p1g-res-nogroup"], flow="default-authentication-flow"),
                                                browser=b)
    out["connect_no_prompt_after_default_flow"] = strip(ok_connect(b, ["p1g-res-nogroup"], prompt=None, max_pages=0))
    b = Browser()
    out["eligible"] = strip(ok_connect(b, ["p1g-res-a"], max_ceremonies=1))
    return out


SCENARIOS = {
    "deployed": scenario_deployed, "main": scenario_main, "negatives": scenario_negatives,
    "forged": scenario_forged, "slow-password": scenario_slow_password,
    "slow-after-totp": scenario_slow_after_totp, "slow-on-page": scenario_slow_on_page,
    "slow-stale": scenario_slow_stale, "slow-other-stale": scenario_slow_other_stale,
    "fault-inject-entry-gate": lambda: fault(["p1r-inj-a"]),
    "fault-inject-login-gate": lambda: fault(["p1r-inj-b"]),
    "fault-inject-denied-notice": lambda: fault(["p1r-inj-c"], ["p1r-inj-nogroup"]),
    "fault-inject-application": lambda: fault(["p1r-inj-a"]),
    "fault-inject-pkce": lambda: fault(["p1r-inj-b"]),
    "fault-negate-login-gate": lambda: fault(["p1r-inj-c"], ["p1r-inj-nogroup"]),
    "fault-negate-entry-gate": lambda: fault(["p1r-inj-a"]),
    "fault-inject-code-page": code_page_fault, "fault-negate-code-page": code_page_fault,
    "account": account_connects, "limit": scenario_limit, "limit-window-fill": scenario_limit_window_fill,
    "limit-window-closed": scenario_limit_window_closed, "limit-window-three": scenario_limit_window_three,
    "limit-window-open": scenario_limit_window_open, "limit-window-burst": scenario_limit_window_burst,
    "names": scenario_names,
    "restored": scenario_restored, "rollback": scenario_rollback, "reforward": scenario_reforward,
    "single-use": scenario_single_use, "refresh": scenario_refresh,
    "across-rollback": scenario_across_rollback, "across-apply": scenario_across_apply,
    "deactivate-mid": scenario_deactivate_mid, "redirected": scenario_redirected,
    "user-switch-add": scenario_user_switch_add, "user-switch-target": scenario_user_switch_target,
    **{"residual-" + case: residual_gate for case in (
        "entry-disabled", "login-disabled", "login-deleted", "login-reeval-off", "login-any-extra")},
    **{"residual-" + case: residual_application for case in (
        "application-disabled", "application-deleted", "application-any")},
}

if __name__ == "__main__":
    results = {}
    for name in sys.argv[1:]:
        try:
            results[name] = SCENARIOS[name]()
        except Exception as exc:  # report the class only; never request data
            results[name] = {"harness_error": type(exc).__name__}
    print("T4ACTOR " + json.dumps(results, sort_keys=True))
