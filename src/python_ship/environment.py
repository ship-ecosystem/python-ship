"""Describe the generated settings and complete each environment file."""
from collections.abc import Iterator
import os
from pathlib import Path
import re
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from typing import Any

from .capabilities import environment_defaults, release_description
from .compose import build_compose
from .config import ShipConfig
from .contracts import ShipEnvironment
from .plugins import load_extensions
from .production import read_env, required_variables
from .services import MercureService

_EXPRESSION = re.compile(r"(?<!\$)\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*)|:\?[^}]*)?\}")
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SENSITIVE = re.compile(r"(?:^|_)(?:key|password|passwd|passcode|pwd|pass|secret|token|credentials?|auth|dsn|pin)(?:_|$)", re.I)
_URL_CREDENTIALS = re.compile(r"://[^/?#\s]+@|[?&](?:token|secret|password|api[_-]?key)=", re.I)
_ASSIGNMENT = re.compile(r"^([\ufeff \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*)", re.MULTILINE)
_QUOTED = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")
_DEVELOPMENT_TOOLS = frozenset({
    "VITE_PORT", "CHOKIDAR_USEPOLLING", "NPM_CONFIG_USERCONFIG", "SELENIUM_REMOTE_URL", "PLAYWRIGHT_WS_URL",
    "PW_TEST_CONNECT_WS_ENDPOINT", "PLAYWRIGHT_BASE_URL", "CYPRESS_BASE_URL", "MAILPIT_WEB_PORT",
})
_SECTIONS = {
    "Application": ("APP_", "DJANGO_", "FLASK_", "DEBUG", "FORWARDED_ALLOW_IPS"),
    "Database": ("DB_", "MONGODB_", "CLICKHOUSE_"), "Cache": ("REDIS_", "MEMCACHED_", "VALKEY_"),
    "Object storage": ("AWS_", "GARAGE_", "RUSTFS_", "SEAWEEDFS_", "SILO_"),
    "Search": ("MEILISEARCH_", "ELASTICSEARCH_", "TYPESENSE_"), "Mail": ("MAIL_", "MAILPIT_"),
    "Messaging and events": ("AMQP_", "RABBITMQ_", "CELERY_", "CENTRIFUGO_", "MERCURE_"),
    "Development tools": ("VITE_", "SELENIUM_", "PLAYWRIGHT_", "PW_TEST_", "CYPRESS_", "CHOKIDAR_"),
}
_SECTION_ORDER = {label: index for index, label in enumerate((*_SECTIONS, "Published ports", "Project settings"))}


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)


