"""Flow registry - one place listing every translation flow."""
from __future__ import annotations

from .base import TranslationFlow
from .inbound import InboundFlow
from .on_demand import OnDemandFlow
from .on_update import OnUpdateFlow
from .outbound import OutboundFlow


class FlowRegistry:
    def __init__(self) -> None:
        self._flows: dict[str, TranslationFlow] = {}

    def register(self, flow: TranslationFlow) -> None:
        self._flows[flow.name] = flow

    def get(self, name: str) -> TranslationFlow:
        return self._flows[name]

    def all(self) -> list[TranslationFlow]:
        return list(self._flows.values())


registry = FlowRegistry()
for _flow in (InboundFlow(), OnUpdateFlow(), OnDemandFlow(), OutboundFlow()):
    registry.register(_flow)
