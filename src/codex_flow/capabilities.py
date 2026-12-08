"""Installed CLI metadata and bounded, no-turn read-only protocol queries."""
import asyncio
from collections.abc import Mapping
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import sysconfig
import tomllib

from .contracts import CapabilityReport, Launcher, RunConfig
from .process import private_capture


SUPPORTED_VERSION = "0.172.0"
_METADATA_LIMIT = 4 * 1024 * 1024
_BASE_ENV = {"HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
             "PROGRAMFILES", "PROGRAMFILES(X86)", "SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TMP", "TEMP",
             "USERNAME", "USERDOMAIN", "COMSPEC", "CODEX_HOME", "LANG", "LC_ALL",
             "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
_ROUTE_ENV = {"OPENAI_BASE_URL", "OPENAI_API_BASE", "CODEX_PROFILE", "CODEX_MODEL_PROVIDER",
              "CHATGPT_BASE_URL", "CODEX_EXEC_SERVER_URL", "CODEX_CONFIG_PROFILE", "CODEX_CONFIG_PROFILE_V2"}
_ROUTE_FIELDS = {"profile", "chatgpt_base_url", "openai_base_url", "forced_login_method", "forced_chatgpt_workspace_id"}
_ISOLATED_FEATURES = ("hooks", "multi_agent", "multi_agent_v2", "apps", "plugins", "browser_use", "computer_use")


class Unavailable(ValueError):
    """Only controller-defined public categories may be reported."""

    def __init__(self, category, *, process_result=None):
        super().__init__(category)
        self.process_result = process_result


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stage_environment(source):
    env = {}
    for key, value in source.items():
        upper = key.upper()
        if upper in _ROUTE_ENV and value:
            raise Unavailable("unapproved-auth-route")
        if upper in _BASE_ENV:
            if upper in env:
                raise Unavailable("ambiguous-environment")
            env[upper] = value
    return env


def _small_file(path):
    with path.open("rb") as stream:
        data = stream.read(_METADATA_LIMIT + 1)
    if len(data) > _METADATA_LIMIT:
        raise Unavailable("discovery-unavailable")
    return data.decode("utf-8")


def discover_launcher(env) -> Launcher:
    """Resolve the npm command to its matching packaged native executable, never a shell shim."""
    arch = {"win-amd64": ("x64", "x86_64"), "win-arm64": ("arm64", "aarch64")}.get(sysconfig.get_platform())
    if os.name != "nt" or arch is None:
        raise Unavailable("ownership-unsupported")
    cpu, target = arch
    component = f"@openai/codex-win32-{cpu}"
    native_paths = []
    for entry in env.get("PATH", "").split(os.pathsep):
        location = Path(entry)
        if not location.is_absolute():
            continue
        if (location / "codex.exe").is_file():
            native_paths.append(location / "codex.exe")
        if not any((location / n).is_file() for n in ("codex.cmd", "codex.ps1")):
            continue
        package = location / "node_modules/@openai/codex"
        try:
            manifest = json.loads(_small_file(package / "package.json"))
            version = manifest["version"]
            if (manifest["name"] != "@openai/codex" or not isinstance(version, str)
                    or manifest["bin"]["codex"] != "bin/codex.js"
                    or manifest["optionalDependencies"][component] != f"npm:@openai/codex@{version}-win32-{cpu}"):
                raise Unavailable("discovery-unavailable")
            roots = (package / "node_modules" / component, location / "node_modules" / component)
            native = next((root for root in roots if (root / "package.json").is_file()), None)
            if native is None:
                raise Unavailable("discovery-unavailable")
            vendor = json.loads(_small_file(native / "package.json"))
            if (vendor["name"] != "@openai/codex" or vendor["version"] != f"{version}-win32-{cpu}"
                    or vendor["os"] != ["win32"] or vendor["cpu"] != [cpu]):
                raise Unavailable("discovery-unavailable")
            exe = (native / f"vendor/{target}-pc-windows-msvc/bin/codex.exe").resolve(strict=True)
            return Launcher(exe, file_digest(exe), version)
        except (OSError, KeyError, TypeError, ValueError):
            raise Unavailable("discovery-unavailable") from None
    if native_paths:
        from .windows_job import product_version
        try:
            executable = native_paths[0].resolve(strict=True)
            return Launcher(executable, file_digest(executable), product_version(executable))
        except OSError:
            pass
    raise Unavailable("discovery-unavailable")


def check_route(settings, *, resolved=False):
    if not isinstance(settings, dict):
        raise Unavailable("discovery-unavailable")
    providers = settings.get("model_providers") or {}
    fields = _ROUTE_FIELDS - ({'chatgpt_base_url'} if resolved else set())
    if (any(settings.get(k) is not None for k in fields)
            or (resolved and settings.get('chatgpt_base_url') not in
                (None, 'https://chatgpt.com/backend-api/'))
            or settings.get("model_provider") not in (None, "openai")
            or not isinstance(providers, dict) or "openai" in providers):
        raise Unavailable("unapproved-auth-route")


def _toml_if_present(path):
    try:
        return tomllib.loads(_small_file(path))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise Unavailable("discovery-unavailable") from None


def local_inventory(cwd, env):
    home = env.get("CODEX_HOME")
    if home is None:
        user_home = env.get("USERPROFILE") or env.get("HOME")
        if not user_home:
            raise Unavailable("discovery-unavailable")
        home = Path(user_home) / ".codex"
    home = Path(home)
    if not home.is_absolute():
        raise Unavailable("discovery-unavailable")
    executor = _toml_if_present(home / "environments.toml")
    if (executor.get("default") not in (None, "local") or executor.get("include_local", True) is not True
            or executor.get("environments")):
        raise Unavailable("nonlocal-executor")
    paths = [home / "config.toml"]
    if "PROGRAMDATA" in env:
        paths.extend(Path(env["PROGRAMDATA"]) / "OpenAI/Codex" / name
                     for name in ("config.toml", "managed_config.toml", "requirements.toml"))
    root = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), cwd)
    current = cwd
    while True:
        paths.append(current / ".codex/config.toml")
        if current == root:
            break
        current = current.parent
    servers = set()
    for path in dict.fromkeys(paths):
        settings = _toml_if_present(path)
        check_route(settings)
        if path.name == "requirements.toml" and "allowed_approvals_reviewers" in settings:
            reviewers = settings["allowed_approvals_reviewers"]
            if not isinstance(reviewers, list) or "user" not in reviewers:
                raise Unavailable("managed-policy-conflict")
        servers.update(server_names(settings))
    return servers


