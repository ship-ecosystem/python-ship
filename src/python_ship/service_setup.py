"""Application dependency guidance for the infrastructure selected in init."""

from pathlib import Path
import re
import tomllib
from typing import Any

from .config import ShipConfig
from .services import PlaywrightService

# Each group has one recommendation followed by accepted alternatives for that role.
_CLIENTS = {
    "postgres": (("psycopg[binary]", "psycopg2", "psycopg2-binary", "asyncpg"),),
    "mysql": (("PyMySQL", "mysqlclient", "mysql-connector-python", "aiomysql", "asyncmy"),),
    "mariadb": (("PyMySQL", "mariadb", "mysqlclient", "aiomysql", "asyncmy"),),
    "mongodb": (("pymongo", "motor"),),
    "sqlserver": (("pyodbc", "pymssql"),),
    "clickhouse": (("clickhouse-connect", "clickhouse-driver"),),
    "redis": (("redis", "valkey"),), "valkey": (("redis", "valkey"),),
    "memcached": (("pymemcache", "pylibmc", "python-memcached"),),
    "meilisearch": (("meilisearch", "meilisearch-python-sdk", "httpx", "requests"),),
    "elasticsearch": (("elasticsearch", "elasticsearch-dsl", "opensearch-py"),),
    "typesense": (("typesense", "httpx", "requests"),),
    "garage": (("boto3", "aioboto3", "aiobotocore"),), "seaweedfs": (("boto3", "aioboto3", "aiobotocore"),),
    "rustfs": (("boto3", "aioboto3", "aiobotocore"),), "silo": (("boto3", "aioboto3", "aiobotocore"),),
    "rabbitmq": (("pika", "aio-pika", "kombu", "celery"),), "celery": (("celery",),),
    "centrifugo": (("httpx", "requests"),), "mercure": (("httpx", "requests"), ("PyJWT", "python-jose", "authlib")),
    "selenium": (("selenium",), ("pytest",)),
    "playwright": ((f"playwright=={PlaywrightService.version}", "pytest-playwright"), ("pytest",)),
}


def _dependency_name(requirement: str) -> str:
    match = re.match(r"[A-Za-z0-9][A-Za-z0-9_.-]*", requirement.strip())
    return re.sub(r"[-_.]+", "-", match[0]).lower() if match else ""


def _declared_packages(root: Path) -> set[str]:
    requirements: list[Any] = []
    manifest = root / "pyproject.toml"
    if manifest.is_file():
        try:
            with manifest.open("rb") as stream:
                data = tomllib.load(stream)
        except (OSError, ValueError):
            data = {}
        project = data.get("project", {})
        groups = data.get("dependency-groups", {})
        if isinstance(project, dict) and isinstance(project.get("dependencies"), list):
            requirements.extend(project["dependencies"])
        if isinstance(groups, dict) and isinstance(groups.get("dev"), list):
            requirements.extend(groups["dev"])
    pending = [root / "requirements.txt"]
    visited: set[Path] = set()
    while pending:
        path = pending.pop().resolve()
        if path in visited or not path.is_relative_to(root.resolve()) or not path.is_file():
            continue
        visited.add(path)
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = line.split("#", 1)[0].strip()
            include = re.fullmatch(r"(?:-r\s*|--requirement(?:\s+|=))(.+)", line)
            if include:
                pending.append(path.parent / include[1].strip())
            else:
                requirements.append(line)
    return {_dependency_name(item) for item in requirements if isinstance(item, str)} - {""}


def dependency_advice(config: ShipConfig, root: Path) -> list[tuple[str, str]]:
    providers = dict.fromkeys([*config.services.values(), *(entry.service for entry in config.additional_services)])
    declared = _declared_packages(root)
    rows = []
    for provider in providers:
        clients = _CLIENTS.get(provider, ())
        if config.framework == "django" and provider in {"mysql", "mariadb"}:
            clients = (("mysqlclient", "mysql-connector-python"),)
        missing = [choices[0] for choices in clients if not declared.intersection(map(_dependency_name, choices))]
        if missing:
            rows.append((provider, ", ".join(missing)))
    return rows
