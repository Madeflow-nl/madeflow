"""Render-smoke voor het recepten-import controlescherm (review-v2-COMMIT_3).

Dun: de pagina rendert en bevat de COMMIT_3-bindings (bewerkbare gram-cel + de
afgeleide-weergave + de voordeeg-%-regel). De reken-/edit-logica zelf is server-side
getest in COMMIT_1/2 (`test_review_calc.py`, `test_recipe_import_review.py`); hier
bewaken we alleen dat de UI-haakjes in de template blijven staan.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models_import import RecipeImport


class RecipeImportPageRenderTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        get_user_model().objects.create_superuser(username="admin", password="adminpass")
        self.super_client = Client()
        self.super_client.login(username="admin", password="adminpass")
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="review",
            raw_parse={"recipes": [], "components": [], "children": [], "flags": []},
        )

    def test_pagina_bevat_gram_edit_en_voordeeg_pct_bindings(self) -> None:
        url = reverse("recipes:recipe_import_page", args=[self.imp.pk])
        resp = self.super_client.get(url)

        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        # Gram-cel bewerkbaar (gram-edit) + alleen-bij-gram-modus + de afgeleide-weergave.
        self.assertIn("saveGram(", html)
        self.assertIn("ri-gram-input", html)
        self.assertIn("isGramMode(r)", html)
        self.assertIn("displayPct(r, ii)", html)
        # Voordeeg-aandeel onder de tabel.
        self.assertIn("ri-detail-pct", html)
        # COMMIT_5b: match-voorstel + koppel-picker + hoofdrecept-conflict-keuze.
        self.assertIn("linkExisting(", html)
        self.assertIn("ri-picker", html)
        self.assertIn("resolveConflict(r", html)

    def test_controlescherm_bevat_transparantie_melding(self) -> None:
        # COMMIT_6: de AI-transparantie-melding staat op het controlescherm. Whitespace
        # genormaliseerd, want de copy loopt in de template over meerdere regels.
        url = reverse("recipes:recipe_import_page", args=[self.imp.pk])
        text = " ".join(self.super_client.get(url).content.decode().split())
        self.assertIn("Gelezen met AI - je recepten blijven van jou", text)
        self.assertIn("niet gebruikt om AI-modellen te trainen", text)
        self.assertIn("Het bronbestand verdwijnt na 90 dagen", text)
        # Geen lekkende template-comment (multi-regel {# #} rendert letterlijk).
        self.assertNotIn("{#", text)

    def test_upload_scherm_bevat_transparantie_melding(self) -> None:
        # COMMIT_6: dezelfde melding staat OOK op het upload-scherm (vóór je het bestand afstaat).
        text = " ".join(
            self.super_client.get(reverse("recipes:recipe_import_start")).content.decode().split()
        )
        self.assertIn("Gelezen met AI - je recepten blijven van jou", text)
        self.assertIn("geanonimiseerd patroon", text)
        self.assertIn("Het bronbestand verdwijnt na 90 dagen", text)
        self.assertNotIn("{#", text)

    def test_upload_scherm_toont_recente_imports_met_link(self) -> None:
        # Review-v2 follow-up: een import terugvinden na wegklikken (anders ben je 'm kwijt).
        html = self.super_client.get(reverse("recipes:recipe_import_start")).content.decode()
        self.assertIn("Recente imports", html)
        self.assertIn(self.imp.source_filename, html)
        self.assertIn(reverse("recipes:recipe_import_page", args=[self.imp.pk]), html)

    def test_upload_scherm_ondersteunt_meerdere_bestanden(self) -> None:
        # Fan-out: meerdere bestanden tegelijk kiezen (elk een eigen import). De
        # file-input is multi-file en de resultaatlijst-binding staat in de template.
        html = self.super_client.get(reverse("recipes:recipe_import_start")).content.decode()
        self.assertIn("multiple", html)
        self.assertIn('x-for="r in results"', html)
        self.assertIn("schermUrl(r.importId)", html)
