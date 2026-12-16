"""Public request/response schemas (these drive openapi.json)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str = Field(examples=["ENGINE_TIMEOUT"])
    message: str
    retryable: bool
    request_id: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class DetectRequest(BaseModel):
    text: str = Field(min_length=1, description="Text whose language should be detected.")
    client_ref: Optional[str] = Field(
        default=None, max_length=128,
        description="Caller correlation id (e.g. Ivanti RecId). Logged; never the text.")

    model_config = {"json_schema_extra": {"examples": [
        {"text": "Mein Laptop startet nicht mehr.", "client_ref": "INC-10045"}]}}


class DetectResponse(BaseModel):
    request_id: str
    language: str = Field(examples=["de"])
    confidence: float = Field(ge=0, le=1)
    supported: bool = Field(description="True if the language is in the enabled list.")
    engine: str


Direction = Literal["inbound", "on_demand", "outbound"]


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1)
    target_lang: str = Field(min_length=2, max_length=5, examples=["en"])
    source_lang: Optional[str] = Field(
        default=None, min_length=2, max_length=5,
        description="Omit to auto-detect.")
    mask_pii: bool = Field(default=True, description="Mask emails/phones/IBANs before the engine sees the text.")
    client_ref: Optional[str] = Field(default=None, max_length=128,
                                      description="Caller correlation id (e.g. RecId). Logged; never the text.")
    direction: Optional[Direction] = Field(
        default=None, description="Which flow is calling: inbound (A), on_demand (B), outbound (C). Logged only.")
    request_id: Optional[str] = Field(
        default=None, max_length=64,
        description="Caller-supplied request id; echoed back. The X-Request-ID header takes precedence.")
    back_translate: bool = Field(
        default=False,
        description="Also translate the result back into the source language (to check meaning before sending).")

    model_config = {"json_schema_extra": {"examples": [{
        "text": "Bitte rufen Sie mich unter +49 170 1234567 an.",
        "target_lang": "en",
        "client_ref": "Journal.Email:7F3A...",
    }]}}


class TranslateResponse(BaseModel):
    request_id: str
    source_lang: str
    target_lang: str
    detected: bool = Field(description="True if source_lang was auto-detected.")
    confidence: Optional[float] = None
    translated_text: str
    skipped: bool = Field(description="True if source == target; text returned unchanged.")
    engine: str
    char_count: int
    pii_masked: int = Field(description="Number of PII values masked before translation.")
    latency_ms: int
    direction: Optional[Direction] = None
    back_translated_text: Optional[str] = Field(
        default=None, description="Present when back_translate=true: the translation rendered back into source_lang.")


JobStatus = Literal["queued", "running", "done", "failed"]


class JobAccepted(BaseModel):
    job_id: str
    status: JobStatus
    poll_url: str


class JobResponse(BaseModel):
    job_id: str
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    result: Optional[TranslateResponse] = None
    error: Optional[ErrorBody] = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    service: str
    version: str
    engine: str
    engine_configured: bool
    languages: list[str]


class LanguagesResponse(BaseModel):
    engine: str
    languages: list[str]
