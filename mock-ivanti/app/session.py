"""Demo login: the "Logged in as" switcher in the console header.

Not real authentication - a cookie holds the Employee RecId. Roles (Employee.Roles,
mock simplification of the Employee -> Role relationship) map to permissions in
app.yaml `roles`. Permissions are checked on the server too, so a hidden action
also returns 403.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import HTTPException, Request

from .config import get_settings
from .flows.outbound import Agent
from .ivanti_client.factory import get_client

COOKIE = "demo_user"


@dataclass
class User:
    rec_id: str
    name: str
    email: str
    lang: str
    roles: list[str]
    permissions: set[str] = field(default_factory=set)

    @property
    def agent(self) -> Agent:
        return Agent(name=self.name, lang=self.lang, rec_id=self.rec_id)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def to_dict(self) -> dict:
        return {"rec_id": self.rec_id, "name": self.name, "email": self.email, "lang": self.lang,
                "roles": self.roles, "permissions": sorted(self.permissions)}


def _roles(raw: str | None) -> list[str]:
    return [r.strip() for r in (raw or "").split(",") if r.strip()]


def _to_user(p: dict) -> User:
    roles = _roles(p.get("roles"))
    perms: set[str] = set()
    for r in roles:
        perms.update(get_settings().roles.get(r, []))
    lang = (p.get("preferred_language") or get_settings().translation_defaults.service_desk_language).lower()
    return User(p["rec_id"], p.get("display_name") or "", p.get("email") or "", lang, roles, perms)


async def switchable_users() -> list[User]:
    """Agents and admins first, then a few self-service users."""
    people = await get_client().query("employee", orderby="display_name", top=200)
    staff = [p for p in people if p.get("is_agent") or "Admin" in _roles(p.get("roles"))]
    staff.sort(key=lambda p: (not p.get("is_agent"), p.get("display_name") != "Service Desk", p.get("display_name")))
    selfservice = [p for p in people if p not in staff and "Self-Service" in _roles(p.get("roles"))][:2]
    return [_to_user(p) for p in staff + selfservice]


async def current_user(request: Request) -> User:
    rec_id = request.cookies.get(COOKIE)
    client = get_client()
    if rec_id:
        p = await client.get("employee", rec_id)
        if p:
            return _to_user(p)
    users = await switchable_users()
    if not users:
        raise HTTPException(500, "No users in the tenant")
    return users[0]


async def require(request: Request, permission: str) -> User:
    user = await current_user(request)
    if not user.can(permission):
        raise HTTPException(403, f"{user.name} ({', '.join(user.roles) or 'no role'}) is not allowed to '{permission}'")
    return user
