#!/usr/bin/env python3
"""Secret-safe Compose/identity policy validation; never starts containers."""
import argparse
import datetime
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import unicodedata
import uuid

ROOT = Path(__file__).resolve().parent
CONTROL = Path("/etc/animus-control/recovery.env")
PROFILE = "rs256-exact-issuer-singleton-client-audience-online-userinfo"
POLICY_TARGET = "/run/animus/strong-auth-policy.json"
# Same accepted names as backup/bundle.py RECOVERY_PROFILES; this script stays standalone.
RECOVERY_PROFILES = ("native-workout-v1", "alkion-sync-v1")
COMPOSE_PROFILE_LINE = "  HUB_RECOVERY_PROFILE: alkion-sync-v1\n"
TRUST_TARGET = "/run/animus/oidc-trust.json"
API_USER = 65532
PROVIDER_PATH = "/application/o/alkion-lan/"
CONNECT_TO = "http://auth-inside:9000"
INSIDE_NAME = "auth-inside"
# The policy that no login ever satisfies; it stands in until the real one.
PLACEHOLDER_POLICY = "never-emitted"
GATE_NETWORK = {"name": "ct-animus_gate", "internal": True, "driver_opts": {
    "com.docker.network.bridge.name": "br-animus-gate",
    "com.docker.network.bridge.gateway_mode_ipv4": "isolated"}}
SIGN_IN_WAYS = ("oidc", "oidc_code")
PROVIDER_CLIENTS = ("api", "migrate")  # These two ask the login.


class Refused(ValueError):
    """A fixed text. Unlike other errors it never holds a value."""


def require(ok, message):
    if not ok:
        raise Refused(message)


def private_ip(value):
    address = ipaddress.ip_address(value)
    require(address.version == 4 and address.is_private and not address.is_loopback
            and not address.is_link_local and not address.is_unspecified,
            "use a reserved private IPv4 interface/resolver")


def read_env(path):
    require(path.stat().st_mode & 0o077 == 0, ".env must have mode 0600")
    values = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, value = line.split("=", 1)
        require(key not in values, "duplicate .env key")
        require(re.fullmatch(r"[A-Z][A-Z0-9_]*", key), "invalid .env key")
        require(value and not any(c in value for c in "\"'$`\\"),
                "use literal unquoted .env values; shell/dotenv expansion prohibited")
        values[key] = value
    return values


def private_input(values, key, synthetic):
    require(values.get(key), key + " required")
    path = Path(values[key])
    if not path.is_absolute():
        path = ROOT / path
    require(path.is_file() and not path.is_symlink(), key + " must be a private regular file")
    require(stat.S_IMODE(path.stat().st_mode) == 0o600, key + " must have mode 0600")
    if not synthetic:
        require(path.stat().st_uid == API_USER, key + " must be readable by UID 65532")
    return path


def validate_private_mounts(services, values, synthetic=False):
    """The server and the operator commands each get exactly their own two files."""
    paths = {}
    for name, prefix in (("api", ""), ("migrate", "COMMANDS_")):
        service = services[name]
        require(service.get("user") == "65532:65532", "API and operator must use UID/GID 65532")
        environment = service.get("environment", {})
        for key, variable, target in (("OIDC_TRUST_FILE", "HUB_OIDC_TRUST_CONFIG", TRUST_TARGET),
                                      ("STRONG_AUTH_POLICY_FILE", "HUB_STRONG_AUTH_POLICY_FILE", POLICY_TARGET)):
            path = paths[prefix + key] = private_input(values, prefix + key, synthetic)
            require(environment.get(variable) == target, "API and operator must select the fixed trust and policy paths")
            mounts = [v for v in service.get("volumes", []) if v.get("target") == target]
            require(len(mounts) == 1, "API and operator require exactly one trust and one strong-policy mount")
            source = Path(mounts[0]["source"])
            require(mounts[0].get("type") == "bind" and mounts[0].get("read_only") is True
                    and not source.is_symlink() and source.resolve() == path.resolve(),
                    "API and operator must bind their own configured file read-only")
    require(len({path.resolve() for path in paths.values()}) == 4, "server and commands need files of their own")
    return paths


def read_strict(path):
    """Like the server: small, and no name twice."""
    def once(pairs):
        require(len({key for key, _ in pairs}) == len(pairs), "a name appears twice in a private JSON file")
        return dict(pairs)
    require(path.stat().st_size <= 16 << 10, "a private JSON file is too big")
    document = json.loads(path.read_text(), object_pairs_hook=once)
    require(isinstance(document, dict) and type(document.get("version")) is int, "a private JSON file needs version 1")
    return document


def valid_start(value):
    """The server's RFC 3339 with a real date, after 1970."""
    require(re.fullmatch(r"\d{4}-\d\d-\d\dT([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{1,9})?(Z|[+-]([01]\d|2[0-3]):[0-5]\d)", value),
            "strong policy has a malformed start")
    try:
        start = datetime.datetime.fromisoformat(re.sub(r"\.\d+", "", value))
    except ValueError:
        raise Refused("strong policy has a malformed start") from None
    require(start > datetime.datetime.fromtimestamp(0, datetime.timezone.utc), "strong policy has a malformed start")


def read_provider(path):
    registry = read_strict(path)
    require(set(registry) == {"version", "providers"} and registry["version"] == 1 and len(registry["providers"]) == 1,
            "exactly one deliberately qualified provider required")
    provider = registry["providers"][0]
    require(all(isinstance(value, str) for value in provider.values()), "provider settings must be texts, or absent")
    return provider


def provider_at(origin, extras):
    """The one accepted entry for an address, every derived address included."""
    issuer = origin + PROVIDER_PATH
    return {"issuer": issuer, "discovery_url": issuer + ".well-known/openid-configuration", "client_id": "alkion-lan",
            "audience": "alkion-lan", "profile": PROFILE, "jwks_uri": issuer + "jwks/",
            "userinfo_endpoint": origin + "/application/o/userinfo/", **extras}


def public_domain(address, name, path):
    """The domain in https://<name>.<domain><path>, or a refusal."""
    match = re.fullmatch(r"https://" + re.escape(name) + r"\.((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})"
                         + re.escape(path), address)
    require(match and not match[1].endswith((".lan", ".local", ".internal")), "public address has the wrong form")
    return match[1]


def sent_policy(path=ROOT / "blueprints" / "alkion-lan.yaml"):
    """The label the login writes into hub_authentication_policy, read from its setup."""
    text = path.read_text()
    labels = set(re.findall(r'(?:"policy": |state\["policy"\] [!=]= |args\.get\("hub_policy_id"\) != )"([^"]*)"', text))
    require('"hub_authentication_policy": proof["policy"]' in text and len(labels) == 1,
            "the login's setup doesn't show the one policy label it sends")
    return labels.pop()


