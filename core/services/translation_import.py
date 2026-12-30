"""Gedeelde kern voor het toepassen van voorbereide vertalingen (docs/features/meertaligheid.md).

Elk domein levert typed adapters (bronmodel, vertaalmodel, relatienaam); er is geen
modelnaam-invoer. Verloop: actor controleren, alles vooraf valideren, en bij een echte
import in één transactie de bronnen locken, de bronhash opnieuw controleren en idempotent
schrijven. Eén fout rolt de hele aanvraag terug. Taalvrijgave telt niet: voorbereide
inhoud mag vóór vrijgave klaarstaan.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from django.db import models, transaction

from core.models import Tenant, TenantStaff
from core.services.activity_log import log_activity
from core.translation_content import (
    ContentContractError,
    PreparedText,
    ValidatedText,
    content_field,
    validate_prepared_text,
)
from core.translation_models import TranslatedText


class TranslationImportError(ValueError):
    """Import geweigerd; `code` is stabiel, `index` wijst het aangeleverde item aan."""

    def __init__(self, code: str, index: int | None = None) -> None:
        super().__init__(code if index is None else f"{code} (item {index})")
        self.code = code
        self.index = index


@dataclass(frozen=True)
class TranslationImportItem:
    """Eén aangeleverde vertaling voor één bronobject van deze tenant."""

    kind: str
    object_id: int
    field: str
    language: str
    source_hash: str
    translation_version: int
    text: str


@dataclass(frozen=True)
class ImportAdapter:
    """Typed koppeling van een inhoudssoort aan bron- en vertaalmodel."""

    kind: str
    sources: Callable[[Tenant], models.QuerySet[Any]]
    translation_model: type[TranslatedText]
    relation: str


@dataclass
class ImportResult:
    dry_run: bool
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    decisions: list[str] = field(default_factory=list)


def require_import_actor(tenant: Tenant, actor: Any) -> None:
    """Alleen een actieve superuser of actieve eigenaar van deze tenant mag importeren."""
    if actor is None or not getattr(actor, "is_authenticated", False) or not actor.is_active:
        raise TranslationImportError("actor_not_allowed")
    if actor.is_superuser:
        return
    staff = TenantStaff.objects.for_tenant(tenant).filter(user=actor, is_active=True).first()
    if staff is None or not staff.has_role(TenantStaff.ROLE_OWNER):
        raise TranslationImportError("actor_not_allowed")


def _validate(
    tenant: Tenant,
    items: Sequence[TranslationImportItem],
    adapters: Mapping[str, ImportAdapter],
    *,
    lock: bool,
) -> list[tuple[TranslationImportItem, Any, ValidatedText]]:
    """Bronnen ophalen (eventueel gelockt) en elk item tegen de actuele bron toetsen."""
    sources: dict[tuple[str, int], Any] = {}
    for kind in {item.kind for item in items}:
        adapter = adapters[kind]
        ids = {item.object_id for item in items if item.kind == kind}
        queryset = adapter.sources(tenant).filter(pk__in=ids).order_by("pk")
        if lock:
            queryset = queryset.select_for_update(of=("self",))
        sources.update(((kind, source.pk), source) for source in queryset)
    checked = []
    for index, item in enumerate(items):
        source = sources.get((item.kind, item.object_id))
        if source is None:
            raise TranslationImportError("unknown_object", index)
        try:
            spec = content_field(item.kind, item.field)
            prepared = PreparedText(
                kind=item.kind,
                field=item.field,
                language=item.language,
                source_hash=item.source_hash,
                translation_version=item.translation_version,
                text=item.text,
            )
            valid = validate_prepared_text(prepared, str(getattr(source, spec.field) or ""))
        except ContentContractError as exc:
            raise TranslationImportError(exc.code, index) from exc
        checked.append((item, source, valid))
    return checked


def _decide(existing: Any, valid: ValidatedText, index: int) -> str:
    """created, updated of unchanged; een oudere of botsende versie weigert de import."""
    if existing is None:
        return "created"
    if valid.translation_version < existing.translation_version:
        raise TranslationImportError("older_version", index)
    same = existing.text == valid.text and existing.source_hash == valid.source_hash
    if valid.translation_version == existing.translation_version:
        if not same:
            raise TranslationImportError("version_conflict", index)
        return "unchanged"
    return "updated"


def _existing(
    tenant: Tenant,
    checked: list[tuple[TranslationImportItem, Any, ValidatedText]],
    adapters: Mapping[str, ImportAdapter],
) -> dict[tuple[str, int, str, str], Any]:
    found: dict[tuple[str, int, str, str], Any] = {}
    for kind in {item.kind for item, _, _ in checked}:
        adapter = adapters[kind]
        ids = {item.object_id for item, _, _ in checked if item.kind == kind}
        rows = adapter.translation_model.objects.for_tenant(tenant).filter(  # type: ignore[attr-defined]
            **{f"{adapter.relation}_id__in": ids}
        )
        for row in rows:
            found[(kind, getattr(row, f"{adapter.relation}_id"), row.field, row.language)] = row
    return found


def _write(
    tenant: Tenant,
    actor: Any,
    checked: list[tuple[TranslationImportItem, Any, ValidatedText]],
    adapters: Mapping[str, ImportAdapter],
    result: ImportResult,
) -> None:
    existing = _existing(tenant, checked, adapters)
    for index, (item, source, valid) in enumerate(checked):
        adapter = adapters[item.kind]
        row: Any = existing.get((item.kind, source.pk, valid.field, valid.language))
        decision = _decide(row, valid, index)
        result.decisions.append(decision)
        setattr(result, decision, getattr(result, decision) + 1)
        if result.dry_run or decision == "unchanged":
            continue
        old_version = row.translation_version if row is not None else None
        if row is None:
            row = adapter.translation_model(  # type: ignore[misc]
                tenant=tenant, field=valid.field, language=valid.language
            )
            setattr(row, adapter.relation, source)
        row.text = valid.text
        row.source_hash = valid.source_hash
        row.translation_version = valid.translation_version
        row.save()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="content_vertaling_toegepast",
            target_type=item.kind,
            target_id=source.pk,
            target_label=str(source)[:200],
            changes={
                "field": valid.field,
                "language": valid.language,
                "translation_version": {"old": old_version, "new": valid.translation_version},
            },
        )


def apply_translations(
    *,
    tenant: Tenant,
    actor: Any,
    items: Sequence[TranslationImportItem],
    adapters: Mapping[str, ImportAdapter],
    dry_run: bool = True,
) -> ImportResult:
    """Valideer en (zonder dry-run) pas de vertalingen toe; alles of niets.

    Waarheids-contract: dry-run schrijft niets. Een echte import lockt de bronnen,
    controleert de bronhash opnieuw binnen de transactie en schrijft idempotent; elke
    fout (vreemde tenant of soort, verouderde bron, onveilige tekst, oudere of
    botsende versie, dubbel item) rolt de hele aanvraag terug. Prijs, voorraad en
    andere bronvelden worden nooit geschreven.
    """
    require_import_actor(tenant, actor)
    keys = set()
    for index, item in enumerate(items):
        if item.kind not in adapters:
            raise TranslationImportError("unknown_kind", index)
        key = (item.kind, item.object_id, item.field, item.language)
        if key in keys:
            raise TranslationImportError("duplicate_item", index)
        keys.add(key)
    result = ImportResult(dry_run=dry_run)
    checked = _validate(tenant, items, adapters, lock=False)
    if dry_run:
        _write(tenant, actor, checked, adapters, result)
        return result
    with transaction.atomic():
        checked = _validate(tenant, items, adapters, lock=True)
        _write(tenant, actor, checked, adapters, result)
    return result
