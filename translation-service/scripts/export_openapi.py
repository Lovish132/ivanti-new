"""Export the OpenAPI document to docs/openapi.json.

Usage (from translation-service/):  python -m scripts.export_openapi [output_path]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from app.main import app

default = Path(__file__).resolve().parents[2] / "docs" / "openapi.json"
out = Path(sys.argv[1]) if len(sys.argv) > 1 else default
out.parent.mkdir(parents=True, exist_ok=True)
spec = app.openapi()
spec.setdefault("components", {}).setdefault("securitySchemes", {})["ApiKeyAuth"] = {
    "type": "apiKey", "in": "header", "name": "X-API-Key"}
spec["security"] = [{"ApiKeyAuth": []}]
spec["servers"] = [{"url": "http://localhost:8080", "description": "Local / demo"}]
out.write_text(json.dumps(spec, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"OpenAPI written to {out}")
