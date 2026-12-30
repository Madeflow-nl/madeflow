"""Tests voor het Recepturen-instellingen-tab (standaard verliespercentages).

C1 (verlies-cascade): het number-veld bleef leeg omdat een NL-Decimal met
komma (``15,0``) ongeldig is in een ``<input type="number">``. De template
rendert de waarde nu met ``|unlocalize`` (punt), zodat de opgeslagen waarde
weer zichtbaar is.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.messages import get_messages
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe


class RecepturenSettingsWeergaveTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "recepturen"})

    def test_verliespercentages_renderen_met_punt(self) -> None:
        # Decimalen die NL-opmaak naar een komma zou trekken (15,0 / 12,5).
        self.tenant.default_production_loss = Decimal("15.0")
        self.tenant.default_bake_loss = Decimal("12.5")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        # Puntnotatie in de gerenderde value -> browser accepteert het getal.
        self.assertContains(response, 'value="15.0"')
        self.assertContains(response, 'value="12.5"')
        # Geen komma-variant (zou het number-veld leeg laten).
        self.assertNotContains(response, 'value="15,0"')
        self.assertNotContains(response, 'value="12,5"')


class RecepturenSettingsModalBackendTests(MadeFlowTestCase):
    """C3: afwijkende-recepten in de context + reset via de tab-POST."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "recepturen"})
        self.tenant.default_production_loss = Decimal("5.0")
        self.tenant.default_bake_loss = Decimal("10.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

    def _recipe(self, name: str, prod: Decimal | None, bake: Decimal | None) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            production_loss=prod,
            bake_loss=bake,
        )

    def test_context_bevat_alleen_afwijkende_recepten(self) -> None:
        afwijkend = self._recipe("Afwijkend", Decimal("18.0"), None)
        self._recipe("Geen-override", None, None)

        response = self.client.get(self.url)

        deviating = response.context["deviating_recipes"]
        self.assertEqual([r["id"] for r in deviating], [afwijkend.id])

    def test_post_met_aangevinkt_recept_wist_overrides(self) -> None:
        recept = self._recipe("Reset-mij", Decimal("18.0"), Decimal("3.0"))

        response = self.client.post(
            self.url,
            data={
                "default_production_loss": "5,0",
                "default_bake_loss": "10,0",
                "default_input_mode": "gram",
                "reset_recipe_ids": [recept.id],
            },
        )

        self.assertEqual(response.status_code, 302)
        recept.refresh_from_db()
        self.assertIsNone(recept.production_loss)
        self.assertIsNone(recept.bake_loss)

    def test_fout_in_een_recept_zet_standaard_en_recepten_terug(self) -> None:
        """R13c: standaard, herleiding en reset in één transactie (fail-closed, niet half)."""
        from unittest.mock import patch

        from django.core.exceptions import ValidationError

        recept = self._recipe("Reset-mij", Decimal("18.0"), Decimal("3.0"))
        oud = self.tenant.default_production_loss
        with patch(
            "production.views_settings.reset_recipe_loss_to_default",
            side_effect=ValidationError("kapot"),
        ):
            self.client.post(
                self.url,
                data={
                    "default_production_loss": "7,0",
                    "default_bake_loss": "10,0",
                    "default_input_mode": "gram",
                    "reset_recipe_ids": [recept.id],
                },
            )
        self.tenant.refresh_from_db()
        recept.refresh_from_db()
        self.assertEqual(self.tenant.default_production_loss, oud)
        self.assertEqual(recept.production_loss, Decimal("18.0"))

    def test_post_zonder_vinkjes_laat_recept_ongemoeid(self) -> None:
        recept = self._recipe("Blijf", Decimal("18.0"), None)

        self.client.post(
            self.url,
            data={
                "default_production_loss": "5,0",
                "default_bake_loss": "10,0",
                "default_input_mode": "gram",
            },
        )

        recept.refresh_from_db()
        self.assertEqual(recept.production_loss, Decimal("18.0"))

    def test_ongeldige_reset_selectie_waarschuwt_niet_stil(self) -> None:
        # Koude-blik #2: valt de recept-selectie om (bv. recept ondertussen weg),
        # dan wordt de standaard wel opgeslagen maar de bakker krijgt een
        # waarschuwing i.p.v. een stille "opgeslagen".
        recept = self._recipe("Blijf", Decimal("18.0"), None)

        response = self.client.post(
            self.url,
            data={
                "default_production_loss": "6,0",
                "default_bake_loss": "10,0",
                "default_input_mode": "gram",
                "reset_recipe_ids": [999999],  # niet-bestaand id -> form invalid
            },
        )

        self.assertEqual(response.status_code, 302)
        warnings = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertTrue(
            any("recept-selectie kon niet" in w for w in warnings),
            f"verwachtte een waarschuwing, kreeg: {warnings}",
        )
        # Standaard wel opgeslagen, het aangevinkte recept ongemoeid.
        recept.refresh_from_db()
        self.assertEqual(recept.production_loss, Decimal("18.0"))
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_production_loss, Decimal("6.0"))
