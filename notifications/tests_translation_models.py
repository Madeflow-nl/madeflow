"""Vertaalde eigen verzendmailteksten (COMMIT_35)."""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from core.translation_content import (
    ContentContractError,
    PreparedText,
    object_source_hash,
    validate_prepared_text,
)
from notifications.models import Verzendmails
from notifications.translation_models import VerzendmailsTranslation

ONDERWERP = "{voornaam}, je pakje zit in de doos"


class VerzendmailsTranslationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.mails = Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_onderwerp=ONDERWERP, ondertekening="Jan"
        )
        self.other_mails = Verzendmails.objects.create(tenant=self.other_tenant)

    def record(self, veld: str, **changes: Any) -> VerzendmailsTranslation:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "verzendmails": self.mails,
            "field": veld,
            "language": "en",
            "text": "{voornaam}, your parcel is packed",
            "source_hash": object_source_hash(self.mails, "verzendmails", veld),
            "translation_version": 1,
        }
        values.update(changes)
        return VerzendmailsTranslation.objects.create(**values)

    def test_translation_belongs_to_own_mail_settings_and_tenant(self) -> None:
        self.record("ingepakt_onderwerp")
        with self.assertRaises(ValueError):
            self.record("ingepakt_onderwerp", verzendmails=self.other_mails, language="de")
        with self.assertRaises(ValueError):
            self.record("ingepakt_onderwerp", tenant=self.other_tenant, language="fr")
        self.assertEqual(VerzendmailsTranslation.objects.for_tenant(self.tenant).count(), 1)

    def test_unknown_placeholder_is_never_stored(self) -> None:
        for text in ("{naam}, your parcel is packed", "{{ user.password }}"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.record("ingepakt_onderwerp", text=text)
        self.assertFalse(VerzendmailsTranslation.objects.exists())

    def test_contract_requires_the_same_placeholders_as_the_source(self) -> None:
        base: dict[str, Any] = {
            "kind": "verzendmails",
            "field": "ingepakt_onderwerp",
            "language": "fr",
            "source_hash": object_source_hash(self.mails, "verzendmails", "ingepakt_onderwerp"),
            "translation_version": 1,
        }
        ok = validate_prepared_text(
            PreparedText(**base, text="{voornaam}, ton colis est prêt"), ONDERWERP
        )
        self.assertEqual(ok.text, "{voornaam}, ton colis est prêt")
        with self.assertRaises(ContentContractError):
            validate_prepared_text(PreparedText(**base, text="Ton colis est prêt"), ONDERWERP)

    def test_signature_is_a_name_and_database_checks_allowlist(self) -> None:
        with self.assertRaises(ContentContractError):
            object_source_hash(self.mails, "verzendmails", "ondertekening")
        for changes in ({"field": "ondertekening"}, {"language": "nl"}):
            with self.subTest(changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.record("ingepakt_onderwerp", **changes)

    def test_deleting_mail_settings_removes_translations(self) -> None:
        self.record("ingepakt_onderwerp")
        self.mails.delete()
        self.assertFalse(VerzendmailsTranslation.objects.exists())