def server_names(settings):
    servers = settings.get("mcp_servers", {})
    if not isinstance(servers, dict) or any(not isinstance(k, str) or not k for k in servers):
        raise Unavailable("discovery-unavailable")
    return set(servers)


def worker_controls(servers, *, allow_shell_tool=False):
    flags = []
    if allow_shell_tool:
        flags.extend(("--enable", "shell_tool"))
    disabled = list(_ISOLATED_FEATURES)
    if not allow_shell_tool:
        disabled.append("shell_tool")
    for feature in disabled:
        flags.extend(("--disable", feature))
    for setting in ('approval_policy="never"', 'approvals_reviewer="user"', "agents.enabled=false",
                    "allow_login_shell=false", 'web_search="disabled"', "notify=[]",
                    "sandbox_workspace_write.writable_roots=[]", "sandbox_workspace_write.network_access=false",
                    "sandbox_workspace_write.exclude_tmpdir_env_var=true", "sandbox_workspace_write.exclude_slash_tmp=true"):
        flags.extend(("-c", setting))
    if servers:
        # The release splits dotted override keys literally. An inline table
        # preserves names with periods or quotes while merging individual enables.
        entries = ",".join(json.dumps(name, ensure_ascii=False) + "={enabled=false}" for name in sorted(servers))
        flags.extend(("-c", "mcp_servers={" + entries + "}"))
    return flags


def isolated_controls_summary(cwd: Path, env: Mapping[str, str], *, servers: set[str] | None = None) -> dict[str, tuple[str, ...]]:
    """Return read-only summary of isolated features and disabled MCP server names."""
    resolved_servers = local_inventory(cwd, env) if servers is None else servers
    return {
        "disabled_features": _ISOLATED_FEATURES,
        "disabled_mcp_servers": tuple(sorted(resolved_servers)),
    }


async def verify_launcher(launcher, cwd, env, cancel_event):
    if launcher.version != SUPPORTED_VERSION:
        raise Unavailable("unsupported-cli-version")
    try:
        match = launcher.executable.is_absolute() and file_digest(launcher.executable) == launcher.sha256
    except OSError:
        match = False
    if not match:
        raise Unavailable("launcher-changed")
    result, stdout, _ = await private_capture([str(launcher.executable), "--version"], cwd, 5, env=env,
                                              cancel_event=cancel_event)
    if result.error:
        raise Unavailable(result.error, process_result=result)
    if stdout.strip() != f"codex-cli {launcher.version}".encode("ascii"):
        raise Unavailable("launcher-changed")


async def verify_login(prefix, cwd, env, cancel_event=None):
    result, stdout, stderr = await private_capture([*prefix, "login", "status"], cwd, 5,
                                                  env=env, cancel_event=cancel_event)
    if result.error in {"cancelled", "timeout", "ownership-unconfirmed", "process-identity-unavailable", "process-status-unavailable"}:
        raise Unavailable(result.error, process_result=result)
    if result.error or stdout.strip() or stderr.splitlines() != [b"Logged in using ChatGPT"]:
        raise Unavailable("subscription-auth-required")


def pin_credential_store(prefix, effective):
    store = effective.get("cli_auth_credentials_store")
    if store is None:
        return prefix
    if store not in ("auto", "ephemeral", "file", "keyring"):
        raise Unavailable("unapproved-auth-route")
    return [*prefix, "-c", "cli_auth_credentials_store=" + json.dumps(store)]


