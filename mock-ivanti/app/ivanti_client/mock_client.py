"""MockIvantiClient (IVANTI_MODE=mock): talks to the local mock tenant store
directly, using the very same OData query semantics as the HTTP API."""
from __future__ import annotations

from typing import Any

from ..tenant import store
from .base import IvantiClient, IvantiError


class MockIvantiClient(IvantiClient):
    mode = "mock"

    def _wrap(self, exc: store.StoreError) -> IvantiError:
        return IvantiError(f"Mock tenant: {exc.message}", status=exc.status, code=exc.code)

    async def query(self, obj, where=None, *, select=None, orderby=None, top=None):
        om = self.m.obj(obj)
        try:
            rows, _ = store.query(obj, filter=self.build_filter(obj, where), select_=self.build_select(obj, select),
                                  orderby=self.build_orderby(obj, orderby), top=top)
        except store.StoreError as exc:
            raise self._wrap(exc)
        return [om.to_logical(r) for r in rows]

    async def get(self, obj, rec_id):
        rec = store.get(obj, rec_id)
        return self.m.obj(obj).to_logical(rec) if rec else None

    async def create(self, obj, data: dict[str, Any]):
        om = self.m.obj(obj)
        try:
            return om.to_logical(store.create(obj, om.to_tenant(data), om.display_name))
        except store.StoreError as exc:
            raise self._wrap(exc)

    async def update(self, obj, rec_id, data: dict[str, Any]):
        om = self.m.obj(obj)
        try:
            return om.to_logical(store.update(obj, rec_id, om.to_tenant(data), om.display_name))
        except store.StoreError as exc:
            raise self._wrap(exc)

    def describe(self):
        return {"mode": self.mode, "target": "local mock tenant database (no HTTP)"}
