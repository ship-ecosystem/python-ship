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
_SENSITIVE = re.compile(r"(?:^|_)(?:key|password|passwd|pwd|pass|secret|token|credentials?|auth|dsn)(?:_|$)", re.I)
_URL_CREDENTIALS = re.compile(r"://[^/?#\s]+@|[?&](?:token|secret|password|api[_-]?key)=", re.I)
_DEVELOPMENT_TOOLS = frozenset({
    "VITE_PORT", "CHOKIDAR_USEPOLLING", "NPM_CONFIG_USERCONFIG", "SELENIUM_REMOTE_URL", "PLAYWRIGHT_WS_URL",
    "PW_TEST_CONNECT_WS_ENDPOINT", "PLAYWRIGHT_BASE_URL", "CYPRESS_BASE_URL", "MAILPIT_WEB_PORT",
})
_SECTIONS = {
    "Application": ("APP_", "DJANGO_", "FLASK_", "DEBUG", "FORWARDED_ALLOW_IPS"),
    "Database": ("DB_", "MONGODB_"), "Cache": ("REDIS_", "MEMCACHED_", "VALKEY_"),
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


def development_settings(config: ShipConfig, root: Path) -> dict[str, str]:
    registry = load_extensions(config)
    values, _ = _model_settings(config, build_compose(config, root, registry=registry))
    return {**environment_defaults(registry.adapter(config), config, root, ShipEnvironment.DEVELOPMENT), **values}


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
            comment = re.search(r"[ \t]+#.*$", match[0])
            rendered = value if re.fullmatch(r"[A-Za-z0-9_./:\[\]-]*", value) else _quote(value)
            current = current[:match.start()] + match[1] + rendered + (comment[0] if comment else "") + current[match.end():]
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


def ensure_environment(config: ShipConfig, root: Path, host_ports: dict[str, dict[str, str]] | None = None) -> None:
    development = development_settings(config, root)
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
    current = read_env(env)
    append_missing(example, {
        **dict.fromkeys(current, ""),
        **{key: "" if _contains_credentials(key, value) else value for key, value in development.items()},
    })
    registry = load_extensions(config)
    production = build_compose(config, root, production=True, registry=registry)
    adapter = registry.adapter(config)
    defaults = environment_defaults(adapter, config, root, ShipEnvironment.PRODUCTION)
    values, _ = _model_settings(config, production)
    required = set(required_variables(production)) | set(release_description(adapter, config, root).get("requiredEnv", []))
    dev_only = development.keys() - (values.keys() | defaults.keys() | required)
    placeholders = dict.fromkeys(current.keys() - dev_only - _DEVELOPMENT_TOOLS, "")
    production_settings = {
        **placeholders, **defaults,
        **{key: "" if _contains_credentials(key, value) else value for key, value in values.items()},
        **dict.fromkeys(required, ""),
        **(host_ports["production"] if host_ports else {}),
    }
    append_missing(root / ".env.production", production_settings, private=True)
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
        update_settings(root / ".env.production", host_ports["production"], private=True)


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


def setting_changes(root: Path, before: dict[str, dict[str, str]]) -> list[str]:
    """Report edits without printing credentials or arbitrary project values."""
    lines = []
    for filename in ENV_FILES:
        previous = before[filename]
        changed = []
        for key, value in read_env(root / filename).items():
            if previous.get(key) != value:
                action = "Updated" if key in previous else "Added"
                blank = " (blank)" if not value else ""
                changed.append(f"  {action} {key}{blank} · {_section(key)}")
        if changed:
            lines.extend([f"{filename} settings", *changed])
    return lines
