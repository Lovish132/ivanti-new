"""The mock Ivanti tenant's data layer.

Generic CRUD over the business-object tables using TENANT field names - exactly
what Ivanti's OData API exposes. Both the mock OData router and the
MockIvantiClient go through here, and every create / update fires the tenant's
hooks (that is where the workflow engine attaches its triggers).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import Boolean, DateTime, Integer, func, select

from ..db import SessionLocal
from ..models import BUSINESS_OBJECTS
from ..odata.query import ODataQueryError, apply_query

Hook = Callable[[str, dict], None]
UpdateHook = Callable[[str, dict, dict], None]      # (object, record before, record after)
_create_hooks: list[Hook] = []
_update_hooks: list[UpdateHook] = []


class StoreError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def add_create_hook(hook: Hook) -> None:
    _create_hooks.append(hook)


def add_update_hook(hook: UpdateHook) -> None:
    _update_hooks.append(hook)


def clear_hooks() -> None:
    _create_hooks.clear()
    _update_hooks.clear()


def new_rec_id() -> str:
    return uuid.uuid4().hex.upper()


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _model(key: str):
    try:
        return BUSINESS_OBJECTS[key]
    except KeyError:
        raise StoreError(404, "OBJECT_NOT_FOUND", f"Business object '{key}' does not exist")


def _columns(model) -> dict[str, Any]:
    return {c.name: c for c in model.__table__.columns}


def field_names(key: str) -> set[str]:
    return set(_columns(_model(key)))


def to_dict(row) -> dict[str, Any]:
    out = {}
    for name in _columns(type(row)):
        v = getattr(row, name)
        if isinstance(v, datetime):
            v = v.strftime("%Y-%m-%dT%H:%M:%SZ")
        out[name] = v
    return out


def _coerce(model, data: dict[str, Any], display: str) -> dict[str, Any]:
    cols = _columns(model)
    out = {}
    for k, v in data.items():
        if k.startswith("@odata"):
            continue
        if k not in cols:
            raise StoreError(400, "FIELD_NOT_FOUND", f"Field '{k}' does not exist on business object '{display}'")
        col_type = cols[k].type
        try:
            if v is None or v == "":
                v = None if not isinstance(col_type, Boolean) else False
            elif isinstance(col_type, DateTime) and isinstance(v, str):
                v = datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
            elif isinstance(col_type, Integer):
                v = int(v)
            elif isinstance(col_type, Boolean) and isinstance(v, str):
                v = v.strip().lower() in ("true", "1", "yes")
        except (ValueError, TypeError):
            raise StoreError(400, "INVALID_VALUE", f"Invalid value for field '{k}' on '{display}'")
        out[k] = v
    return out


def query(key: str, *, filter: str | None = None, select_: str | None = None, orderby: str | None = None,
          top: int | None = None, skip: int | None = None) -> tuple[list[dict], int]:
    model = _model(key)
    with SessionLocal() as ses:
        rows = [to_dict(r) for r in ses.execute(select(model)).scalars().all()]
    try:
        return apply_query(rows, field_names(key), filter=filter, select=select_, orderby=orderby, top=top, skip=skip)
    except ODataQueryError as exc:
        raise StoreError(400, "INVALID_QUERY", str(exc))


def get(key: str, rec_id: str) -> dict | None:
    model = _model(key)
    with SessionLocal() as ses:
        row = ses.get(model, rec_id)
        return to_dict(row) if row else None


def create(key: str, data: dict[str, Any], display: str | None = None, fire_hooks: bool = True) -> dict:
    model = _model(key)
    display = display or key
    values = _coerce(model, data, display)
    now = utcnow()
    values.setdefault("RecId", new_rec_id())
    values.setdefault(model.__created_field__, now)
    if model.__modified_field__:
        values[model.__modified_field__] = now
    with SessionLocal() as ses:
        if model.__auto_number__:
            field, first = model.__auto_number__
            if values.get(field) is None:
                current = ses.execute(select(func.max(getattr(model, field)))).scalar()
                values[field] = (current or first - 1) + 1
        row = model(**values)
        ses.add(row)
        ses.commit()
        record = to_dict(row)
    if fire_hooks:
        for hook in list(_create_hooks):
            hook(key, record)
    return record


def update(key: str, rec_id: str, data: dict[str, Any], display: str | None = None) -> dict:
    model = _model(key)
    values = _coerce(model, {k: v for k, v in data.items() if k != "RecId"}, display or key)
    with SessionLocal() as ses:
        row = ses.get(model, rec_id)
        if not row:
            raise StoreError(404, "RECORD_NOT_FOUND", f"Record '{rec_id}' not found on '{display or key}'")
        before = to_dict(row)
        for k, v in values.items():
            setattr(row, k, v)
        if model.__modified_field__:
            setattr(row, model.__modified_field__, utcnow())
        ses.commit()
        record = to_dict(row)
    for hook in list(_update_hooks):
        hook(key, before, record)
    return record


def count(key: str) -> int:
    model = _model(key)
    with SessionLocal() as ses:
        return ses.execute(select(func.count()).select_from(model)).scalar() or 0