def validate_sign_in(api, operator, values, policy):
    """The server's own start rules for how the app signs in, as far as the files show them."""
    way = values.get("ALKION_SYNC_SIGN_IN", "oidc")
    require(way in SIGN_IN_WAYS, "ALKION_SYNC_SIGN_IN must be oidc or oidc_code")
    require(api.get("HUB_ALKION_SYNC_SIGN_IN") == way and "HUB_ALKION_SYNC_SIGN_IN" not in operator,
            "the API, and only the API, gets the app's way to sign in")
    if way == "oidc_code":
        require(values.get("HUB_PUBLIC_ORIGIN") and api.get("HUB_PUBLIC_ORIGIN") == values["HUB_PUBLIC_ORIGIN"],
                "ALKION_SYNC_SIGN_IN=oidc_code needs the public address")
        require(PLACEHOLDER_POLICY not in str(policy.get("policy_id", PLACEHOLDER_POLICY)),
                "ALKION_SYNC_SIGN_IN=oidc_code needs the real strong policy, not the placeholder")
        require(policy.get("issuer") == api.get("HUB_ALKION_SYNC_OIDC_ISSUER") and policy.get("client_id") == api.get("HUB_ALKION_SYNC_OIDC_CLIENT_ID"),
                "ALKION_SYNC_SIGN_IN=oidc_code needs a strong policy for the sync's own login and client")


def validate_address(services, values, server, commands, server_policy, commands_policy):
    """The server lives at the old address or at the new one; nothing in between."""
    old = "http://" + values["LOGIN_FQDN"]
    recorded = {"identity_issuer": old + PROVIDER_PATH, "connect_to": CONNECT_TO}
    api, operator = (services[name]["environment"] for name in ("api", "migrate"))
    public = values.get("HUB_PUBLIC_ORIGIN")
    callback = values.get("ACCOUNT_RETURN_ADDRESS")
    validate_sign_in(api, operator, values, server_policy)
    if public is None:
        # A server image from before the two extra settings has neither of them.
        require(server in (provider_at(old, {}), provider_at(old, recorded)),
                "without a public address the registry must be the old address, with both extra settings or none")
        require(commands == server, "before the switch the commands' registry must equal the server's")
        require("ALKION_SYNC_OIDC_ISSUER" not in values, "sync issuer of the public address without that address")
        if callback is not None:
            public_domain(callback, "hub", "/account/callback")
    else:
        domain = public_domain(public, "hub", "")
        require(server == provider_at("https://auth." + domain, recorded),
                "with a public address the registry must be the new address, the recorded name and the short way")
        require(commands == provider_at(old, recorded), "the commands' registry must stay at the old address")
        require(callback == public + "/account/callback", "return address and public address disagree")
        require(values.get("ALKION_SYNC_OIDC_ISSUER") == server["issuer"], "sync issuer and registry disagree")
    require((api.get("HUB_PUBLIC_ORIGIN") or None) == public and not operator.get("HUB_PUBLIC_ORIGIN"),
            "only the API gets the public address")
    for environment, provider in ((api, server), (operator, commands)):
        require(environment.get("HUB_OIDC_PRIVATE_HTTP_ORIGIN") == old,
                "the permission for the old plain address must stay, exactly the private login origin")
        require("HUB_OIDC_BROWSER_ORIGIN" not in environment, "no separate browser address of the login")
        validate_alkion_sync(environment, values, provider)
    for name in ("auth-server", "auth-worker"):
        require((services[name]["environment"].get("ANIMUS_ACCOUNT_RETURN_ADDRESS") or None) == callback,
                "both login containers need the configured return address")
    # Same person, same proof. Whether the proof is good is a private gate elsewhere.
    for setting, policy, provider in (("STRONG_AUTH_POLICY_FILE", server_policy, server),
                                      ("COMMANDS_STRONG_AUTH_POLICY_FILE", commands_policy, commands)):
        require(set(policy) == {"version", "policy_id", "issuer", "client_id", "authentication_not_before", "qualification_sha256"}
                and policy["version"] == 1, "strong policy has the wrong fields")
        require(policy["issuer"] == provider["issuer"] and policy["client_id"] == provider["client_id"],
                "a strong policy must name the provider of its own registry")
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", policy["policy_id"]), "strong policy has a malformed ID")
        require(re.fullmatch(r"[0-9a-f]{64}", policy["qualification_sha256"]), "strong policy has a malformed evidence hash")
        valid_start(policy["authentication_not_before"])
        require((PLACEHOLDER_POLICY in policy["policy_id"]) == (public is None),
                "the placeholder policy belongs to the old address, the real one to the new")
        # A typing error would start, and then nobody gets into the account pages.
        require(public is None or policy["policy_id"] == sent_policy(),
                setting + ": policy_id is not the label that the login's setup sends")
    require(all(server_policy[key] == commands_policy[key]
                for key in ("policy_id", "authentication_not_before", "qualification_sha256")),
            "server and commands must carry the same strong policy")


def validate_alkion_sync_inputs(values):
    # The API's alkion-sync-v1 startup rules, checked before Compose; native-workout-v1
    # ignores them, so they stay required and set across a rollback.
    require(re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", values.get("ALKION_SYNC_SERVER_ID", "")),
            "sync server ID must be 1-128 of A-Z a-z 0-9 . _ ~ -")
    name = values.get("ALKION_SYNC_SERVER_NAME", "")
    require(1 <= len(name) <= 200 and name.strip() == name
            and not any(unicodedata.category(c) == "Cc" for c in name),
            "sync server name must be 1-200 characters, no control characters or surrounding spaces")


def validate_alkion_sync(environment, values, provider):
    # Discovery may advertise only the single provider the API already trusts.
    require(environment.get("HUB_ALKION_SYNC_SERVER_ID") == values["ALKION_SYNC_SERVER_ID"]
            and environment.get("HUB_ALKION_SYNC_SERVER_NAME") == values["ALKION_SYNC_SERVER_NAME"],
            "API sync server identity must equal the private .env values")
    require(environment.get("HUB_ALKION_SYNC_OIDC_ISSUER") == provider["issuer"]
            and environment.get("HUB_ALKION_SYNC_OIDC_CLIENT_ID") == provider["client_id"],
            "API sync issuer and client ID must equal the registry provider")


