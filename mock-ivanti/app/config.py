"""Configuration: config/app.yaml + environments.yaml + ivanti_mapping.yaml, with
${ENV_VAR:default} interpolation from the environment (.env)."""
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


def interpolate(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: interpolate(v) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v) for v in value]
    if isinstance(value, str):
        return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    return value


def load_yaml(path: Path) -> Any:
    return interpolate(yaml.safe_load(path.read_text(encoding="utf-8")))


def resolve(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else BASE_DIR / path


def _csv(v: Any) -> list[str]:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return list(v or [])


# ---------------------------------------------------------------- app.yaml
class AppCfg(BaseModel):
    title: str
    db_url: str
    log_level: str = "INFO"
    reset_db_on_start: bool = False
    seed_file: str
    mapping_file: str
    environments_file: str
    admin_overrides_file: str = "./data/admin_connections.json"
    quick_actions_file: str = "config/quick_actions.yaml"
    workflows_file: str = "config/workflows.yaml"


class MockODataCfg(BaseModel):
    api_keys: list[str]
    serve_prefixes: list[str]
    max_top: int = 500

    @field_validator("api_keys", mode="before")
    @classmethod
    def split(cls, v: Any) -> list[str]:
        return _csv(v)


class IvantiClientCfg(BaseModel):
    timeout_seconds: float
    max_retries: int
    backoff_seconds: float


class ThreadingCfg(BaseModel):
    match_headers: bool = True
    subject_patterns: list[str] = [r"\[(?P<type>Incident|Service Request)\s*#\s*(?P<number>\d+)\]"]
    strip_quoted_history: bool = True


class ReopenCfg(BaseModel):
    enabled: bool = True
    from_statuses: list[str] = ["Waiting for Customer"]
    to_status: str = "Active"


class EmailListenerCfg(BaseModel):
    service_desk_address: str
    service_request_address: str = ""          # new email to this address -> Service Request
    existing_ticket_pattern: str
    unknown_sender_action: Literal["reject"] = "reject"
    step_delay_ms: int = 0
    new_incident_defaults: dict[str, str]
    new_service_request_defaults: dict[str, str] = {
        "status": "Submitted", "priority": "Medium", "service": "General Request",
        "owner_team": "Service Desk", "source": "Email"}
    threading: ThreadingCfg = ThreadingCfg()
    reopen_on_reply: ReopenCfg = ReopenCfg()


class WorkflowCfg(BaseModel):
    workers: int
    async_poll_interval_seconds: float
    async_poll_max_seconds: float
    excluded_objects: list[str]
    # Incident / ServiceReq Source values whose on-create and on-update triggers translate
    translate_sources: list[str] = ["Email", "Phone"]

    @field_validator("translate_sources", mode="before")
    @classmethod
    def split_sources(cls, v: Any) -> list[str]:
        return _csv(v)

    def translates_source(self, source: str | None) -> bool:
        return (source or "").strip().lower() in {s.lower() for s in self.translate_sources}


class TranslationDefaults(BaseModel):
    master_enabled: bool
    auto_translate_inbound: bool
    auto_retranslate_on_update: bool = True
    service_desk_language: str
    enabled_objects_fields: str
    on_demand_enabled: bool
    outbound_enabled: bool
    async_threshold_chars: int
    allowed_languages: list[str] = []
    preview_required: bool = True
    allow_edit_translation: bool = True
    include_original: bool = True
    include_original_position: Literal["above", "below"] = "below"
    add_disclaimer: bool = True
    disclaimer_texts: dict[str, str] = {}
    request_timeout_seconds: int = 15
    cache_enabled: bool = True
    target_lang_fallback_order: list[str] = ["requester_profile", "ticket_detected", "service_desk"]

    @field_validator("allowed_languages", mode="before")
    @classmethod
    def split_langs(cls, v: Any) -> list[str]:
        return [x.lower() for x in _csv(v)]


class SmtpCfg(BaseModel):
    enabled: bool = True
    host: str
    port: int
    use_starttls: bool = False
    use_ssl: bool = False
    username: str = ""
    password: str = ""
    from_address: str
    from_name: str = "Service Desk"
    timeout_seconds: float = 10
    web_ui_url: str = ""


class OutboundCfg(BaseModel):
    subject_reply_format: str          # e.g. "RE: {subject} [Incident #{number}]"
    subject_forward_format: str
    subject_new_format: str
    ticket_token_format: str           # e.g. "[Incident #{number}]"


class TranslationLogCfg(BaseModel):
    enabled: bool = True


class DemoCfg(BaseModel):
    unreachable_url: str
    wsc_test_text: str


class TranslationAdminCfg(BaseModel):
    api_key: str = ""
    timeout_seconds: float = 10


class Settings(BaseModel):
    app: AppCfg
    smtp: SmtpCfg
    outbound: OutboundCfg
    roles: dict[str, list[str]]
    translation_log: TranslationLogCfg = TranslationLogCfg()
    translation_admin: TranslationAdminCfg
    mock_odata: MockODataCfg
    ivanti_client: IvantiClientCfg
    email_listener: EmailListenerCfg
    workflow: WorkflowCfg
    translatable_fields: dict[str, list[str]]
    translation_defaults: TranslationDefaults
    languages: list[str]
    demo: DemoCfg

    @field_validator("languages", mode="before")
    @classmethod
    def split(cls, v: Any) -> list[str]:
        return _csv(v)


# ------------------------------------------------------- environments.yaml
class WscCfg(BaseModel):
    name: str
    base_url: str
    auth_header: str = "X-API-Key"
    api_key: str = ""
    timeout_seconds: float
    retries: int = 1


class IvantiConnCfg(BaseModel):
    mode: Literal["mock", "real"]
    base_url: str
    api_key: str = ""
    tenant: str = ""


class EnvCfg(BaseModel):
    wsc: WscCfg
    ivanti: IvantiConnCfg


class EnvironmentsCfg(BaseModel):
    active: str
    environments: dict[str, EnvCfg]


_OVERRIDES = {
    ("ivanti", "mode"): "IVANTI_MODE",
    ("ivanti", "base_url"): "IVANTI_BASE_URL",
    ("ivanti", "api_key"): "IVANTI_API_KEY",
    ("ivanti", "tenant"): "IVANTI_TENANT",
    ("wsc", "base_url"): "WSC_BASE_URL",
    ("wsc", "api_key"): "WSC_API_KEY",
    ("wsc", "timeout_seconds"): "WSC_TIMEOUT_SECONDS",
}


def _load_env_file() -> None:
    load_dotenv(BASE_DIR / ".env")
    load_dotenv(BASE_DIR.parent / ".env")


@lru_cache
def get_settings() -> Settings:
    _load_env_file()
    cfg_file = Path(os.environ.get("MOCK_IVANTI_CONFIG_FILE", BASE_DIR / "config" / "app.yaml"))
    return Settings.model_validate(load_yaml(cfg_file))


@lru_cache
def get_environments() -> EnvironmentsCfg:
    raw = load_yaml(resolve(get_settings().app.environments_file))
    active = raw["active"]
    if active not in raw["environments"]:
        raise ValueError(f"APP_ENV '{active}' not defined in environments.yaml")
    # Unprefixed env vars override the ACTIVE environment (go-live switches).
    for (section, key), var in _OVERRIDES.items():
        val = os.environ.get(var, "").strip()
        if val:
            raw["environments"][active][section][key] = val
    return EnvironmentsCfg.model_validate(raw)
