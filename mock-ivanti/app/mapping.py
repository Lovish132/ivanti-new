"""Ivanti object/field mapping (config/ivanti_mapping.yaml).

All application code uses LOGICAL names (incident.subject). This module converts
to and from the tenant's business-object and field names, which are the only
thing that may differ between the mock and the client's tenant.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .config import get_settings, load_yaml, resolve


@dataclass
class ObjectMap:
    key: str                 # logical key, e.g. "incident"
    display_name: str        # tenant business object name, e.g. "Incident"
    odata_name: str          # OData collection, e.g. "incidents"
    fields: dict[str, str]   # logical -> tenant field

    def __post_init__(self) -> None:
        self._reverse = {v: k for k, v in self.fields.items()}

    def f(self, logical: str) -> str:
        try:
            return self.fields[logical]
        except KeyError:
            raise KeyError(f"Field '{logical}' is not mapped for object '{self.key}' in ivanti_mapping.yaml")

    def logical_of(self, tenant_field: str) -> str | None:
        return self._reverse.get(tenant_field)

    def to_tenant(self, data: dict[str, Any]) -> dict[str, Any]:
        return {self.f(k): v for k, v in data.items()}

    def to_logical(self, rec: dict[str, Any]) -> dict[str, Any]:
        return {self._reverse[k]: v for k, v in rec.items() if k in self._reverse}


@dataclass
class ApiMap:
    path_prefix: str
    odata_root: str
    auth_header: str
    auth_value: str

    def auth_header_value(self, api_key: str) -> str:
        return self.auth_value.format(api_key=api_key)


class Mapping:
    def __init__(self, raw: dict):
        a = raw["api"]
        prefix = (a.get("path_prefix") or "").strip().rstrip("/")
        if prefix and not prefix.startswith("/"):
            prefix = "/" + prefix
        self.api = ApiMap(prefix, a["odata_root"].rstrip("/"), a["auth_header"], a["auth_value"])
        self.objects: dict[str, ObjectMap] = {
            key: ObjectMap(key, o["display_name"], o["odata_name"], dict(o["fields"]))
            for key, o in raw["objects"].items()
        }
        self._by_display = {o.display_name.lower(): o for o in self.objects.values()}
        self._by_odata = {o.odata_name.lower(): o for o in self.objects.values()}

    def obj(self, key: str) -> ObjectMap:
        return self.objects[key]

    def by_display(self, name: str) -> ObjectMap | None:
        return self._by_display.get((name or "").lower())

    def by_odata(self, name: str) -> ObjectMap | None:
        return self._by_odata.get((name or "").lower())

    def collection_path(self, key: str) -> str:
        return f"{self.api.path_prefix}{self.api.odata_root}/{self.obj(key).odata_name}"


@lru_cache
def get_mapping() -> Mapping:
    return Mapping(load_yaml(resolve(get_settings().app.mapping_file)))