def validate_networks(config, values):
    # Databases stay on the internal bridge. Every other service, including the
    # operator CLI that verifies owner tokens online, has the private resolver.
    networks = config.get("networks", {})
    require(set(networks) == {"database", "egress", "gate"}, "unexpected Compose network")
    require(networks["database"].get("internal") is True and not networks["egress"].get("internal"),
            "database network must be internal and egress the only routed network")
    gate = networks["gate"]
    require({key: gate.get(key) for key in GATE_NETWORK} == GATE_NETWORK and not gate.get("external")
            and (gate.get("ipam") or {}).get("config") == [{"subnet": values["GATE_SUBNET"]}],
            "the gate network must be internal, isolated from this machine and have the configured range")
    for name, service in config["services"].items():
        attached = service.get("networks") or {}
        if name.endswith("postgres"):
            require(set(attached) == {"database"} and not service.get("dns"), "databases must stay internal-only")
        else:
            wanted = {"database", "egress"} | (set() if name == "auth-worker" else {"gate"})
            require(set(attached) == wanted and service.get("dns") == [values["PRIVATE_DNS_IPV4"]],
                    "API, operator CLI and login server require database, egress and gate; the worker no gate")
        # One name, one container, one network.
        for network, settings in attached.items():
            wanted = [INSIDE_NAME] if (name, network) == ("auth-server", "gate") else []
            require([a for a in (settings or {}).get("aliases") or [] if a == INSIDE_NAME] == wanted,
                    "auth-inside belongs to the login on the gate network only")
        require(INSIDE_NAME not in (name, service.get("container_name"), service.get("hostname"))
                and not service.get("extra_hosts") and not service.get("links") and not service.get("external_links"),
                "no other way to a name inside")
        if name in PROVIDER_CLIENTS:
            # Each one alone lets Docker ask the resolver at home for auth-inside.
            require(service.get("dns_search") == ["."] and service.get("dns_opt") == ["ndots:1"],
                    "API and operator need dns_search . together with ndots:1")


def gate_subnet(value):
    network = ipaddress.IPv4Network(value)
    require(str(network) == value and 24 <= network.prefixlen <= 29
            and any(network.subnet_of(ipaddress.IPv4Network(home)) for home in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")),
            "the gate network must be a private range of /24 to /29")
    return network


def validate(env_path, synthetic=False, inspect_image=False, recovery_path=CONTROL, compose_profile=None):
    require(compose_profile is None or synthetic, "compose profile override is self-test only")
    values = read_env(env_path)
    require(not any(key.startswith("HUB_RECOVERY_") for key in values),
            "recovery control must be external, never stack .env")
    require(recovery_path.is_file() and not recovery_path.is_symlink(), "external recovery control required")
    if not synthetic:
        require(recovery_path == CONTROL and recovery_path.stat().st_uid == 0, "root-owned independent recovery control required")
    recovery = read_env(recovery_path)
    require(set(recovery) == {"HUB_RECOVERY_MODE", "HUB_RECOVERY_PROFILE", "HUB_RECOVERY_GENERATION"}
            and recovery["HUB_RECOVERY_MODE"] == "enforced"
            and recovery["HUB_RECOVERY_PROFILE"] in RECOVERY_PROFILES, "enforced accepted recovery control required")
    generation = recovery["HUB_RECOVERY_GENERATION"]
    require(str(uuid.UUID(generation)) == generation and int(uuid.UUID(generation)) != 0,
            "canonical nonzero independent generation required")
    for key in ("CT_IPV4", "PROXY_IPV4", "PRIVATE_DNS_IPV4"):
        private_ip(values[key])
    require(values["CT_IPV4"] != values["PROXY_IPV4"], "proxy must be a different CT")
    require(not any(ipaddress.ip_address(values[key]) in gate_subnet(values["GATE_SUBNET"])
                    for key in ("CT_IPV4", "PROXY_IPV4", "PRIVATE_DNS_IPV4")), "the gate network must be a range of its own")
    hostname = values["LOGIN_FQDN"]
    require(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", hostname), "invalid login FQDN")
    if not synthetic:
        require(hostname.endswith(".lan"),
                "phase 1 requires a temporary privately resolved .lan login name")
    require(re.fullmatch(r"local/animus-api:sha-[0-9a-f]{12,64}", values["API_IMAGE"]),
            "use a private local API tag identifying the build revision")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", values["API_IMAGE_ID"]),
            "record the exact privately loaded API image ID")
    require(re.fullmatch(r"local/animus-auth:[A-Za-z0-9._-]{1,128}", values["AUTH_IMAGE"]),
            "use a private local Auth tag for the privately loaded reviewed image")
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", values["AUTH_IMAGE_ID"]),
            "record the exact privately loaded Auth image ID")
    passwords = [values[key] for key in (
        "APP_ADMIN_DB_PASSWORD", "APP_RUNTIME_DB_PASSWORD", "AUTH_ADMIN_DB_PASSWORD", "AUTH_DB_PASSWORD")]
    require(all(re.fullmatch(r"[0-9a-f]{64}", password) for password in passwords),
            "database secrets must each be 64 lowercase hex characters")
    require(len(set(passwords)) == len(passwords), "database role secrets must be distinct")
    require(re.fullmatch(r"[0-9a-f]{128}", values["AUTHENTIK_SECRET_KEY"]),
            "Auth secret must be 128 lowercase hex characters")
    validate_alkion_sync_inputs(values)
    # Avoid ambient shell variables overriding --env-file and leaking credentials
    # in Compose diagnostics. Only bounded generic failures reach stdout/stderr.
    clean_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TMPDIR") if key in os.environ}
    clean_env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    compose_path = ROOT / "docker-compose.yml"
    temporary_compose = None
    if synthetic:
        # Self-test uses a disposable control file, never creates host /etc state,
        # and may swap the composed profile to exercise a rollback.
        text = compose_path.read_text().replace(str(CONTROL), str(recovery_path))
        if compose_profile is not None:
            require(text.count(COMPOSE_PROFILE_LINE) == 1, "compose profile line not found")
            text = text.replace(COMPOSE_PROFILE_LINE, f"  HUB_RECOVERY_PROFILE: {compose_profile}\n")
        temporary_compose = tempfile.NamedTemporaryFile(mode="w", suffix=".yaml")
        temporary_compose.write(text)
        temporary_compose.flush()
        compose_path = Path(temporary_compose.name)
    result = subprocess.run(["docker", "compose", "--project-directory", str(ROOT),
                             "--env-file", str(env_path), "-f", str(compose_path),
                             "--profile", "*", "config", "--format", "json"],
                            env=clean_env, capture_output=True, text=True)
    if temporary_compose:
        temporary_compose.close()
    require(result.returncode == 0, "Compose config failed; check private inputs without exporting rendered secrets")
    config = json.loads(result.stdout)
    services = config["services"]
    require(set(services) == {"app-postgres", "auth-postgres", "auth-server", "auth-worker", "api", "migrate"},
            "unexpected service; scope is API, Auth and two databases only")
    paths = validate_private_mounts(services, values, synthetic)
    validate_networks(config, values)
    for name, service in services.items():
        require(not service.get("privileged") and not service.get("network_mode"), "privileged/host networking prohibited")
        require(not service.get("build"), "no host source build allowed")
        for volume in service.get("volumes", []):
            require("docker.sock" not in volume.get("source", ""), "Docker socket prohibited")
        require(service.get("restart") == ("unless-stopped" if name.endswith("postgres") else "no"),
                "unexpected restart policy")
        if name.endswith("postgres"):
            require(not service.get("ports"), "databases must not publish host ports")
            require("@sha256:" in service["image"], "PostgreSQL digest pin required")
        if name.startswith("auth-") and not name.endswith("postgres"):
            require(service["image"] == values["AUTH_IMAGE"] and service.get("pull_policy") == "never"
                    and service.get("user") == "1000:1000", "privately loaded Auth image and non-root user required")
            require(not any(key.startswith("AUTHENTIK_BOOTSTRAP") for key in service["environment"]),
                    "automatic production bootstrap prohibited")
            require(service["environment"]["AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS"] == values["PROXY_IPV4"] + "/32," + values["GATE_SUBNET"],
                    "Auth may trust only the central proxy and the gate network")
    blueprint_mounts = [mount for mount in services["auth-worker"].get("volumes", []) if mount.get("type") == "bind"]
    require(len(blueprint_mounts) == 1 and blueprint_mounts[0].get("read_only") and
            blueprint_mounts[0]["target"] == "/blueprints/ct-animus" and
            Path(blueprint_mounts[0]["source"]).resolve() == ROOT / "blueprints",
            "worker must mount only the approved static blueprint directory, read-only")
    require({path.name for path in (ROOT / "blueprints").iterdir()} == {"alkion-lan.yaml"},
            "unexpected commissioning blueprint file")
    for name, port in (("api", 8095), ("auth-server", 9000)):
        ports = services[name].get("ports", [])
        require(len(ports) == 1 and ports[0]["host_ip"] == values["CT_IPV4"]
                and ports[0]["target"] == port and int(ports[0]["published"]) == port,
                "upstreams must bind only the reserved private interface")
    api = services["api"]
    require(all(api["environment"].get(key) == value for key, value in recovery.items()),
            "API must use the exact independently held enforced recovery control")
    require(api.get("profiles") == ["commissioning"] and services["migrate"].get("profiles") == ["operator"],
            "API/migration require deliberate commissioning/operator selection")
    require(api.get("user") == "65532:65532" and api.get("read_only") and api.get("pull_policy") == "never",
            "API must use the read-only privately loaded non-root image")
    for flag in ("HUB_TRAINING_SUMMARY_READS_ENABLED", "HUB_TRAINING_SUMMARY_WORKERS_ENABLED", "HUB_USER_WORKOUT_PURGE_ENABLED"):
        require(api["environment"].get(flag) == "false", "summary/purge capabilities must remain disabled")
    require("animus_runtime:" in api["environment"]["HUB_DATABASE_URL"] and
            "animus_admin:" in services["migrate"]["environment"]["HUB_DATABASE_URL"],
            "migration and runtime database roles must differ")
    validate_address(services, values, read_provider(paths["OIDC_TRUST_FILE"]), read_provider(paths["COMMANDS_OIDC_TRUST_FILE"]),
                     read_strict(paths["STRONG_AUTH_POLICY_FILE"]), read_strict(paths["COMMANDS_STRONG_AUTH_POLICY_FILE"]))
    if inspect_image:
        inspect_images(values, clean_env)
    print("PASS: secret-safe Compose; server at the "
          + ("PUBLIC" if "HUB_PUBLIC_ORIGIN" in values else "OLD") + " address, commands at the old one, same person and policy (no proof/runtime qualification); the app's sign-in: "
          + values.get("ALKION_SYNC_SIGN_IN", "oidc"))
    return config


