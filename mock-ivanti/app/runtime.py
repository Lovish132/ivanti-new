"""Runtime state: active environment, per-environment WSC and Ivanti connection,
demo switches.

Start-up values come from .env / environments.yaml. Changes made on the admin
pages are saved to `app.admin_overrides_file` and re-applied on every start
(like configuration stored in the tenant). "Reset to .env defaults" deletes the
file. The demo switch "Simulate translation service down" is never saved.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import EnvCfg, get_environments, get_settings, resolve

# What the admin pages may change (and therefore what gets saved).
_SAVED_FIELDS = {"wsc": ("base_url", "auth_header", "api_key", "timeout_seconds", "retries"),
                 "ivanti": ("mode", "base_url", "api_key", "tenant")}


@dataclass
class Runtime:
    active_env: str
    envs: dict[str, EnvCfg]
    simulate_service_down: bool = False
    version: int = 0  # bumps on any connection change (client cache key)
    source: str = "env"  # env = .env / YAML only, admin = saved admin changes applied
    updated_at: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def env(self) -> EnvCfg:
        return self.envs[self.active_env]

    def touch(self) -> None:
        self.version += 1

    # ----------------------------------------------------------- persistence
    def save(self) -> None:
        data = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "active_env": self.active_env,
                "environments": {name: {sec: {f: getattr(getattr(e, sec), f) for f in fields}
                                        for sec, fields in _SAVED_FIELDS.items()}
                                 for name, e in self.envs.items()}}
        p = _overrides_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        self.source, self.updated_at = "admin", data["updated_at"]

    def reset(self) -> None:
        p = _overrides_path()
        if p.exists():
            p.unlink()
        fresh = _from_config()
        self.active_env, self.envs = fresh.active_env, fresh.envs
        self.source, self.updated_at = "env", None
        self.touch()


def _overrides_path() -> Path:
    return resolve(get_settings().app.admin_overrides_file)


def _from_config() -> Runtime:
    cfg = get_environments()
    return Runtime(active_env=cfg.active, envs={k: v.model_copy(deep=True) for k, v in cfg.environments.items()})


def _apply_saved(rt: Runtime) -> None:
    p = _overrides_path()
    if not p.exists():
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rt.notes.append(f"Ignored unreadable {p.name}")
        return
    for name, sections in (data.get("environments") or {}).items():
        env = rt.envs.get(name)
        if not env:
            continue
        for sec, fields in _SAVED_FIELDS.items():
            for f in fields:
                if f in (sections.get(sec) or {}):
                    setattr(getattr(env, sec), f, sections[sec][f])
    if data.get("active_env") in rt.envs:
        rt.active_env = data["active_env"]
    rt.source, rt.updated_at = "admin", data.get("updated_at")


_runtime: Runtime | None = None


def get_runtime() -> Runtime:
    global _runtime
    if _runtime is None:
        _runtime = _from_config()
        _apply_saved(_runtime)
    return _runtime


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    return value[:3] + "*" * max(4, len(value) - 6) + value[-3:] if len(value) > 8 else "*" * len(value)
