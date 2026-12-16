"""Structured error model. Every failure returns the same JSON shape:

    {"error": {"code": "...", "message": "...", "retryable": bool, "request_id": "..."}}

Messages never contain the text being translated.
"""
from __future__ import annotations

from enum import Enum


class ErrorCode(str, Enum):
    AUTH_MISSING_KEY = "AUTH_MISSING_KEY"
    AUTH_INVALID_KEY = "AUTH_INVALID_KEY"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED_LANGUAGE"
    TEXT_TOO_LONG = "TEXT_TOO_LONG"
    DETECTION_FAILED = "DETECTION_FAILED"
    ENGINE_NOT_CONFIGURED = "ENGINE_NOT_CONFIGURED"
    ENGINE_AUTH_FAILED = "ENGINE_AUTH_FAILED"
    ENGINE_UNAVAILABLE = "ENGINE_UNAVAILABLE"
    ENGINE_TIMEOUT = "ENGINE_TIMEOUT"
    ENGINE_ERROR = "ENGINE_ERROR"
    REQUEST_TIMEOUT = "REQUEST_TIMEOUT"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# code -> (HTTP status, retryable, description used in docs/openapi)
ERROR_CATALOG: dict[ErrorCode, tuple[int, bool, str]] = {
    ErrorCode.AUTH_MISSING_KEY: (401, False, "X-API-Key header missing"),
    ErrorCode.AUTH_INVALID_KEY: (401, False, "X-API-Key not recognised"),
    ErrorCode.VALIDATION_ERROR: (422, False, "Request body invalid"),
    ErrorCode.UNSUPPORTED_LANGUAGE: (400, False, "Source or target language not enabled"),
    ErrorCode.TEXT_TOO_LONG: (413, False, "Text exceeds the sync/async limit"),
    ErrorCode.DETECTION_FAILED: (422, False, "Language could not be detected"),
    ErrorCode.ENGINE_NOT_CONFIGURED: (503, False, "Active engine has no credentials/config"),
    ErrorCode.ENGINE_AUTH_FAILED: (502, False, "Engine rejected the service credentials"),
    ErrorCode.ENGINE_UNAVAILABLE: (503, True, "Engine unreachable, throttled or 5xx"),
    ErrorCode.ENGINE_TIMEOUT: (504, True, "Engine did not answer within the timeout"),
    ErrorCode.ENGINE_ERROR: (502, False, "Engine returned an unexpected error"),
    ErrorCode.REQUEST_TIMEOUT: (504, True, "Overall request timeout reached"),
    ErrorCode.JOB_NOT_FOUND: (404, False, "Async job id unknown or expired"),
    ErrorCode.INTERNAL_ERROR: (500, True, "Unexpected server error"),
}


class ServiceError(Exception):
    def __init__(self, code: ErrorCode, message: str | None = None):
        status, retryable, default_msg = ERROR_CATALOG[code]
        super().__init__(message or default_msg)
        self.code = code
        self.status = status
        self.retryable = retryable
        self.message = message or default_msg

    def to_dict(self, request_id: str | None = None) -> dict:
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "retryable": self.retryable,
                "request_id": request_id,
            }
        }