def inspect_images(values, clean_env, runner=subprocess.run):
    """Each loaded image must carry its recorded ID; the API image runs non-root."""
    for reference, recorded, user in ((values["API_IMAGE"], values["API_IMAGE_ID"], "65532:65532"),
                                      (values["AUTH_IMAGE"], values["AUTH_IMAGE_ID"], None)):
        inspected = runner(["docker", "image", "inspect", reference], capture_output=True, text=True, env=clean_env)
        require(inspected.returncode == 0, "private image not inspectable on local daemon")
        actual = json.loads(inspected.stdout)
        require(isinstance(actual, list) and len(actual) == 1 and actual[0]["Id"] == recorded
                and (user is None or actual[0]["Config"]["User"] == user),
                "loaded image ID or non-root user mismatch")


def self_test():
    with tempfile.TemporaryDirectory(prefix="animus-config-") as directory:
        root = Path(directory)
        def put(name, document):
            path = root / name
            path.unlink(missing_ok=True)
            path.write_text(document if isinstance(document, str) else json.dumps(document))
            path.chmod(0o600)
            return path
        def example(name):
            text = (ROOT / name).read_text().replace("REPLACE_APPROVED_SLUG", "alkion-lan").replace("REPLACE_APPROVED_CLIENT_ID", "alkion-lan")
            return json.loads(text)
        old_trust, new_trust = example("oidc-trust.commands.json.example"), example("oidc-trust.json.example")
        old_issuer, new_issuer = (trust["providers"][0]["issuer"] for trust in (old_trust, new_trust))
        def strong(issuer, policy_id=sent_policy()):
            return {"version": 1, "policy_id": policy_id, "issuer": issuer, "client_id": "alkion-lan",
                    "authentication_not_before": "2026-12-23T10:00:00Z", "qualification_sha256": "9" * 64}
        placeholder = strong(old_issuer, "synthetic-never-emitted-v1")
        registry, commands_registry = put("oidc.json", old_trust), put("oidc.commands.json", old_trust)
        policy, commands_policy = put("strong-policy", placeholder), put("strong-policy.commands", placeholder)
        values = dict(CT_IPV4="192.168.100.20", PROXY_IPV4="192.168.100.12", PRIVATE_DNS_IPV4="192.168.100.5",
                      LOGIN_FQDN="auth.lan", API_IMAGE="local/animus-api:sha-" + "a" * 40,
                      API_IMAGE_ID="sha256:" + "b" * 64, AUTH_IMAGE="local/animus-auth:synthetic",
                      AUTH_IMAGE_ID="sha256:" + "c" * 64, OIDC_TRUST_FILE=str(registry), STRONG_AUTH_POLICY_FILE=str(policy),
                      COMMANDS_OIDC_TRUST_FILE=str(commands_registry), COMMANDS_STRONG_AUTH_POLICY_FILE=str(commands_policy),
                      GATE_SUBNET="10.99.0.0/28",
                      APP_ADMIN_DB_PASSWORD="a" * 64, APP_RUNTIME_DB_PASSWORD="b" * 64,
                      AUTH_ADMIN_DB_PASSWORD="c" * 64, AUTH_DB_PASSWORD="d" * 64, AUTHENTIK_SECRET_KEY="e" * 128,
                      ALKION_SYNC_SERVER_ID="synthetic-server.1", ALKION_SYNC_SERVER_NAME="Synthetic Home Server")
        recovery_path = root / "recovery.env"
        def control(profile):
            recovery_path.write_text(f"HUB_RECOVERY_MODE=enforced\nHUB_RECOVERY_PROFILE={profile}\n"
                                     "HUB_RECOVERY_GENERATION=11111111-1111-4111-8111-111111111111\n")
            recovery_path.chmod(0o600)
        control("alkion-sync-v1")
        env = root / ".env"
        def write():
            env.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
            env.chmod(0o600)
        write()
        config = validate(env, synthetic=True, recovery_path=recovery_path)
        require(config["services"]["api"]["environment"]["HUB_RECOVERY_PROFILE"] == "alkion-sync-v1",
                "configured profile must be alkion-sync-v1")
        def rejected_validate(compose_profile=None):
            try:
                validate(env, synthetic=True, recovery_path=recovery_path, compose_profile=compose_profile)
            except (ValueError, KeyError):
                return
            raise ValueError("negative profile/sync case unexpectedly accepted")
        # Rollback: native-workout-v1 in both the compose file and the control file.
        control("native-workout-v1")
        native = validate(env, synthetic=True, recovery_path=recovery_path, compose_profile="native-workout-v1")
        require(native["services"]["api"]["environment"]["HUB_RECOVERY_PROFILE"] == "native-workout-v1",
                "rollback must compose native-workout-v1")
        # Profile mismatch between compose and control, and an unknown profile in both.
        rejected_validate()
        control("alkion-sync-v1")
        rejected_validate(compose_profile="native-workout-v1")
        control("other-v1")
        rejected_validate(compose_profile="other-v1")
        control("alkion-sync-v1")
        for key, invalid in (("ALKION_SYNC_SERVER_ID", "bad id"), ("ALKION_SYNC_SERVER_ID", "x" * 129),
                             ("ALKION_SYNC_SERVER_ID", "bad/id"), ("ALKION_SYNC_SERVER_ID", None),
                             ("ALKION_SYNC_SERVER_NAME", None), ("ALKION_SYNC_SERVER_NAME", " Leading space"),
                             ("ALKION_SYNC_SERVER_NAME", "Trailing space "), ("ALKION_SYNC_SERVER_NAME", "Tab\tname"),
                             ("ALKION_SYNC_SERVER_NAME", "n" * 201), ("ALKION_SYNC_SERVER_NAME", "Home #1")):
            old = values.pop(key)
            if invalid is not None:
                values[key] = invalid
            write()
            rejected_validate()
            values[key] = old
        write()
        validate(env, synthetic=True, recovery_path=recovery_path)
        provider = json.loads(registry.read_text())["providers"][0]
        api_environment = config["services"]["api"]["environment"]
        validate_alkion_sync(api_environment, values, provider)
        sync_faults = (("HUB_ALKION_SYNC_OIDC_ISSUER", provider["issuer"].rstrip("/")),
                       ("HUB_ALKION_SYNC_OIDC_ISSUER", provider["issuer"].replace("http://", "https://")),
                       ("HUB_ALKION_SYNC_OIDC_ISSUER", None), ("HUB_ALKION_SYNC_OIDC_CLIENT_ID", "other-client"),
                       ("HUB_ALKION_SYNC_OIDC_CLIENT_ID", None), ("HUB_ALKION_SYNC_SERVER_ID", "other"),
                       ("HUB_ALKION_SYNC_SERVER_NAME", None))
        for key, value in sync_faults:
            faulty = dict(api_environment)
            faulty.pop(key)
            if value is not None:
                faulty[key] = value
            try:
                validate_alkion_sync(faulty, values, provider)
            except ValueError:
                pass
            else:
                raise ValueError("negative sync wiring case unexpectedly accepted")
        try:
            validate(env, synthetic=False, recovery_path=recovery_path, compose_profile="native-workout-v1")
        except ValueError:
            pass
        else:
            raise ValueError("production compose profile override unexpectedly accepted")
        print(f"PASS: alkion-sync-v1 configured, native-workout-v1 rollback, profile mismatch/unknown, "
              f"10 sync server input and {len(sync_faults)} sync wiring rejection cases")
        for key, invalid in (("CT_IPV4", "0.0.0.0"), ("GATE_SUBNET", None), ("GATE_SUBNET", "192.0.2.0/28"), ("GATE_SUBNET", "10.0.0.0/8"),
                             ("GATE_SUBNET", "10.99.0.1/28"), ("GATE_SUBNET", "192.168.100.0/24"), ("API_IMAGE", "public/image:latest"),
                             ("APP_RUNTIME_DB_PASSWORD", values["APP_ADMIN_DB_PASSWORD"]),
                             ("AUTH_IMAGE", "ghcr.io/goauthentik/server:latest"), ("AUTH_IMAGE_ID", "sha256:latest"),
                             ("AUTH_IMAGE", None), ("AUTH_IMAGE_ID", None)):
            old = values.pop(key)
            if invalid is not None:
                values[key] = invalid
            write()
            try:
                validate(env, synthetic=True, recovery_path=recovery_path)
            except (ValueError, KeyError):
                pass
            else:
                raise ValueError("negative policy case unexpectedly accepted")
            values[key] = old
        write()
        print("PASS: unsafe interface, public image, reused-role-secret and missing/unloaded Auth image rejection")
        def image(reference_ids, users=None, failed=()):
            def runner(arguments, **options):
                reference = arguments[-1]
                if reference in failed:
                    return subprocess.CompletedProcess(arguments, 1, "", "")
                document = [{"Id": reference_ids[reference], "Config": {"User": (users or {}).get(reference, "65532:65532")}}]
                return subprocess.CompletedProcess(arguments, 0, json.dumps(document), "")
            return runner
        ids = {values["API_IMAGE"]: values["API_IMAGE_ID"], values["AUTH_IMAGE"]: values["AUTH_IMAGE_ID"]}
        inspect_images(values, {}, image(ids))
        for runner in (image({**ids, values["AUTH_IMAGE"]: "sha256:" + "d" * 64}),
                       image({**ids, values["API_IMAGE"]: "sha256:" + "d" * 64}),
                       image(ids, users={values["API_IMAGE"]: "0:0"}), image(ids, failed=(values["AUTH_IMAGE"],))):
            try:
                inspect_images(values, {}, runner)
            except ValueError:
                pass
            else:
                raise ValueError("unrecorded or unloaded image unexpectedly accepted")
        print("PASS: recorded image IDs checked with docker image inspect (mocked) for API and Auth")
        operator, server, login = (config["services"][name] for name in ("migrate", "api", "auth-server"))
        require(all(operator[key] == server[key] for key in ("networks", "dns", "dns_search", "dns_opt")),
                "operator CLI must share the API's provider path")
        gate = config["networks"]["gate"]
        def gate_with(**changes):
            return {**gate, **changes}
        inside = {"aliases": ["auth-inside"]}
        network_faults = (
            ("services", "migrate", "networks", {"database": None}),
            ("services", "migrate", "networks", {"database": None, "egress": None}),
            ("services", "migrate", "dns", None),
            ("services", "migrate", "dns", ["192.168.100.6"]),
            ("services", "api", "networks", {"database": None}),
            ("services", "api", "networks", {"database": None, "egress": None}),
            ("services", "api", "networks", {**server["networks"], "gate": inside}),
            ("services", "auth-server", "networks", {"database": None, "egress": None, "gate": None}),
            ("services", "auth-server", "networks", {**login["networks"], "egress": inside}),
            ("services", "auth-server", "networks", {**login["networks"], "database": inside}),
            ("services", "auth-server", "networks", {"database": None, "egress": inside, "gate": None}),
            ("services", "auth-worker", "networks", {**login["networks"], "gate": None}),
            ("services", "auth-worker", "hostname", "auth-inside"),
            ("services", "auth-worker", "container_name", "auth-inside"),
            ("services", "api", "extra_hosts", ["auth-inside=192.168.100.6"]),
            *[("services", name, key, value) for name in ("api", "migrate") for key, value in (
                ("dns_search", None), ("dns_opt", None), ("dns_search", ["home.lan"]), ("dns_opt", ["ndots:0"]))],
            ("services", "app-postgres", "networks", {"database": None, "egress": None}),
            ("services", "app-postgres", "networks", {"database": None, "gate": None}),
            ("services", "auth-postgres", "dns", ["192.168.100.5"]),
            ("networks", "database", "internal", False),
            ("networks", "egress", "internal", True),
            ("networks", "extra", None, {}),
            ("networks", "gate", None, gate_with(internal=False)),
            ("networks", "gate", None, gate_with(name="other")),
            ("networks", "gate", None, gate_with(external=True)),
            ("networks", "gate", None, gate_with(driver_opts=None)),
            ("networks", "gate", None, gate_with(driver_opts={**gate["driver_opts"], "com.docker.network.bridge.name": "gate0"})),
            ("networks", "gate", None, gate_with(driver_opts={"com.docker.network.bridge.name": "br-animus-gate"})),
            ("networks", "gate", None, gate_with(ipam={"config": [{"subnet": "10.99.1.0/28"}]})),
        )
        for section, name, key, value in network_faults:
            faulty = json.loads(json.dumps(config))
            target = faulty[section]
            if key is None:
                target[name] = value
            elif value is None:
                target[name].pop(key, None)
            else:
                target[name][key] = value
            try:
                validate_networks(faulty, values)
            except (ValueError, KeyError):
                pass
            else:
                raise ValueError("negative network case unexpectedly accepted")
        print(f"PASS: operator CLI shares the API provider path; {len(network_faults)} network/database-isolation rejection cases")
        rejected = 0
        def reject(services, inputs=values, synthetic=True):
            nonlocal rejected
            try:
                validate_private_mounts(services, inputs, synthetic)
            except (ValueError, KeyError, OSError):
                rejected += 1
            else:
                raise ValueError("negative private-file structural case unexpectedly accepted")
        validate_private_mounts(config["services"], values, synthetic=True)
        other = put("other-policy", placeholder)
        source_link = root / "source-link"
        source_link.symlink_to(policy)
        for name in ("api", "migrate"):
            for variable, target in (("HUB_STRONG_AUTH_POLICY_FILE", POLICY_TARGET), ("HUB_OIDC_TRUST_CONFIG", TRUST_TARGET)):
                for fault in ("missing-env", "wrong-env", "missing-mount", "missing-source", "wrong-source", "symlink-source", "missing-read-only",
                              "writable-mount", "volume-mount", "duplicate-mount", "wrong-user", "file-of-the-other"):
                    services = json.loads(json.dumps(config["services"]))
                    service = services[name]
                    mount = next(v for v in service["volumes"] if v["target"] == target)
                    if fault == "missing-env":
                        service["environment"].pop(variable)
                    elif fault == "wrong-env":
                        service["environment"][variable] = "/run/other-file"
                    elif fault == "missing-mount":
                        service["volumes"].remove(mount)
                    elif fault == "missing-source":
                        mount.pop("source")
                    elif fault == "wrong-source":
                        mount["source"] = str(other)
                    elif fault == "symlink-source":
                        mount["source"] = str(source_link)
                    elif fault == "missing-read-only":
                        mount.pop("read_only")
                    elif fault == "writable-mount":
                        mount["read_only"] = False
                    elif fault == "volume-mount":
                        mount["type"] = "volume"
                    elif fault == "duplicate-mount":
                        service["volumes"].append(dict(mount))
                    elif fault == "wrong-user":
                        service["user"] = "0:0"
                    elif fault == "file-of-the-other":
                        mount["source"] = next(v["source"] for v in config["services"]["migrate" if name == "api" else "api"]["volumes"]
                                               if v["target"] == target)
                    reject(services)
        validate_private_mounts(config["services"], dict(values, STRONG_AUTH_POLICY_FILE=os.path.relpath(policy, ROOT)), synthetic=True)
        if policy.stat().st_uid != API_USER:
            reject(config["services"], synthetic=False)
        link = root / "policy-link"
        directory_path = root / "policy-directory"
        directory_path.mkdir()
        for key in ("OIDC_TRUST_FILE", "STRONG_AUTH_POLICY_FILE", "COMMANDS_OIDC_TRUST_FILE", "COMMANDS_STRONG_AUTH_POLICY_FILE"):
            path = Path(values[key])
            reject(config["services"], {k: value for k, value in values.items() if k != key})
            path.chmod(0o644)
            reject(config["services"])
            path.chmod(0o600)
            link.unlink(missing_ok=True)
            link.symlink_to(path)
            reject(config["services"], dict(values, **{key: str(link)}))
            reject(config["services"], dict(values, **{key: str(directory_path)}))
            kept = path.read_text()
            path.unlink()
            reject(config["services"])
            put(path.name, kept)
        # One file for both would pass each mount check on its own.
        shared = json.loads(json.dumps(config["services"]))
        next(v for v in shared["migrate"]["volumes"] if v["target"] == POLICY_TARGET)["source"] = str(policy)
        reject(shared, dict(values, COMMANDS_STRONG_AUTH_POLICY_FILE=str(policy)))
        print(f"PASS: {rejected} trust and strong-policy env/mount/private-file rejection cases across API and operator")
        address_self_test(values, write, put, validate_now=lambda: validate(env, synthetic=True, recovery_path=recovery_path),
                          files=(registry, commands_registry, policy, commands_policy), old_trust=old_trust, new_trust=new_trust,
                          strong=strong, placeholder=placeholder)


