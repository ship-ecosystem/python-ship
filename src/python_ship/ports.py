"""Discover and publish individual generated Compose endpoints."""

from dataclasses import dataclass
import re
from typing import Any

_SEGMENT = re.compile(r"\$\{[^}]*\}|\[[^\]]*\]|[^:\[]+")
_SETTING = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*):-([^}]*)\}")


@dataclass(frozen=True)
class Port:
    service: str
    target: int
    protocol: str
    variable: str
    default_host: int
    mapping: str | dict[str, Any]
    legacy: bool

    @property
    def id(self) -> str:
        suffix = "" if self.protocol == "tcp" else f"/{self.protocol}"
        return f"{self.service}:{self.target}{suffix}"


def port_number(value: str) -> int | None:
    if re.fullmatch(r"[0-9]{1,5}", value) and 1 <= int(value) <= 65535:
        return int(value)
    return None


def port_segments(mapping: str) -> list[str]:
    """Split a Compose port without treating interpolation or IPv6 colons as delimiters."""
    segments = _SEGMENT.findall(mapping)
    return segments if ":".join(segments) == mapping else []


def _from_mapping(service: str, mapping: Any, production: bool, legacy: bool) -> Port | None:
    address = ""
    if isinstance(mapping, dict):
        target = str(mapping.get("target", ""))
        host = str(mapping.get("published", ""))
        protocol = mapping.get("protocol", "tcp")
    elif isinstance(mapping, (str, int)):
        segments = port_segments(str(mapping))
        if not 1 <= len(segments) <= 3:
            return None
        target, _, protocol = segments[-1].partition("/")
        protocol = protocol or "tcp"
        host = segments[-2] if len(segments) >= 2 else ""
        address = f"{segments[0]}:" if len(segments) == 3 else ""
    else:
        return None

    target_setting = _SETTING.fullmatch(target)
    target_number = port_number(target_setting[2] if target_setting else target)
    if target_number is None or protocol not in ("tcp", "udp", "sctp"):
        return None
    setting = _SETTING.fullmatch(host)
    fallback = setting[2] if setting else host
    default_host = target_number if fallback in ("", "0") else port_number(fallback)
    if default_host is None:
        return None
    if setting:
        variable = setting[1]
    else:
        service_key = re.sub(r"[^A-Z0-9_]", "_", service.upper())
        suffix = "" if protocol == "tcp" else f"_{protocol.upper()}"
        variable = f"{service_key}_HOST_PORT_{target_number}{suffix}"
    host = f"${{{variable}:-{default_host}}}"
    if isinstance(mapping, dict):
        mapping = {**mapping, "published": host}
        if not production:
            mapping["host_ip"] = "127.0.0.1"
    else:
        suffix = "" if protocol == "tcp" else f"/{protocol}"
        bind = address if production else "127.0.0.1:"
        mapping = f"{bind}{host}:{target}{suffix}"
    return Port(service, target_number, protocol, variable, default_host, mapping, legacy)


def available_ports(services: dict[str, Any], *, production: bool) -> dict[str, Port]:
    available: dict[str, Port] = {}
    for name, service in services.items():
        for mapping in service.get("ports", []):
            port = _from_mapping(name, mapping, production, legacy=True)
            if port:
                available.setdefault(port.id, port)
        for target in service.get("expose", []):
            if re.fullmatch(r"[1-9][0-9]{0,4}(?:/(?:tcp|udp|sctp))?", str(target)):
                port = _from_mapping(name, target, production, legacy=False)
                if port:
                    available.setdefault(port.id, port)
    return available


def suggest_ports(preferences: dict[str, tuple[int, str, bool]], claimed: set[tuple[str, int]]) -> dict[str, int]:
    """Keep configured ports and reserve other defaults before shifting collisions."""
    from .config import ConfigError

    reserved = set(claimed)
    suggestions: dict[str, int] = {}
    for key in sorted(preferences, key=lambda item: not preferences[item][2]):
        number, protocol, _ = preferences[key]
        if (protocol, number) not in reserved:
            suggestions[key] = number
            reserved.add((protocol, number))
    for key, (number, protocol, _) in preferences.items():
        if key in suggestions:
            continue
        for offset in range(1, 65535):
            candidate = (number + offset - 1) % 65535 + 1
            if (protocol, candidate) not in reserved:
                suggestions[key] = candidate
                reserved.add((protocol, candidate))
                break
        else:
            raise ConfigError(f"No host ports are available for another {protocol.upper()} mapping.")
    return suggestions
