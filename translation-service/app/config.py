"""Configuration loader: config/service.yaml + environment (.env) interpolation.

Every value of the form ${ENV_VAR:default} in the YAML is resolved from the
environment; Pydantic then validates and coerces types.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, field_validator

BASE_DIR = Path(__file__).resolve().parent.parent
_ENV_RE = re.compile(r"\$\{([A-Z0-9_]+)(?::([^}]*))?\}")


def _interpolate(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v) for v in value]
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    return value


def _csv(v: Any) -> list[str]:
    if isinstance(v, str):
        return [p.strip() for p in v.split(",") if p.strip()]
    return list(v or [])


class ServiceCfg(BaseModel):
    name: str
    version: str
    log_level: str = "INFO"
    db_url: str


class AuthCfg(BaseModel):
    header: str = "X-API-Key"
    api_keys: list[str]

    @field_validator("api_keys", mode="before")
    @classmethod
    def split_keys(cls, v: Any) -> list[str]:
        return _csv(v)


class AdminCfg(BaseModel):
    api_key: str = ""
    overrides_file: str


class EngineCfg(BaseModel):
    active: Literal["grok", "azure", "mock"]
    timeout_seconds: float
    request_timeout_seconds: float
    max_retries: int


class LimitsCfg(BaseModel):
    sync_max_chars: int
    async_max_chars: int
    chunk_max_chars: int


class JobsCfg(BaseModel):
    ttl_seconds: int
    max_concurrent: int


class PiiPattern(BaseModel):
    name: str
    regex: str


class PiiCfg(BaseModel):
    enabled: bool
    patterns: list[PiiPattern]


class GrokPrompts(BaseModel):
    translate_system: str
    translate_user: str
    detect_system: str
    detect_user: str
    detect_max_chars: int = 1000

    @field_validator("translate_system")
    @classmethod
    def need_langs(cls, v: str) -> str:
        if "{tgt}" not in v:
            raise ValueError("grok.prompts.translate_system must contain {tgt}")
        return v

    @field_validator("translate_user", "detect_user")
    @classmethod
    def need_text(cls, v: str) -> str:
        if "{text}" not in v:
            raise ValueError("grok.prompts.*_user must contain {text}")
        return v


class GrokCfg(BaseModel):
    base_url: str
    api_key: str = ""
    model: str
    temperature: float = 0
    prompts: GrokPrompts


class AzureCfg(BaseModel):
    endpoint: str
    key: str = ""
    region: str
    api_version: str
    category: str = "general"
    max_chars_per_request: int
    max_elements_per_request: int


class MockCfg(BaseModel):
    latency_ms: int
    glossary_file: str


class Settings(BaseModel):
    service: ServiceCfg
    auth: AuthCfg
    admin: AdminCfg
    engine: EngineCfg
    languages: list[str]
    limits: LimitsCfg
    jobs: JobsCfg
    pii: PiiCfg
    grok: GrokCfg
    azure: AzureCfg
    mock: MockCfg

    @field_validator("languages", mode="before")
    @classmethod
    def split_languages(cls, v: Any) -> list[str]:
        return [x.lower() for x in _csv(v)]

    def resolve_path(self, p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else BASE_DIR / path


@lru_cache
def get_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env")
    load_dotenv(BASE_DIR.parent / ".env")
    cfg_file = Path(os.environ.get("TS_CONFIG_FILE", BASE_DIR / "config" / "service.yaml"))
    raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    return Settings.model_validate(_interpolate(raw))