def address_self_test(values, write, put, *, validate_now, files, old_trust, new_trust, strong, placeholder):
    """The old address, the new one, and every state in between."""
    registry, commands_registry, policy, commands_policy = files
    old, new = (trust["providers"][0] for trust in (old_trust, new_trust))
    real_new, real_old = strong(new["issuer"]), strong(old["issuer"])
    public = {"HUB_PUBLIC_ORIGIN": "https://hub.example.org", "ACCOUNT_RETURN_ADDRESS": "https://hub.example.org/account/callback",
              "ALKION_SYNC_OIDC_ISSUER": new["issuer"]}
    bare = {key: value for key, value in old.items() if key not in ("identity_issuer", "connect_to")}
    baseline = dict(values)
    def state(settings, server, commands, server_policy, commands_policy_value):
        values.clear()
        values.update(baseline, **settings)
        write()
        for path, document in ((registry, server), (commands_registry, commands)):
            put(path.name, {"version": 1, "providers": [document]} if isinstance(document, dict) and "issuer" in document else document)
        put(policy.name, server_policy)
        put(commands_policy.name, commands_policy_value)
    def accepted(*arguments):
        state(*arguments)
        return validate_now()
    callback = {"ACCOUNT_RETURN_ADDRESS": public["ACCOUNT_RETURN_ADDRESS"]}
    before = ({}, old, old, placeholder, placeholder)
    after = (public, new, old, real_new, real_old)
    accepted(*before)
    accepted({}, bare, bare, placeholder, placeholder)  # The server image from before.
    accepted(callback, old, old, placeholder, placeholder)  # The login knows the address first.
    composed = accepted(*after)["services"]
    require(composed["api"]["environment"]["HUB_ALKION_SYNC_OIDC_ISSUER"] == new["issuer"]
            and composed["api"]["environment"]["HUB_PUBLIC_ORIGIN"] == public["HUB_PUBLIC_ORIGIN"]
            and composed["migrate"]["environment"]["HUB_ALKION_SYNC_OIDC_ISSUER"] == old["issuer"]
            and "HUB_PUBLIC_ORIGIN" not in composed["migrate"]["environment"]
            and all(composed[name]["environment"]["HUB_OIDC_PRIVATE_HTTP_ORIGIN"] == "http://auth.lan" for name in PROVIDER_CLIENTS),
            "the API must speak for the new address and the commands for the old one")
    for start in ("2026-12-23T10:00:00.5Z", "2026-12-23T11:00:00+01:00"):  # The server reads these too.
        accepted(public, new, old, {**real_new, "authentication_not_before": start}, {**real_old, "authentication_not_before": start})
    faults = []
    def fault(base, **changes):
        names = ("settings", "server", "commands", "server_policy", "commands_policy")
        parts = dict(zip(names, base))
        faults.append(tuple(changes.get(name, parts[name]) for name in names))
    def without(document, *keys):
        return {key: value for key, value in document.items() if key not in keys}
    # Each part of the switch left out, each part done too early.
    for index, name in enumerate(("settings", "server", "commands", "server_policy", "commands_policy")):
        if before[index] != after[index]:
            fault(after, **{name: before[index]})
            fault(before, **{name: after[index]})
    fault(after, server_policy=placeholder, commands_policy=placeholder)
    fault(before, server_policy=real_old, commands_policy=real_old)
    fault(before, server=new, commands=new)
    fault(after, commands=new, commands_policy=real_new)
    for key in public:
        fault(after, settings=without(public, key))
        if key != "ACCOUNT_RETURN_ADDRESS":
            fault(before, settings={key: public[key]})
    for key, value in (("HUB_PUBLIC_ORIGIN", "http://hub.example.org"), ("HUB_PUBLIC_ORIGIN", "https://hub.example.org/"), ("HUB_PUBLIC_ORIGIN", "https://hub.example.com"),
                       ("HUB_PUBLIC_ORIGIN", "https://example.org"), ("HUB_PUBLIC_ORIGIN", "https://hub.example.org:443"), ("HUB_PUBLIC_ORIGIN", "https://hub.home.lan"),
                       ("ACCOUNT_RETURN_ADDRESS", "https://hub.example.com/account/callback"), ("ACCOUNT_RETURN_ADDRESS", "https://hub.example.org/account/callback/"),
                       ("ACCOUNT_RETURN_ADDRESS", "https://hub.example.org/account"), ("ALKION_SYNC_OIDC_ISSUER", old["issuer"]),
                       ("ALKION_SYNC_OIDC_ISSUER", new["issuer"].rstrip("/")), ("ALKION_SYNC_OIDC_ISSUER", new["issuer"].replace("example.org", "example.com"))):
        fault(after, settings={**public, key: value})
    for wrong in ("http://hub.example.org/account/callback", "https://hub.example.org/account", "https://auth.example.org/account/callback"):
        fault(before, settings={"ACCOUNT_RETURN_ADDRESS": wrong})
    # The registry: each address of its own, and no empty or null extra setting.
    for key in new:
        fault(after, server=without(new, key))
        if old[key] != new[key]:
            fault(after, server={**new, key: old[key]})
            fault(before, server={**old, key: new[key]}, commands={**old, key: new[key]})
        fault(after, commands=without(old, key))
        fault(after, server={**new, key: ""})
        fault(after, server={**new, key: None})
        fault(before, server={**old, key: None}, commands={**old, key: None})
    for key, value in (("identity_issuer", new["issuer"]), ("identity_issuer", "http://auth.lan/application/o/other/"), ("connect_to", "http://auth-server:9000"),
                       ("connect_to", "https://auth-inside:9000"), ("connect_to", "http://auth-inside:9000/"), ("client_id", "other"), ("extra", "x")):
        fault(after, server={**new, key: value})
        fault(after, commands={**old, key: value})
        fault(before, server={**old, key: value}, commands={**old, key: value})
    for extra in ("identity_issuer", "connect_to"):
        fault(before, server=without(old, extra), commands=without(old, extra))
        fault(before, server=without(old, extra))
    fault(before, server=bare)
    fault(before, commands=bare)
    fault(after, commands=bare)
    fault(after, server=without(new, "identity_issuer", "connect_to"))
    fault(after, server={"version": 1, "providers": [new, old]})
    fault(after, server={"version": 1, "providers": []})
    # The policies: their own provider, one proof for both.
    for key, value in (("policy_id", "other-real-v1"), ("authentication_not_before", "2026-12-23T10:00:01Z"), ("qualification_sha256", "8" * 64), ("client_id", "other"),
                       ("version", 2), ("extra", "x"), ("qualification_sha256", ""), ("authentication_not_before", "yesterday")):
        fault(after, server_policy={**real_new, key: value})
        fault(after, commands_policy={**real_old, key: value})
        fault(before, commands_policy={**placeholder, key: value})
    # What the server refuses, wrong in both files so that they still agree.
    for key, wrong in (("policy_id", ("", "-real", ".real", "re al", "real\n", "r\u00e9al", "a/b", "x" * 129, 5)),
                       ("authentication_not_before", ("", "2026-12-23", "2026-12-23T10:00:00", "2026-12-23 10:00:00Z", "2026-12-23T10:00:00z", "2026-02-30T10:00:00Z",
                                                      "2026-13-01T10:00:00Z", "2026-12-23T24:00:00Z", "2026-12-23T10:60:00Z", "2026-12-23T10:00:60Z", "2026-12-23T10:00:00+0100",
                                                      "1970-01-01T00:00:00Z", "1969-12-31T23:59:59Z", "0001-01-01T00:00:00Z", "2026-12-23T10:00:00Z\n", 1798000000)),
                       ("qualification_sha256", ("9" * 63, "9" * 65, "A" * 64, "9" * 63 + "g", "9" * 64 + "\n", 9)), ("version", ("1", True, 1.0, None))):
        for value in wrong:
            fault(after, server_policy={**real_new, key: value}, commands_policy={**real_old, key: value})
    for wrong in ("-never-emitted", "never-emitted\n"):
        fault(before, server_policy={**placeholder, "policy_id": wrong}, commands_policy={**placeholder, "policy_id": wrong})
    twice = json.dumps(real_new).replace('{"version": 1', '{"version": 1, "version": 1')
    fault(after, server_policy=twice)
    fault(after, server_policy=real_old)
    fault(after, commands_policy=real_new)
    fault(after, server_policy="not JSON")
    for number, arguments in enumerate(faults):
        state(*arguments)
        try:
            validate_now()
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        raise ValueError(f"half-way state {number} unexpectedly accepted")
    # A label the login never sends, the same in both files: refused by name, without the value.
    for wrong in ("synthetic-real-v1", real_new["policy_id"][:-1], real_new["policy_id"] + "0", real_new["policy_id"].upper()):
        state(public, new, old, {**real_new, "policy_id": wrong}, {**real_old, "policy_id": wrong})
        try:
            validate_now()
        except Refused as reason:
            require(str(reason) == "STRONG_AUTH_POLICY_FILE: policy_id is not the label that the login's setup sends", "wrong refusal of a policy label")
            continue
        raise ValueError("a policy label that the login never sends was accepted")
    sign_in_self_test(values, state, validate_now, public, before, after)
    # And settings that Compose could get wrong on its own.
    config = accepted(*after)
    documents = (new, old, real_new, real_old)
    validate_address(config["services"], values, *documents)
    wiring = [("migrate", "HUB_PUBLIC_ORIGIN", public["HUB_PUBLIC_ORIGIN"]), ("migrate", "HUB_ALKION_SYNC_OIDC_ISSUER", new["issuer"]),
              ("auth-worker", "ANIMUS_ACCOUNT_RETURN_ADDRESS", ""), ("auth-server", "ANIMUS_ACCOUNT_RETURN_ADDRESS", None), ("api", "HUB_PUBLIC_ORIGIN", "")]
    for name in PROVIDER_CLIENTS:
        wiring += [(name, "HUB_OIDC_PRIVATE_HTTP_ORIGIN", None), (name, "HUB_OIDC_PRIVATE_HTTP_ORIGIN", "https://auth.example.org"),
                   (name, "HUB_OIDC_BROWSER_ORIGIN", "https://auth.example.org"), (name, "HUB_OIDC_BROWSER_ORIGIN", "")]
    for name, key, value in wiring:
        services = json.loads(json.dumps(config["services"]))
        services[name]["environment"].pop(key, None)
        if value is not None:
            services[name]["environment"][key] = value
        try:
            validate_address(services, values, *documents)
        except (ValueError, KeyError):
            continue
        raise ValueError("negative address wiring case unexpectedly accepted")
    accepted(*before)
    print(f"PASS: old address (3 forms) and new address accepted; {len(faults)} half-way states and {len(wiring)} wiring faults refused")


