"""Seed the mock tenant from config/seed.yaml (only when the DB is empty)."""
from __future__ import annotations

from datetime import timedelta

from .config import get_settings, load_yaml, resolve
from .mapping import get_mapping
from .tenant import store
from .flows.cache import source_hash


def _create(key: str, logical: dict, **tenant_extra) -> dict:
    om = get_mapping().obj(key)
    data = om.to_tenant({k: v for k, v in logical.items() if v is not None})
    data.update(tenant_extra)
    return store.create(key, data, om.display_name, fire_hooks=False)


def default_settings_record() -> dict:
    """The DT_TranslationSettings record as seeded from app.yaml (logical names)."""
    import json
    d = get_settings().translation_defaults
    return {
        "master_enabled": d.master_enabled, "auto_translate_inbound": d.auto_translate_inbound,
        "auto_retranslate_on_update": d.auto_retranslate_on_update,
        "service_desk_language": d.service_desk_language, "enabled_objects_fields": d.enabled_objects_fields,
        "on_demand_enabled": d.on_demand_enabled, "outbound_enabled": d.outbound_enabled,
        "async_threshold_chars": d.async_threshold_chars,
        "allowed_languages": json.dumps(d.allowed_languages or get_settings().languages),
        "preview_required": d.preview_required, "allow_edit_translation": d.allow_edit_translation,
        "include_original": d.include_original, "include_original_position": d.include_original_position,
        "add_disclaimer": d.add_disclaimer, "disclaimer_texts": json.dumps(d.disclaimer_texts, ensure_ascii=False),
        "request_timeout_seconds": d.request_timeout_seconds, "cache_enabled": d.cache_enabled,
        "target_lang_fallback_order": json.dumps(d.target_lang_fallback_order),
    }


def load_seed() -> dict:
    return load_yaml(resolve(get_settings().app.seed_file))


def seed_if_empty() -> bool:
    if store.count("employee") > 0:
        return False
    seed = load_seed()
    m = get_mapping()
    s = get_settings()
    people: dict[str, tuple[str, dict]] = {}

    for e in seed.get("employees", []):
        rec = _create("employee", {k: v for k, v in e.items() if k != "key"})
        people[e["key"]] = ("employee", rec)
    for c in seed.get("contacts", []):
        rec = _create("contact", {k: v for k, v in c.items() if k != "key"})
        people[c["key"]] = ("contact", rec)

    d = s.translation_defaults
    _create("translation_settings", default_settings_record())

    for key, items in (("incident", seed.get("incidents", [])), ("servicereq", seed.get("service_requests", []))):
        om = m.obj(key)
        for it in items:
            person_key, person = people[it["customer"]]
            created = store.utcnow() - timedelta(days=it.get("days_ago", 0), hours=2)
            stamp = created.strftime("%Y-%m-%dT%H:%M:%SZ")
            logical = {k: it.get(k) for k in ("number", "status", "priority", "category", "service", "owner_team",
                                               "owner", "source", "subject", "symptom") if k in om.fields}
            logical.update(customer_rec_id=person[m.obj(person_key).f("rec_id")],
                           customer_category=m.obj(person_key).display_name,
                           customer_name=person[m.obj(person_key).f("display_name")])
            if "customer_email" in om.fields:
                logical["customer_email"] = person[m.obj(person_key).f("email")]
            parent = _create(key, logical, **{om.f("created_on"): stamp})
            parent_id = parent[om.f("rec_id")]
            # initial email in the journal
            _create("journal_email", {
                "category": "Email", "subject": it["subject"], "body": it["symptom"],
                "from_address": person[m.obj(person_key).f("email")],
                "to_address": s.email_listener.service_desk_address, "direction": "Incoming",
                "parent_rec_id": parent_id, "parent_category": om.display_name, "created_by": "Email Listener",
                "created_on": stamp,
            })
            for n in it.get("notes", []):
                _create("journal_note", {"category": "Notes", "subject": n["subject"], "body": n["body"],
                                         "parent_rec_id": parent_id, "parent_category": om.display_name,
                                         "created_by": n.get("created_by"),
                                         "created_on": (created + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")})
            for t in it.get("translations", []):
                skipped = t.get("skipped", False)
                _create("translation", {
                    "parent_object": om.display_name, "parent_rec_id": parent_id,
                    "source_field": om.f(t["field"]), "source_lang": t["source_lang"],
                    "target_lang": d.service_desk_language,
                    "translated_text": None if skipped else t["text"],
                    "direction": "inbound", "status": "skipped" if skipped else "done",
                    "engine": "mock", "char_count": len(it[t["field"]]),
                    "requested_by": "System", "source_hash": source_hash(it[t["field"]]), "source_text": it[t["field"]],
                    "created_on": (created + timedelta(seconds=4)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
    return True
