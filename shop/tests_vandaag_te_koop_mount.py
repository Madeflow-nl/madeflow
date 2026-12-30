"""Het montagepunt van het venster "Vandaag nog te koop" op de bestelsite."""

from __future__ import annotations

from django.template.loader import render_to_string

from core.test_base import MadeFlowTestCase


class VandaagTeKoopMontagepuntTests(MadeFlowTestCase):
    def _render(self) -> str:
        return render_to_string(
            "webshop/includes/_vandaag_te_koop.html",
            {"tenant": self.tenant, "static_version": "t"},
        )

    def test_standaard_staat_er_niets(self) -> None:
        self.assertEqual(self._render().strip(), "")

    def test_met_de_schakelaar_aan_staan_montagepunt_script_en_opmaak_er(self) -> None:
        self.tenant.vandaag_te_koop_publiek = True
        html = self._render()
        self.assertIn('id="vandaag-te-koop"', html)
        self.assertIn('data-url="/api/winkel/vandaag/"', html)
        self.assertIn("hidden", html)
        self.assertIn("js/webshop/vandaag-te-koop.js", html)
        self.assertIn("_vandaag-te-koop.css", html)
        self.assertIn('data-titel="Vandaag nog te koop in de bakkerij"', html)

    def test_beide_basis_sjablonen_laden_het_montagepunt(self) -> None:
        from pathlib import Path

        from django.conf import settings

        for pad in ("templates/webshop/base.html", "templates/webshop/thema/base.html"):
            with self.subTest(pad=pad):
                bron = (Path(settings.BASE_DIR) / pad).read_text()
                self.assertIn('{% include "webshop/includes/_vandaag_te_koop.html" %}', bron)
