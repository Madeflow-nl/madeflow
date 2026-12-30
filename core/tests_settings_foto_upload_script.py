"""Elke instellingentab met een foto-upload laadt het upload-script (anders JS-fouten, geen voorbeeld)."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings

from core.test_base import MadeFlowTestCase

TEMPLATES = Path(settings.BASE_DIR) / "templates" / "settings"
# Tabbestand of partial met de upload -> tab_slug
TAB_VAN = {
    "_tab_uitstraling.html": "uitstraling",
    "_tab_teksten.html": "teksten",
    "_tab_locaties.html": "locaties",
    "_tab_pakbon.html": "pakbon",
    "_paginas_blokken.html": "paginas",
    "_agenda_fields.html": "agenda",
    "_card_verzendmails.html": "bestelproces",
}


class FotoUploadScriptTests(MadeFlowTestCase):
    def test_elke_tab_met_upload_laadt_het_script(self) -> None:
        html = (TEMPLATES / "settings.html").read_text()
        script = html.index("image-upload-field.js")
        start = html.rindex("{% if ", 0, script)
        voorwaarde = html[start : html.index("%}", start)]
        for bestand, tab in TAB_VAN.items():
            with self.subTest(tab=tab):
                self.assertIn("_image_upload_field.html", (TEMPLATES / bestand).read_text())
                self.assertIn(f"active_tab == '{tab}'", voorwaarde)

    def test_geen_onbekende_tab_met_upload(self) -> None:
        met_upload = {
            p.name
            for p in TEMPLATES.glob("*.html")
            if p.name != "settings.html" and "_image_upload_field.html" in p.read_text()
        }
        self.assertEqual(met_upload, set(TAB_VAN))
