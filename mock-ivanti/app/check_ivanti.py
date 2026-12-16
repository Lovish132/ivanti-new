"""Connectivity check: read one Incident from the configured Ivanti tenant.

    python -m app.check_ivanti            # active environment (APP_ENV)
    python -m app.check_ivanti --env UAT  # a specific environment

Exit code 0 = success, 1 = failure (the exact error is printed).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from .config import get_environments, get_settings, resolve
from .ivanti_client.base import IvantiError
from .ivanti_client.factory import build_client
from .mapping import get_mapping
from .runtime import mask_secret


async def main(env: str | None) -> int:
    envs = get_environments()
    name = env or envs.active
    if name not in envs.environments:
        print(f"FAILED: environment '{name}' is not defined in environments.yaml")
        return 1
    conn = envs.environments[name].ivanti
    m = get_mapping()
    print(f"Environment : {name}")
    print(f"IVANTI_MODE : {conn.mode}")
    print(f"Base URL    : {conn.base_url or '(not set)'}")
    print(f"Tenant      : {conn.tenant or '(not set)'}")
    print(f"API key     : {mask_secret(conn.api_key) or '(not set)'}")
    print(f"Path prefix : '{m.api.path_prefix}'  (VERIFY IN TENANT - '' or '/HEAT')")
    print(f"Incidents   : {conn.base_url.rstrip('/')}{m.collection_path('incident')}")
    saved = resolve(get_settings().app.admin_overrides_file)
    if saved.exists():
        print(f"Note        : the console has saved admin changes ({saved.name}). This CLI checks the .env / "
              "environments.yaml values; the running app uses the saved ones (see Integrations).")
    if conn.mode == "mock":
        print("Note        : IVANTI_MODE=mock reads the local mock database directly (no HTTP). "
              "Set IVANTI_MODE=real to test the REST connection.")
        from .db import init_db
        init_db()
    print("-" * 72)
    client = None
    try:
        client = build_client(conn)
        rows = await client.query("incident", top=1)
        if not rows:
            print("SUCCESS: connected and authenticated, but the tenant returned 0 incidents.")
            return 0
        inc = await client.get("incident", rows[0]["rec_id"])
        if not inc:
            print(f"FAILED: listed RecId {rows[0]['rec_id']} but GET by key returned 404.")
            return 1
        summary = {k: inc.get(k) for k in ("rec_id", "number", "status", "priority", "owner_team", "created_on")}
        print("SUCCESS: read one Incident")
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    except IvantiError as exc:
        print(f"FAILED: {exc.message}")
        if exc.url:
            print(f"URL     : {exc.url}")
        if exc.status:
            print(f"HTTP    : {exc.status}")
        return 1
    finally:
        if client:
            await client.aclose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Read one Incident from Ivanti and report success or the exact error.")
    ap.add_argument("--env", help="Environment name (default: APP_ENV)")
    sys.exit(asyncio.run(main(ap.parse_args().env)))
