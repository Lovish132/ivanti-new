"""IvantiClient interface.

Callers use LOGICAL object keys and field names (see ivanti_mapping.yaml); the
client converts to tenant names, builds the OData query and converts results back.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..mapping import Mapping
from ..odata.query import quote


class IvantiError(Exception):
    """Raised with a human-readable, actionable message (never record content)."""

    def __init__(self, message: str, *, status: int | None = None, url: str | None = None, code: str | None = None):
        super().__init__(message)
        self.message, self.status, self.url, self.code = message, status, url, code

    def to_dict(self) -> dict:
        return {"message": self.message, "status": self.status, "url": self.url, "code": self.code}


class IvantiClient(ABC):
    mode: str = "base"

    def __init__(self, mapping: Mapping):
        self.m = mapping

    # ---- helpers shared by both implementations ----------------------------
    def build_filter(self, obj: str, where: dict[str, Any] | None) -> str | None:
        """{"number": 10002, "status": ["Logged", "Active"]} -> "IncidentNumber eq 10002 and (Status eq 'Logged' or ...)"."""
        if not where:
            return None
        om = self.m.obj(obj)
        parts = []
        for logical, value in where.items():
            field = om.f(logical)
            if isinstance(value, (list, tuple, set)):
                if not value:
                    return "1 eq 0"
                parts.append("(" + " or ".join(f"{field} eq {quote(v)}" for v in value) + ")")
            else:
                parts.append(f"{field} eq {quote(value)}")
        return " and ".join(parts)

    def build_orderby(self, obj: str, orderby: str | None) -> str | None:
        if not orderby:
            return None
        om = self.m.obj(obj)
        out = []
        for part in orderby.split(","):
            bits = part.strip().split()
            out.append(" ".join([om.f(bits[0])] + bits[1:]))
        return ",".join(out)

    def build_select(self, obj: str, select: list[str] | None) -> str | None:
        return ",".join(self.m.obj(obj).f(s) for s in select) if select else None

    # ---- interface ---------------------------------------------------------
    @abstractmethod
    async def query(self, obj: str, where: dict[str, Any] | None = None, *, select: list[str] | None = None,
                    orderby: str | None = None, top: int | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    async def get(self, obj: str, rec_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    async def create(self, obj: str, data: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def update(self, obj: str, rec_id: str, data: dict[str, Any]) -> dict[str, Any]: ...

    def describe(self) -> dict[str, Any]:
        return {"mode": self.mode}

    async def find_one(self, obj: str, where: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self.query(obj, where, top=1)
        return rows[0] if rows else None

    async def aclose(self) -> None:
        return None
