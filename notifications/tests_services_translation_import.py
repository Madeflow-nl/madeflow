"""Gecontroleerde eigen verzendmailteksten toepassen (COMMIT_39)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail

from core.services import translation_import as kern
from core.services.translation_import import TranslationImportError, TranslationImportItem
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from notifications.models import Verzendmails
from notifications.services.translation_import import import_mail_translations
from notifications.translation_models import VerzendmailsTranslation

ONDERWERP = "{voornaam}, je pakje zit in de doos"
TEKST = "Hoi {voornaam},\n\n{inhoud} gaat {verzenddag} op weg."


class MailTranslationImportTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = User.objects.create_superuser(
            "platform", password="x-wachtwoord-1"
        )  # noqa: S106
        self.mails = Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_onderwerp=ONDERWERP, ingepakt_tekst=TEKST
        )
        self.other = Verzendmails.objects.create(tenant=self.other_tenant, ingepakt_onderwerp="Hoi")

    def item(self, source: Any, veld: str, text: str) -> TranslationImportItem:
        return TranslationImportItem(
            "verzendmails",
            source.pk,
            veld,
            "de",
            object_source_hash(source, "verzendmails", veld),
            1,
            text,
        )

    def items(self) -> list[TranslationImportItem]:
        return [
            self.item(self.mails, "ingepakt_onderwerp", "{voornaam}, dein Paket ist gepackt"),
            self.item(
                self.mails, "ingepakt_tekst", "Hallo {voornaam},\n\n{inhoud} geht {verzenddag} los."
            ),
        ]

    def run_import(self, items: list[TranslationImportItem], dry_run: bool = False) -> Any:
        return import_mail_translations(
            tenant=self.tenant, actor=self.admin, items=items, dry_run=dry_run
        )

    def test_dry_run_and_import_never_queue_or_send_mail(self) -> None:
        with patch("notifications.services.send_email") as send:
            self.assertEqual(self.run_import(self.items(), dry_run=True).created, 2)
            self.assertFalse(VerzendmailsTranslation.objects.exists())
            self.assertEqual(self.run_import(self.items()).created, 2)
        send.assert_not_called()
        self.assertEqual(mail.outbox, [])
        self.mails.refresh_from_db()
        self.assertEqual(self.mails.ingepakt_onderwerp, ONDERWERP)

    def test_placeholder_parity_and_tenant_boundary(self) -> None:
        cases = (
            ("placeholder_mismatch", self.item(self.mails, "ingepakt_onderwerp", "Dein Paket")),
            ("placeholder_mismatch", self.item(self.mails, "ingepakt_onderwerp", "{naam}, Paket")),
            ("unknown_object", self.item(self.other, "ingepakt_onderwerp", "Hallo")),
        )
        for code, bad in cases:
            with self.subTest(text=bad.text), self.assertRaises(TranslationImportError) as caught:
                self.run_import([self.items()[1], bad])
            self.assertEqual(caught.exception.code, code)
        self.assertFalse(VerzendmailsTranslation.objects.exists())

    def test_source_edit_during_import_rolls_back(self) -> None:
        real, calls = kern._validate, {"n": 0}

        def edit(*args: Any, **kwargs: Any) -> Any:
            calls["n"] += 1
            if calls["n"] == 2:
                Verzendmails.objects.filter(pk=self.mails.pk).update(ingepakt_tekst="Anders.")
            return real(*args, **kwargs)

        with patch.object(kern, "_validate", side_effect=edit):
            with self.assertRaises(TranslationImportError) as caught:
                self.run_import(self.items())
        self.assertEqual(caught.exception.code, "stale_source")
        self.assertFalse(VerzendmailsTranslation.objects.exists())
