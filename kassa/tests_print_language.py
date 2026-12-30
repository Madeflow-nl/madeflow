"""Kassatelling-PDF onder een expliciete taal: gedeeld bewijsstuk (COMMIT_85)."""

from __future__ import annotations

from io import BytesIO
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from pypdf import PdfReader
from reportlab.platypus import SimpleDocTemplate

from core.models import TenantStaff
from kassa.pdfs.kastelling import genereer_kastelling_pdf
from kassa.tests_kastelling_backoffice import KastellingBackofficeTests
from kassa.tests_kastelling_model import maak_telling


def tekst(pdf: bytes) -> str:
    return " ".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingPrintLanguageTests(KastellingBackofficeTests):
    def test_renders_under_the_given_language_and_restores_the_request_language(self) -> None:
        telling = maak_telling(self.tenant)
        gezien: list[str | None] = []
        echte_build = SimpleDocTemplate.build

        def build(doc: Any, *args: Any, **kwargs: Any) -> Any:
            gezien.append(translation.get_language())
            return echte_build(doc, *args, **kwargs)

        with translation.override("fr"), patch.object(SimpleDocTemplate, "build", build):
            duits = genereer_kastelling_pdf(telling, self.tenant, language="de")
            self.assertEqual(translation.get_language(), "fr")
            nederlands = genereer_kastelling_pdf(telling, self.tenant, language="nl")
        self.assertEqual(gezien, ["de", "nl"])
        # Bedragen en coupures komen 1-op-1 uit het record, in elke taal gelijk.
        self.assertEqual(tekst(duits), tekst(nederlands))

    def test_shared_print_uses_tenant_default_not_the_staff_language(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "fr"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        TenantStaff.objects.filter(user=self.cashier).update(language_preference="de")
        telling = maak_telling(self.tenant)
        with patch(
            "kassa.pdfs.kastelling.genereer_kastelling_pdf", return_value=b"%PDF-1.4"
        ) as maker:
            resp = self.bo_client.get(
                reverse("kastelling:pdf", args=[telling.pk]), HTTP_HOST=self.bo_host
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(maker.call_args.kwargs["language"], "fr")
        self.assertEqual(TenantStaff.objects.get(user=self.cashier).language_preference, "de")
