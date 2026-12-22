#!/usr/bin/env python3
"""Secret-safe Compose/identity policy validation; never starts containers."""
import argparse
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


def require(ok, message):
    if not ok:
        raise ValueError(message)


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


def validate_strong_policy(services, values, synthetic=False):
    # Only file and deployment structure belong here. Private policy contents,
    # qualification and actual strong-owner proof remain commissioning gates.
    require(values.get("STRONG_AUTH_POLICY_FILE"), "private strong-policy file path required")
    path = Path(values["STRONG_AUTH_POLICY_FILE"])
    if not path.is_absolute():
        path = ROOT / path
    require(path.is_file() and not path.is_symlink(), "private regular strong-policy file required")
    require(stat.S_IMODE(path.stat().st_mode) == 0o600, "strong-policy file must have mode 0600")
    if not synthetic:
        require(path.stat().st_uid == 65532, "strong-policy file must be readable by UID 65532")
    for name in ("api", "migrate"):
        service = services[name]
        require(service.get("user") == "65532:65532", "API and operator must use UID/GID 65532")
        require(service.get("environment", {}).get("HUB_STRONG_AUTH_POLICY_FILE") == POLICY_TARGET,
                "API and operator must select the fixed strong-policy path")
        mounts = [v for v in service.get("volumes", []) if v.get("target") == POLICY_TARGET]
        require(len(mounts) == 1, "API and operator require exactly one strong-policy mount")
        mount = mounts[0]
        source = Path(mount["source"])
        require(mount.get("type") == "bind" and mount.get("read_only") is True
                and not source.is_symlink() and source.resolve() == path.resolve(),
                "API and operator must bind the same configured strong-policy file read-only")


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
    # operator CLI that verifies owner tokens online, has the API's provider path.
    networks = config.get("networks", {})
    require(set(networks) == {"database", "egress"}, "unexpected Compose network")
    require(networks["database"].get("internal") is True and not networks["egress"].get("internal"),
            "database network must be internal and egress the only routed network")
    for name, service in config["services"].items():
        attached = set(service.get("networks") or {})
        if name.endswith("postgres"):
            require(attached == {"database"} and not service.get("dns"), "databases must stay internal-only")
        else:
            require(attached == {"database", "egress"} and service.get("dns") == [values["PRIVATE_DNS_IPV4"]],
                    "API, operator CLI and Auth require the database network plus private-resolver egress")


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
    validate_strong_policy(services, values, synthetic)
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
            require(service["environment"]["AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS"] == values["PROXY_IPV4"] + "/32",
                    "Auth may trust only the central proxy")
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
    require(api["environment"].get("HUB_OIDC_PRIVATE_HTTP_ORIGIN") == "http://" + hostname,
            "private HTTP opt-in must equal the exact configured LAN login origin")
    require(api.get("profiles") == ["commissioning"] and services["migrate"].get("profiles") == ["operator"],
            "API/migration require deliberate commissioning/operator selection")
    require(api.get("user") == "65532:65532" and api.get("read_only") and api.get("pull_policy") == "never",
            "API must use the read-only privately loaded non-root image")
    for flag in ("HUB_TRAINING_SUMMARY_READS_ENABLED", "HUB_TRAINING_SUMMARY_WORKERS_ENABLED", "HUB_USER_WORKOUT_PURGE_ENABLED"):
        require(api["environment"].get(flag) == "false", "summary/purge capabilities must remain disabled")
    require("animus_runtime:" in api["environment"]["HUB_DATABASE_URL"] and
            "animus_admin:" in services["migrate"]["environment"]["HUB_DATABASE_URL"],
            "migration and runtime database roles must differ")
    mount = next(v for v in api["volumes"] if v["target"] == "/run/animus/oidc-trust.json")
    registry_path = Path(mount["source"])
    require(mount.get("read_only") and registry_path.is_file() and not registry_path.is_symlink(), "private regular read-only OIDC registry required")
    require(registry_path.stat().st_mode & 0o077 == 0, "OIDC registry must have mode 0600")
    if not synthetic:
        require(registry_path.stat().st_uid == 65532, "OIDC registry must be readable by API UID 65532")
    registry = json.loads(registry_path.read_text())
    require(registry.get("version") == 1 and len(registry.get("providers", [])) == 1,
            "exactly one deliberately qualified provider required")
    provider = registry["providers"][0]
    issuer = provider["issuer"]
    require(provider["client_id"] == "alkion-lan" and issuer == "http://" + hostname + "/application/o/alkion-lan/",
            "registry must match the approved LAN commissioning provider")
    require(re.fullmatch(r"http://" + re.escape(hostname) + r"/application/o/[a-z0-9-]+/", issuer), "issuer must use the canonical login host/path")
    require(provider["profile"] == PROFILE and provider["client_id"] == provider["audience"], "unsupported trust profile/audience")
    require(provider["discovery_url"] == issuer + ".well-known/openid-configuration" and
            provider["jwks_uri"] == issuer + "jwks/" and
            provider["userinfo_endpoint"] == "http://" + hostname + "/application/o/userinfo/", "provider endpoint mismatch")
    validate_alkion_sync(api["environment"], values, provider)
    if inspect_image:
        inspect_images(values, clean_env)
    print("PASS: secret-safe Compose, exact OIDC and shared strong-policy wiring (no proof/runtime qualification)")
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
        trust = json.loads((ROOT / "oidc-trust.json.example").read_text().replace("REPLACE_APPROVED_SLUG", "alkion-lan").replace("REPLACE_APPROVED_CLIENT_ID", "alkion-lan"))
        registry = root / "oidc.json"
        registry.write_text(json.dumps(trust))
        registry.chmod(0o600)
        policy = root / "strong-policy"
        policy.write_text("opaque synthetic structural input; not a qualified policy\n")
        policy.chmod(0o600)
        values = dict(CT_IPV4="192.168.100.20", PROXY_IPV4="192.168.100.12", PRIVATE_DNS_IPV4="192.168.100.5",
                      LOGIN_FQDN="auth.lan", API_IMAGE="local/animus-api:sha-" + "a" * 40,
                      API_IMAGE_ID="sha256:" + "b" * 64, AUTH_IMAGE="local/animus-auth:synthetic",
                      AUTH_IMAGE_ID="sha256:" + "c" * 64, OIDC_TRUST_FILE=str(registry), STRONG_AUTH_POLICY_FILE=str(policy),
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
        for key, invalid in (("CT_IPV4", "0.0.0.0"), ("API_IMAGE", "public/image:latest"),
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
        require(set(config["services"]["migrate"]["networks"]) == set(config["services"]["api"]["networks"])
                and config["services"]["migrate"]["dns"] == config["services"]["api"]["dns"],
                "operator CLI must share the API's provider path")
        network_faults = (
            ("services", "migrate", "networks", {"database": None}),
            ("services", "migrate", "dns", None),
            ("services", "migrate", "dns", ["192.168.100.6"]),
            ("services", "api", "networks", {"database": None}),
            ("services", "app-postgres", "networks", {"database": None, "egress": None}),
            ("services", "auth-postgres", "dns", ["192.168.100.5"]),
            ("networks", "database", "internal", False),
            ("networks", "egress", "internal", True),
            ("networks", "extra", None, {}),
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
        def reject(services, inputs=values):
            nonlocal rejected
            try:
                validate_strong_policy(services, inputs, synthetic=True)
            except (ValueError, KeyError, OSError):
                rejected += 1
            else:
                raise ValueError("negative strong-policy structural case unexpectedly accepted")
        other = root / "other-policy"
        other.write_text("different opaque structural input\n")
        other.chmod(0o600)
        source_link = root / "source-link"
        source_link.symlink_to(policy)
        for name in ("api", "migrate"):
            for fault in ("missing-env", "wrong-env", "missing-mount", "missing-source", "wrong-source", "symlink-source", "missing-read-only",
                          "writable-mount", "volume-mount", "duplicate-mount", "wrong-user"):
                services = json.loads(json.dumps(config["services"]))
                service = services[name]
                mount = next(v for v in service["volumes"] if v["target"] == POLICY_TARGET)
                if fault == "missing-env":
                    service["environment"].pop("HUB_STRONG_AUTH_POLICY_FILE")
                elif fault == "wrong-env":
                    service["environment"]["HUB_STRONG_AUTH_POLICY_FILE"] = "/run/other-policy"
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
                reject(services)
        validate_strong_policy(config["services"], dict(values, STRONG_AUTH_POLICY_FILE=os.path.relpath(policy, ROOT)), synthetic=True)
        if policy.stat().st_uid != 65532:
            try:
                validate_strong_policy(config["services"], values)
            except ValueError:
                rejected += 1
            else:
                raise ValueError("wrong strong-policy file owner unexpectedly accepted")
        reject(config["services"], {key: value for key, value in values.items() if key != "STRONG_AUTH_POLICY_FILE"})
        policy.chmod(0o644)
        reject(config["services"])
        policy.chmod(0o600)
        link = root / "policy-link"
        link.symlink_to(policy)
        reject(config["services"], dict(values, STRONG_AUTH_POLICY_FILE=str(link)))
        directory_path = root / "policy-directory"
        directory_path.mkdir()
        reject(config["services"], dict(values, STRONG_AUTH_POLICY_FILE=str(directory_path)))
        policy.unlink()
        reject(config["services"])
        print(f"PASS: {rejected} strong-policy env/mount/private-file rejection cases across API and operator")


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
    except (ValueError, KeyError, OSError, json.JSONDecodeError, StopIteration):
        # Never emit values, rendered config, command stderr, passwords or tokens.
        print("FAIL: private configuration did not pass policy; inspect inputs locally without exporting secrets")
        raise SystemExit(1)