async def metadata(prefix, cwd, env, *, catalog=False, include_hidden=True, cancel_event=None):
    # Only initialization and read requests exist in this client.
    config = {}
    pairs = set()
    requirements = None

    def exchange(stdin, raw_stdout):
        nonlocal requirements
        remaining = _METADATA_LIMIT
        def unique_members(pairs):
            value = {}
            for key, member in pairs:
                if key in value:
                    raise ValueError("duplicate metadata member")
                value[key] = member
            return value

        def invalid_constant(_):
            raise ValueError("invalid metadata constant")

        with stdin, io.BufferedReader(raw_stdout) as stdout:
            def send(payload):
                stdin.write(json.dumps(payload).encode("utf-8") + b"\n")

            def request(ident, method, params=None):
                nonlocal remaining
                payload = {"method": method, "id": ident}
                if params is not None:
                    payload["params"] = params
                send(payload)
                while remaining > 0:
                    line = stdout.readline(remaining + 1)
                    remaining -= len(line)
                    if not line.endswith(b"\n") or remaining < 0:
                        break
                    response = json.loads(line.decode("utf-8"), object_pairs_hook=unique_members,
                                          parse_constant=invalid_constant)
                    if not isinstance(response, dict):
                        break
                    if (set(response) <= {"method", "params", "emittedAtMs"} and
                            ('emittedAtMs' not in response or
                             (type(response['emittedAtMs']) is int and response['emittedAtMs'] >= 0)) and
                            isinstance(response.get("method"), str)
                            and response["method"] and (response.get("params") is None
                                                        or isinstance(response["params"], (dict, list)))):
                        continue
                    if (set(response) == {"id", "result"} and type(response["id"]) is int
                            and response["id"] == ident and isinstance(response["result"], dict)):
                        return response["result"]
                    break
                raise ValueError("invalid metadata response")

            request(1, "initialize", {"clientInfo": {"name": "codex-flow", "title": "codex-flow", "version": "0.1.0"}})
            send({"method": "initialized", "params": {}})
            effective = request(2, "config/read", {"cwd": str(cwd), "includeLayers": False})["config"]
            if not isinstance(effective, dict):
                raise ValueError("invalid effective config")
            config.update(effective)
            requirements = request(3, "configRequirements/read")["requirements"]
            if requirements is not None and not isinstance(requirements, dict):
                raise ValueError("invalid managed requirements")
            if catalog:
                check_route(config, resolved=True)
                cursor = None
                for i in range(8):
                    page = request(4 + i, "model/list", {"limit": 100, "cursor": cursor, "includeHidden": include_hidden,
                                                         "modelProvider": "openai"})
                    for model in page["data"]:
                        for effort in model["supportedReasoningEfforts"]:
                            pair = (model["model"], effort["reasoningEffort"])
                            if not all(isinstance(item, str) and item for item in pair):
                                raise ValueError("invalid model catalog")
                            pairs.add(pair)
                    cursor = page["nextCursor"]
                    if cursor is None:
                        break
                else:
                    raise ValueError("model catalog pagination limit")

    server_env = {**env, "CODEX_INTERNAL_APP_SERVER_REMOTE_CONTROL_DISABLED": "1"}
    result, _, _ = await private_capture([*prefix, "app-server"], cwd, 8, env=server_env, cancel_event=cancel_event,
                                         exchange=exchange)
    if result.error:
        if result.error in {"cancelled", "ownership-unconfirmed", "process-identity-unavailable", "process-status-unavailable"}:
            raise Unavailable(result.error, process_result=result)
        raise Unavailable("discovery-unavailable")
    check_route(config, resolved=True)
    return config, requirements, tuple(sorted(pairs))


def probe_environment(repo: Path, config: RunConfig, live: bool = False, *, include_hidden=True) -> CapabilityReport:
    repo = repo.resolve()
    candidates = {(c.model, c.effort): c for role in config.roles.values() for c in (*role.normal, *role.strong)}
    report = CapabilityReport(candidates=tuple(replace(c, status="unverified", evidence=None)
                                               for _, c in sorted(candidates.items())),
                              config_revision_hash=config.revision_hash)
    try:
        if repo.parts != config.repo.parts:
            raise Unavailable("config-repo-mismatch")
        env = stage_environment(os.environ)
        launcher = discover_launcher(env)
        report = replace(report, launcher=launcher, cli_version=launcher.version)
        if launcher.version != SUPPORTED_VERSION:
            raise Unavailable("unsupported-cli-version")
        servers = local_inventory(repo, env)
        summary = isolated_controls_summary(repo, env, servers=servers)
        report = replace(
            report,
            disabled_features=summary["disabled_features"],
            disabled_mcp_servers=summary["disabled_mcp_servers"],
        )
        if live:
            async def read_metadata():
                await verify_launcher(launcher, repo, env, None)
                prefix = [str(launcher.executable), *worker_controls(servers)]
                effective, _, _ = await metadata(prefix, repo, env)
                prefix = pin_credential_store(prefix, effective)
                await verify_login(prefix, repo, env)
                return await metadata(prefix, repo, env, catalog=True, include_hidden=include_hidden)
            _, _, pairs = asyncio.run(read_metadata())
            report = replace(report, provider="openai", auth_mode="chatgpt", catalog_pairs=pairs)
    except Unavailable as error:
        report = replace(report, failure=str(error))
    return report