def _model_settings(config: ShipConfig, model: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    references: dict[str, str] = {}
    for service in model["services"].values():
        for text in _strings([service.get("environment", {}), service.get("ports", [])]):
            for match in _EXPRESSION.finditer(text):
                references.setdefault(match[1], match[2] or "")
    app = model["services"][config.app_service]["environment"]
    fixed = {key: value for key, value in app.items()
             if isinstance(value, str) and value and not _EXPRESSION.search(value)}
    values = dict(references)
    for key, value in app.items():
        if isinstance(value, str) and key not in references:
            values[key] = _EXPRESSION.sub(lambda match: f"${{{match[1]}}}", value)
    return values, fixed


def _section(key: str) -> str:
    if "_HOST_PORT_" in key or key == "APP_PORT":
        return "Published ports"
    return next((label for label, prefixes in _SECTIONS.items() if key.startswith(prefixes)), "Project settings")


def _contains_credentials(key: str, value: str) -> bool:
    return bool(_SENSITIVE.search(key) or _URL_CREDENTIALS.search(value))


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _managed_connections(fixed: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in fixed.items()
            if key.endswith(("_HOST", "_PORT", "_URL", "_ENDPOINT", "_PROTOCOL")) and not _contains_credentials(key, value)}


def _ordered_keys(keys: set[str], values: dict[str, str]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()

    def emit(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        for dependency in _REFERENCE.findall(values[key]):
            if dependency in keys:
                emit(dependency)
        ordered.append(key)

    for key in sorted(keys, key=lambda key: (_SECTION_ORDER[_section(key)], key)):
        emit(key)
    return ordered


def _development_environment(config: ShipConfig, root: Path) -> tuple[dict[str, str], dict[str, str]]:
    registry = load_extensions(config)
    values, fixed = _model_settings(config, build_compose(config, root, registry=registry))
    return {**environment_defaults(registry.adapter(config), config, root, ShipEnvironment.DEVELOPMENT), **values}, fixed


def development_settings(config: ShipConfig, root: Path) -> dict[str, str]:
    return _development_environment(config, root)[0]


def append_missing(path: Path, values: dict[str, str], *, private: bool = False) -> list[str]:
    present = read_env(path)
    missing = _ordered_keys(set(values) - set(present), values)
    if not missing:
        return []
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    # Private creation from the first byte, including on POSIX systems with permissive umasks.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600 if private else 0o644)
    with os.fdopen(descriptor, "a", encoding="utf-8") as stream:
        stream.write(("\n" if current and not current.endswith("\n") else "") + "\n# Added by ship init\n")
        section = None
        for key in missing:
            group = _section(key)
            if group != section:
                stream.write(f"\n# {group}\n")
                section = group
            stream.write(f"{key}={_quote(values[key]) if values[key] else ''}\n")
    return missing


def update_settings(path: Path, values: dict[str, str], *, private: bool = False) -> None:
    """Update explicitly chosen values while preserving other assignments and comments."""
    if path.is_symlink():
        path = path.resolve()
    append_missing(path, values, private=private)
    current_values = read_env(path)
    changed = {key: value for key, value in values.items() if current_values.get(key) != value}
    if not changed:
        return
    with path.open(encoding="utf-8", newline="") as stream:
        current = stream.read()
    for key, value in changed.items():
        assignment = re.compile(rf"^([\ufeff \t]*(?:export[ \t]+)?{re.escape(key)}[ \t]*=[ \t]*)[^\r\n]*", re.MULTILINE)
        matches = list(assignment.finditer(current))
        if matches:
            match = matches[-1]
            previous = match[0][len(match[1]):]
            if previous.startswith(("'", '"')):
                quoted = _QUOTED.match(previous)
                if not quoted:
                    continue
                previous = previous[quoted.end():]
            comment = re.search(r"[ \t]+#.*$", previous)
            rendered = value if re.fullmatch(r"[A-Za-z0-9_./:\[\]-]*", value) else _quote(value)
            current = current[:match.start()] + match[1] + rendered + (comment[0] if comment else "") + current[match.end():]
    _replace_contents(path, current)


def _replace_contents(path: Path, current: str) -> None:
    mode = S_IMODE(path.stat().st_mode)
    pending = NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False)
    temporary = Path(pending.name)
    try:
        with pending as stream:
            stream.write(current)
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def ensure_environment(config: ShipConfig, root: Path, host_ports: dict[str, dict[str, str]] | None = None) -> dict[str, set[str]]:
    development, fixed = _development_environment(config, root)
    if host_ports:
        development.update(host_ports["development"])
    mercure_port = (host_ports or {}).get("development", {}).get("MERCURE_PORT") if config.services.get("broadcasting") == "mercure" else None
    if mercure_port:
        development["MERCURE_PUBLIC_URL"] = MercureService.development_url(mercure_port)
    example = root / ".env.example"
    example.touch(exist_ok=True)
    env = root / ".env"
    if not env.exists():
        with os.fdopen(os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(example.read_bytes())
    append_missing(env, development, private=True)
    development_updates = _managed_connections(fixed)
    update_settings(env, development_updates, private=True)
    current = read_env(env)
    append_missing(example, {
        **dict.fromkeys(current, ""),
        **{key: "" if _contains_credentials(key, value) else value for key, value in development.items()},
    })
    update_settings(example, development_updates)
    registry = load_extensions(config)
    production = build_compose(config, root, production=True, registry=registry)
    adapter = registry.adapter(config)
    defaults = environment_defaults(adapter, config, root, ShipEnvironment.PRODUCTION)
    values, production_fixed = _model_settings(config, production)
    required = set(required_variables(production)) | set(release_description(adapter, config, root).get("requiredEnv", []))
    dev_only = development.keys() - (values.keys() | defaults.keys() | required)
    placeholders = dict.fromkeys(current.keys() - dev_only - _DEVELOPMENT_TOOLS, "")
    production_settings = {
        **placeholders, **defaults,
        **{key: "" if _contains_credentials(key, value) else value for key, value in values.items()},
        **dict.fromkeys(required, ""),
        **(host_ports["production"] if host_ports else {}),
    }
    production_file = root / ".env.production"
    if not production_file.exists() and not production_file.is_symlink():
        os.close(os.open(production_file, os.O_WRONLY | os.O_CREAT, 0o600))
    append_missing(production_file, production_settings, private=True)
    update_settings(production_file, {key: value for key, value in _managed_connections(production_fixed).items() if key not in required},
                    private=True)
    _remove_dev_only(production_file, (set(development) & _DEVELOPMENT_TOOLS) - production_settings.keys())
    if host_ports:
        for filename in (".env", ".env.example"):
            path = root / filename
            changes = dict(host_ports["development"])
            values = read_env(path)
            if mercure_port and values.get("MERCURE_PUBLIC_URL", "") in (
                "", MercureService.development_url(), MercureService.development_url(values.get("MERCURE_PORT", ""))
            ):
                changes["MERCURE_PUBLIC_URL"] = development["MERCURE_PUBLIC_URL"]
            update_settings(path, changes, private=filename == ".env")
        update_settings(production_file, host_ports["production"], private=True)
    private_required = {key for key in required if not key.endswith(("_URL", "_ISSUER", "_ORIGINS"))}
    public_production = (set(values) | set(defaults) | required) - private_required
    return {".env": set(development), ".env.example": set(development), ".env.production": public_production}


def _remove_dev_only(path: Path, keys: set[str]) -> None:
    if not keys:
        return
    path = path.resolve()
    with path.open(encoding="utf-8", newline="") as stream:
        lines = stream.readlines()
    kept = []
    for line in lines:
        match = _ASSIGNMENT.match(line)
        if match and match[2] in keys:
            value = line[match.end():].rstrip("\r\n")
            # Leave multiline quoted entries intact.
            if not value.startswith(("'", '"')) or _QUOTED.match(value):
                continue
        kept.append(line)
    if len(kept) != len(lines):
        _replace_contents(path, "".join(kept))


def environment_warnings(config: ShipConfig, root: Path) -> list[str]:
    desired = development_settings(config, root)
    _, fixed = _model_settings(config, build_compose(config, root))
    warnings = []
    for filename in (".env", ".env.example"):
        values = read_env(root / filename)
        for key in desired:
            if key not in values:
                warnings.append(f"{filename} is missing {key}; run ship init to append it.")
            elif key in fixed and values[key] != fixed[key] and key.endswith(("_HOST", "_PORT", "_URL")):
                warnings.append(f"{filename}'s {key} differs from Ship's managed connection; the container setting takes precedence.")
    return warnings


ENV_FILES = (".env", ".env.example", ".env.production")


def environment_rows(config: ShipConfig, root: Path, filename: str, previous: dict[str, str],
                     managed: set[str]) -> list[tuple[str, str, str, str]]:
    """Show resolved values for Ship's known settings and mask credentials and custom values."""
    current = read_env(root / filename)
    rows = []
    instances = sorted(config.additional_services, key=lambda entry: len(entry.name), reverse=True)
    for key in dict.fromkeys([*current, *previous]):
        value = current.get(key, "")
        if key not in current:
            status = "Removed"
        elif key not in previous:
            status = "Added"
        else:
            status = "Updated" if value != previous[key] else "Unchanged"
        if value and (key not in managed or _contains_credentials(key, value)):
            shown = "******"
        else:
            shown = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", value)
            shown = shown if len(shown) <= 56 else shown[:55] + "…"
        source = next((f"{entry.service} ({entry.name})" for entry in instances if key.startswith(entry.name.upper() + "_")),
                      _section(key))
        rows.append((key, shown, source, status))
    return rows
