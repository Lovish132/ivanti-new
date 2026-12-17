"""Mock tenant schema - business objects with Ivanti's default field names.

Columns are named exactly like the fields in a standard Ivanti Neurons for ITSM
tenant (plus the NEW objects/fields the client creates). ivanti_mapping.yaml maps the
code's logical names onto these.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class _BO:
    """Mixin metadata used by the generic tenant store."""
    __logical_key__ = ""
    __auto_number__ = None            # (field, first value) or None
    __created_field__ = "CreatedDateTime"
    __modified_field__ = "LastModDateTime"


class Employee(Base, _BO):
    __tablename__ = "employee"
    __logical_key__ = "employee"
    __created_field__ = "CreatedDateTime"
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    DisplayName: Mapped[str] = mapped_column(String(200))
    FirstName: Mapped[str | None] = mapped_column(String(100))
    LastName: Mapped[str | None] = mapped_column(String(100))
    PrimaryEmail: Mapped[str] = mapped_column(String(200), index=True)
    Phone1: Mapped[str | None] = mapped_column(String(50))
    Department: Mapped[str | None] = mapped_column(String(100))
    PreferredLanguage: Mapped[str | None] = mapped_column(String(10))   # NEW field (the client adds)
    Status: Mapped[str | None] = mapped_column(String(30))
    # Mock simplification: Ivanti assigns roles through the Employee -> Role relationship.
    Roles: Mapped[str | None] = mapped_column(String(200))      # comma-separated role names
    IsAgent: Mapped[bool] = mapped_column(Boolean, default=False)
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class Contact(Base, _BO):
    __tablename__ = "contact"
    __logical_key__ = "contact"
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    DisplayName: Mapped[str] = mapped_column(String(200))
    FirstName: Mapped[str | None] = mapped_column(String(100))
    LastName: Mapped[str | None] = mapped_column(String(100))
    PrimaryEmail: Mapped[str] = mapped_column(String(200), index=True)
    Phone1: Mapped[str | None] = mapped_column(String(50))
    OrganizationName: Mapped[str | None] = mapped_column(String(200))
    PreferredLanguage: Mapped[str | None] = mapped_column(String(10))   # NEW field (the client adds)
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class Incident(Base, _BO):
    __tablename__ = "incident"
    __logical_key__ = "incident"
    __auto_number__ = ("IncidentNumber", 10001)
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    IncidentNumber: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    Status: Mapped[str | None] = mapped_column(String(50))
    Priority: Mapped[str | None] = mapped_column(String(10))
    Subject: Mapped[str | None] = mapped_column(String(500))
    Symptom: Mapped[str | None] = mapped_column(Text)
    Category: Mapped[str | None] = mapped_column(String(100))
    Service: Mapped[str | None] = mapped_column(String(100))
    OwnerTeam: Mapped[str | None] = mapped_column(String(100))
    Owner: Mapped[str | None] = mapped_column(String(100))
    Source: Mapped[str | None] = mapped_column(String(30))
    ProfileLink_RecID: Mapped[str | None] = mapped_column(String(32))
    ProfileLink_Category: Mapped[str | None] = mapped_column(String(30))
    ProfileFullName: Mapped[str | None] = mapped_column(String(200))
    Email: Mapped[str | None] = mapped_column(String(200))
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class ServiceReq(Base, _BO):
    __tablename__ = "servicereq"
    __logical_key__ = "servicereq"
    __auto_number__ = ("ServiceReqNumber", 20001)
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    ServiceReqNumber: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    Status: Mapped[str | None] = mapped_column(String(50))
    Urgency: Mapped[str | None] = mapped_column(String(20))
    Subject: Mapped[str | None] = mapped_column(String(500))
    Symptom: Mapped[str | None] = mapped_column(Text)
    Service: Mapped[str | None] = mapped_column(String(100))
    OwnerTeam: Mapped[str | None] = mapped_column(String(100))
    Owner: Mapped[str | None] = mapped_column(String(100))
    Source: Mapped[str | None] = mapped_column(String(30))
    ProfileLink_RecID: Mapped[str | None] = mapped_column(String(32))
    ProfileLink_Category: Mapped[str | None] = mapped_column(String(30))
    ProfileFullName: Mapped[str | None] = mapped_column(String(200))
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class JournalEmail(Base, _BO):
    """Journal.Email - linked to its parent (Incident/ServiceReq) via ParentLink."""
    __tablename__ = "journal_email"
    __logical_key__ = "journal_email"
    __modified_field__ = None
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    Category: Mapped[str] = mapped_column(String(30), default="Email")
    Subject: Mapped[str | None] = mapped_column(String(500))
    EmailBody: Mapped[str | None] = mapped_column(Text)
    FromAddress: Mapped[str | None] = mapped_column(String(200))
    ToAddress: Mapped[str | None] = mapped_column(String(200))
    Direction: Mapped[str | None] = mapped_column(String(20))
    CcAddress: Mapped[str | None] = mapped_column(String(500))
    MessageId: Mapped[str | None] = mapped_column(String(255), index=True)     # RFC 5322 Message-ID (threading)
    InReplyTo: Mapped[str | None] = mapped_column(String(1000))                # In-Reply-To / References received
    TranslateBeforeSend: Mapped[bool] = mapped_column(Boolean, default=False)   # NEW field (the client adds)
    SendStatus: Mapped[str | None] = mapped_column(String(20))                  # Draft | Sent | Failed
    ParentLink_RecID: Mapped[str] = mapped_column(String(32), index=True)
    ParentLink_Category: Mapped[str] = mapped_column(String(50))
    CreatedBy: Mapped[str | None] = mapped_column(String(100))
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class JournalNote(Base, _BO):
    """Journal.Notes - agent notes linked to the parent via ParentLink."""
    __tablename__ = "journal_note"
    __logical_key__ = "journal_note"
    __modified_field__ = None
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    Category: Mapped[str] = mapped_column(String(30), default="Notes")
    Subject: Mapped[str | None] = mapped_column(String(500))
    NotesBody: Mapped[str | None] = mapped_column(Text)
    IsCustomerVisible: Mapped[bool] = mapped_column(Boolean, default=False)   # NEW field (the client adds)
    ParentLink_RecID: Mapped[str] = mapped_column(String(32), index=True)
    ParentLink_Category: Mapped[str] = mapped_column(String(50))
    CreatedBy: Mapped[str | None] = mapped_column(String(100))
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class Translation(Base, _BO):
    """NEW object the client creates. One record per translated field; originals untouched."""
    __tablename__ = "dt_translation"
    __logical_key__ = "translation"
    __created_field__ = "CreatedOn"
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    ParentObject: Mapped[str] = mapped_column(String(50))
    ParentRecId: Mapped[str] = mapped_column(String(32), index=True)
    SourceField: Mapped[str] = mapped_column(String(100))
    SourceLang: Mapped[str | None] = mapped_column(String(10))
    TargetLang: Mapped[str | None] = mapped_column(String(10))
    TranslatedText: Mapped[str | None] = mapped_column(Text)
    Direction: Mapped[str] = mapped_column(String(20))      # inbound | outbound | on_demand
    Status: Mapped[str] = mapped_column(String(20))         # pending | done | failed | skipped
    Engine: Mapped[str | None] = mapped_column(String(30))
    ErrorCode: Mapped[str | None] = mapped_column(String(50))
    ErrorMessage: Mapped[str | None] = mapped_column(String(500))
    JobId: Mapped[str | None] = mapped_column(String(64))
    CharCount: Mapped[int | None] = mapped_column(Integer)
    RequestedBy: Mapped[str | None] = mapped_column(String(100))     # agent (B, C) or "System" (A)
    Edited: Mapped[bool] = mapped_column(Boolean, default=False)     # C: agent changed the machine translation
    SentLang: Mapped[str | None] = mapped_column(String(10))         # C: language actually sent
    SourceText: Mapped[str | None] = mapped_column(Text)             # exact text translated (C: the agent's original)
    MachineText: Mapped[str | None] = mapped_column(Text)            # C: engine output before the agent's edit
    SourceHash: Mapped[str | None] = mapped_column(String(64), index=True)  # SHA-256 of the source (cache/reuse)
    Superseded: Mapped[bool] = mapped_column(Boolean, default=False)  # replaced by a re-translation
    CreatedOn: Mapped[datetime | None] = mapped_column(DateTime)
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class TranslationSettings(Base, _BO):
    """NEW singleton settings object the client creates."""
    __tablename__ = "dt_translationsettings"
    __logical_key__ = "translation_settings"
    __created_field__ = "LastModDateTime"
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    MasterEnabled: Mapped[bool] = mapped_column(Boolean, default=True)
    AutoTranslateInbound: Mapped[bool] = mapped_column(Boolean, default=True)
    AutoRetranslateOnUpdate: Mapped[bool | None] = mapped_column(Boolean, default=True)   # Summary/Description edited
    ServiceDeskLanguage: Mapped[str] = mapped_column(String(10))
    EnabledObjectsFields: Mapped[str] = mapped_column(Text)
    OnDemandEnabled: Mapped[bool] = mapped_column(Boolean, default=False)
    OutboundEnabled: Mapped[bool] = mapped_column(Boolean, default=False)
    AsyncThresholdChars: Mapped[int] = mapped_column(Integer)
    AllowedLanguages: Mapped[str | None] = mapped_column(Text)          # JSON list
    PreviewRequired: Mapped[bool] = mapped_column(Boolean, default=True)
    AllowEditTranslation: Mapped[bool] = mapped_column(Boolean, default=True)
    IncludeOriginal: Mapped[bool] = mapped_column(Boolean, default=True)
    IncludeOriginalPosition: Mapped[str | None] = mapped_column(String(10))   # above | below
    AddDisclaimer: Mapped[bool] = mapped_column(Boolean, default=True)
    DisclaimerTexts: Mapped[str | None] = mapped_column(Text)           # JSON {lang: text}
    RequestTimeoutSeconds: Mapped[int | None] = mapped_column(Integer)
    CacheEnabled: Mapped[bool] = mapped_column(Boolean, default=True)
    TargetLangFallbackOrder: Mapped[str | None] = mapped_column(Text)   # JSON list
    LastModDateTime: Mapped[datetime | None] = mapped_column(DateTime)


class TranslationLog(Base, _BO):
    """NEW (optional) object: one row per call to the translation service. Metadata only, never text."""
    __tablename__ = "dt_translationlog"
    __logical_key__ = "translation_log"
    __created_field__ = "CreatedDateTime"
    __modified_field__ = None
    RecId: Mapped[str] = mapped_column(String(32), primary_key=True)
    Flow: Mapped[str | None] = mapped_column(String(20))            # inbound | on_demand | outbound | test
    Operation: Mapped[str | None] = mapped_column(String(30))       # detect | translate | translate_async | job | back_translate
    ParentObject: Mapped[str | None] = mapped_column(String(50))
    ParentRecId: Mapped[str | None] = mapped_column(String(32), index=True)
    SourceLang: Mapped[str | None] = mapped_column(String(10))
    TargetLang: Mapped[str | None] = mapped_column(String(10))
    CharCount: Mapped[int | None] = mapped_column(Integer)
    Engine: Mapped[str | None] = mapped_column(String(30))
    Status: Mapped[str | None] = mapped_column(String(20))          # ok | failed
    ErrorCode: Mapped[str | None] = mapped_column(String(50))
    LatencyMs: Mapped[int | None] = mapped_column(Integer)
    RequestedBy: Mapped[str | None] = mapped_column(String(100))
    Environment: Mapped[str | None] = mapped_column(String(20))
    CreatedDateTime: Mapped[datetime | None] = mapped_column(DateTime)


# ---- demo-only (not Ivanti objects) ----
class ProcessingLog(Base):
    """Live log of Email Listener + workflow steps shown in the UI. Metadata only."""
    __tablename__ = "demo_processing_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trace_id: Mapped[str | None] = mapped_column(String(36), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime)
    stage: Mapped[str] = mapped_column(String(40))
    level: Mapped[str] = mapped_column(String(10))   # info | ok | warn | error
    message: Mapped[str] = mapped_column(String(1000))
    ref: Mapped[str | None] = mapped_column(String(100))


BUSINESS_OBJECTS: dict[str, type] = {
    m.__logical_key__: m
    for m in (Employee, Contact, Incident, ServiceReq, JournalEmail, JournalNote, Translation, TranslationSettings,
              TranslationLog)
}
