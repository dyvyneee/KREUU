"""Adapter registry for resolving KREUU Connect platform adapters."""

from __future__ import annotations

from app.core.ai.contracts import Platform
from app.services.exceptions import UnsupportedPlatformError
from app.services.interfaces import PlatformAdapterProtocol


class AdapterRegistry:
    """Registry mapping platform identifiers to their configured adapter instances."""

    def __init__(self, *adapters: PlatformAdapterProtocol) -> None:
        self._adapters: dict[Platform, PlatformAdapterProtocol] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: PlatformAdapterProtocol) -> None:
        self._adapters[adapter.platform] = adapter

    def get(self, platform: Platform) -> PlatformAdapterProtocol:
        adapter = self._adapters.get(platform)
        if adapter is None:
            raise UnsupportedPlatformError(platform)
        return adapter

    def has(self, platform: Platform) -> bool:
        return platform in self._adapters

    def platforms(self) -> tuple[Platform, ...]:
        return tuple(self._adapters.keys())

    def as_mapping(self) -> dict[Platform, PlatformAdapterProtocol]:
        return dict(self._adapters)
