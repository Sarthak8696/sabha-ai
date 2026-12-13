"""Connector registration and local configuration for the agent."""

import importlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol
from urllib.parse import urlsplit

from sabha.agent import Tool
from sabha.connectors.mcp import McpConnector
from sabha.connectors.native import Jira, WebSearch


class Connector(Protocol):
    def tools(self) -> list[Tool]: ...


@dataclass(frozen=True)
class ConnectorRegistration:
    name: str
    description: str
    version: str
    url: str
    kind: str
    enabled: bool = False

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", self.name):
            raise ValueError("Connector name must be a short lowercase identifier")
        endpoint = urlsplit(self.url)
        if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname
                or endpoint.username is not None or endpoint.query or endpoint.fragment):
            raise ValueError(f"Invalid connector endpoint for {self.name}")
        if type(self.enabled) is not bool:
            raise ValueError("Connector enabled must be a boolean")


class ConnectorRegistry:
    def __init__(self):
        self._entries: dict[str, tuple[ConnectorRegistration, Connector | None]] = {}

    def register(self, registration: ConnectorRegistration, connector: Connector | None = None):
        if registration.name in self._entries:
            raise ValueError(f"Duplicate connector: {registration.name}")
        if registration.enabled and connector is None:
            raise ValueError(f"Enabled connector has no adapter: {registration.name}")
        self._entries[registration.name] = registration, connector

    def registrations(self) -> tuple[ConnectorRegistration, ...]:
        return tuple(registration for registration, _ in self._entries.values())

    def tools(self) -> list[Tool]:
        tools = []
        for registration, connector in self._entries.values():
            if connector is not None and registration.enabled:
                tools.extend(replace(tool, name=f"{registration.name}_{tool.name}")
                             for tool in connector.tools())
        return tools


AdapterFactory = Callable[[ConnectorRegistration, dict, Mapping[str, str]], Connector]


def build_brave(registration, entry, environ):
    if urlsplit(registration.url).scheme != "https":
        raise ValueError(f"Connector {registration.name} requires HTTPS")
    return WebSearch(environ[entry["credentials"]["api_key"]], registration.url)


def build_jira(registration, entry, environ):
    credentials = entry["credentials"]
    return Jira(registration.url, environ[credentials["email"]], environ[credentials["api_token"]])


def build_mcp(registration, entry, environ):
    return McpConnector(registration.url, entry["allowed"])


BUILTIN_FACTORIES: Mapping[str, AdapterFactory] = {
    "brave": build_brave,
    "jira": build_jira,
    "mcp": build_mcp,
}


def load_connectors(entries: list[dict], environ: Mapping[str, str]) -> ConnectorRegistry:
    factories = dict(BUILTIN_FACTORIES)
    for extension in filter(None, environ.get("SABHA_CONNECTOR_FACTORIES", "").split(",")):
        kind, target = extension.strip().split("=", 1)
        module, name = target.split(":", 1)
        if kind in factories:
            raise ValueError(f"Duplicate connector adapter factory: {kind}")
        factory = getattr(importlib.import_module(module), name)
        if not callable(factory):
            raise ValueError(f"Connector adapter factory is not callable: {kind}")
        factories[kind] = factory

    registry = ConnectorRegistry()
    for entry in entries:
        registration = ConnectorRegistration(**{
            key: value for key, value in entry.items() if key not in {"credentials", "allowed"}
        })
        connector = None
        if registration.enabled:
            factory = factories.get(registration.kind)
            if factory is None:
                raise ValueError(f"No adapter factory registered for connector kind: {registration.kind}")
            connector = factory(registration, entry, environ)
        registry.register(registration, connector)
    return registry