def sign_in_self_test(values, state, validate_now, public, before, after):
    """How the app signs in: without the line as before, and each wrong state by its reason."""
    def given():
        services = validate_now()["services"]
        require("HUB_ALKION_SYNC_SIGN_IN" not in services["migrate"]["environment"], "the commands got the app's way to sign in")
        return services["api"]["environment"]["HUB_ALKION_SYNC_SIGN_IN"]
    def with_way(base, way):
        return ({**base[0], "ALKION_SYNC_SIGN_IN": way}, *base[1:])
    code = with_way(after, "oidc_code")
    for arguments, way in ((before, "oidc"), (after, "oidc"), (with_way(before, "oidc"), "oidc"), (with_way(after, "oidc"), "oidc"), (code, "oidc_code")):
        state(*arguments)
        require(given() == way, "the server got another way to sign in than the settings say")
    def changed(index, value):
        return (*code[:index], value, *code[index + 1:])
    word, address = "ALKION_SYNC_SIGN_IN must be oidc or oidc_code", "ALKION_SYNC_SIGN_IN=oidc_code needs the public address"
    placeholder = "ALKION_SYNC_SIGN_IN=oidc_code needs the real strong policy, not the placeholder"
    other = "ALKION_SYNC_SIGN_IN=oidc_code needs a strong policy for the sync's own login and client"
    real = after[3]
    faults = [(with_way(base, wrong), word) for base in (before, after) for wrong in ("steps", "none", "OIDC", "oidc-code", "oidc_code ", "oidc,oidc_code", "true")]
    faults += [(with_way(before, "oidc_code"), address),
               (changed(0, {key: value for key, value in code[0].items() if key != "HUB_PUBLIC_ORIGIN"}), address),
               (changed(3, before[3]), placeholder), (changed(3, {key: value for key, value in real.items() if key != "policy_id"}), placeholder),
               (changed(3, {**real, "client_id": "other"}), other), (changed(3, {key: value for key, value in real.items() if key != "client_id"}), other),
               (changed(3, {**real, "issuer": before[1]["issuer"]}), other), (changed(3, {**real, "issuer": real["issuer"].replace("alkion-lan", "other")}), other)]
    for arguments, reason in faults:
        state(*arguments)
        try:
            validate_now()
        except Refused as refusal:
            require(str(refusal) == reason, "wrong refusal of the app's way to sign in: " + str(refusal))
            continue
        raise ValueError("a wrong way for the app to sign in was accepted")
    # An empty value never counts as "not set", and Compose can't hand over something else.
    state(*with_way(after, ""))
    try:
        validate_now()
    except Refused:
        pass
    else:
        raise ValueError("an empty way to sign in was accepted")
    state(*code)
    services = validate_now()["services"]
    api, operator = (services[name]["environment"] for name in ("api", "migrate"))
    validate_sign_in(api, operator, values, real)
    wiring = [({**api, "HUB_ALKION_SYNC_SIGN_IN": "oidc"}, operator), ({key: value for key, value in api.items() if key != "HUB_ALKION_SYNC_SIGN_IN"}, operator),
              (api, {**operator, "HUB_ALKION_SYNC_SIGN_IN": "oidc_code"}), ({**api, "HUB_PUBLIC_ORIGIN": ""}, operator), ({**api, "HUB_ALKION_SYNC_OIDC_CLIENT_ID": "other"}, operator)]
    for pair in wiring:
        try:
            validate_sign_in(*pair, values, real)
        except Refused:
            continue
        raise ValueError("a wrong wiring of the app's way to sign in was accepted")
    state(*after)
    print(f"PASS: the app's sign-in: no line, oidc and oidc_code accepted; {len(faults) + 1} wrong settings and {len(wiring)} wiring faults refused")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--inspect-image", action="store_true")
    parser.add_argument("--self-test", action="store_true", help="disposable synthetic config only; no daemon needed")
    args = parser.parse_args()
    try:
        if args.self_test:
            self_test()
        else:
            validate(args.env_file.resolve(), inspect_image=args.inspect_image)
    except Refused as reason:
        # A fixed text of this file, never a value.
        print(f"FAIL: private configuration did not pass policy: {reason}")
        raise SystemExit(1)
    except (ValueError, KeyError, OSError, TypeError, AttributeError, StopIteration):
        # Never emit values, rendered config, command stderr, passwords or tokens.
        print("FAIL: private configuration did not pass policy; inspect inputs locally without exporting secrets")
        raise SystemExit(1)
