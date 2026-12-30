"""Instellingen > Afhaallocaties: extra open dagen opslaan, wijzigen en weigeren."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.forms import LocatieForm
from orders.models import PickupLocation

EXTRA = {"2026-12-23": {"from": "08:00", "until": "13:00"}}
DO_ZO = (
    '{"1": {"open": false, "from": "", "until": ""}, "2": {"open": false, "from": "", "until": ""},'
    ' "3": {"open": false, "from": "", "until": ""},'
    ' "4": {"open": true, "from": "08:00", "until": "13:00"},'
    ' "5": {"open": true, "from": "08:00", "until": "13:00"},'
    ' "6": {"open": true, "from": "08:00", "until": "13:00"},'
    ' "7": {"open": true, "from": "08:00", "until": "13:00"}}'
)


class SettingsLocatiesExtraDaysTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 11, 15, 9, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        owner = get_user_model().objects.create_user(username="extra-owner", password="x")
        TenantStaff.objects.create(user=owner, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(owner)
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Voorbeeld", type="shop", open_days=[4, 5, 6, 7]
        )

    def _update(self, location: PickupLocation, **extra: Any) -> Any:
        data: dict[str, Any] = {
            "action": "update",
            "location_id": str(location.pk),
            "name": location.name,
            "type": "shop",
            "is_active": "on",
        }
        data.update(extra)
        return self.client.post(self.url, data, follow=True)

    def test_update_slaat_extra_dag_op(self) -> None:
        self._update(
            self.winkel, extra_date=["2026-12-23"], extra_from=["08:00"], extra_until=["13:00"]
        )

        self.winkel.refresh_from_db()
        self.assertEqual(self.winkel.extra_open_days, EXTRA)

    def test_update_zonder_rijen_haalt_komende_extra_dagen_weg(self) -> None:
        self.winkel.extra_open_days = EXTRA
        self.winkel.save(update_fields=["extra_open_days"])

        self._update(self.winkel)

        self.winkel.refresh_from_db()
        self.assertEqual(self.winkel.extra_open_days, {})

    def test_create_slaat_extra_dag_op_volgens_het_ingestuurde_weekschema(self) -> None:
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Nieuw punt",
                "type": "shop",
                "opening_schedule": DO_ZO,
                "extra_date": ["2026-12-23"],
                "extra_from": ["08:00"],
                "extra_until": ["13:00"],
                "is_active": "on",
            },
        )

        location = PickupLocation.objects.get(tenant=self.tenant, name="Nieuw punt")
        self.assertEqual(location.extra_open_days, EXTRA)

    def test_gewone_open_dag_wordt_geweigerd_en_niets_opgeslagen(self) -> None:
        response = self._update(
            self.winkel, extra_date=["2026-12-25"], extra_from=["08:00"], extra_until=["11:00"]
        )

        self.winkel.refresh_from_db()
        self.assertEqual(self.winkel.extra_open_days, {})
        self.assertContains(response, "Op vrijdag is deze locatie al open.")

    def test_fout_in_een_rij_laat_ook_de_andere_velden_ongemoeid(self) -> None:
        self._update(
            self.winkel,
            name="Andere naam",
            extra_date=["2026-12-23"],
            extra_from=["13:00"],
            extra_until=["08:00"],
        )

        self.winkel.refresh_from_db()
        self.assertEqual(self.winkel.name, "Bakkerij Voorbeeld")
        self.assertEqual(self.winkel.extra_open_days, {})

    def test_rommel_in_het_weekschema_geeft_een_melding_en_geen_crash(self) -> None:
        # Koude blik 15 nov 2026: de open dagen worden uit het ingestuurde weekschema
        # afgeleid; rommel daarin mag geen 500 geven.
        for rommel in ("5", '{"a": {"open": true}}', "[1, 2]"):
            with self.subTest(rommel=rommel):
                response = self._update(
                    self.winkel,
                    opening_schedule=rommel,
                    extra_date=["2026-12-23"],
                    extra_from=["08:00"],
                    extra_until=["13:00"],
                )
                self.assertEqual(response.status_code, 200)
                self.winkel.refresh_from_db()
                self.assertEqual(self.winkel.extra_open_days, {})

    def test_locatie_van_andere_tenant_is_niet_te_wijzigen(self) -> None:
        ander = PickupLocation.objects.create(
            tenant=self.other_tenant, name="Andere bakkerij", type="shop", open_days=[4, 5, 6, 7]
        )

        self._update(ander, extra_date=["2026-12-23"], extra_from=["08:00"], extra_until=["13:00"])

        ander.refresh_from_db()
        self.assertEqual(ander.extra_open_days, {})


class LocatieFormExtraDaysTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 11, 15, 9, 0, 0)

    def test_form_levert_het_json_veld_in_cleaned_data(self) -> None:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Voorbeeld", open_days=[4, 5, 6, 7]
        )
        form = LocatieForm(
            {
                "location_id": str(location.pk),
                "name": "Bakkerij Voorbeeld",
                "type": "shop",
                "extra_date": ["2026-12-23"],
                "extra_from": ["08:00"],
                "extra_until": ["13:00"],
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["extra_open_days"], EXTRA)

    def test_form_zonder_rijen_is_geldig_met_leeg_veld(self) -> None:
        form = LocatieForm({"name": "Markt", "type": "market"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["extra_open_days"], {})

    def test_form_fout_staat_op_het_rijveld(self) -> None:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij Voorbeeld", open_days=[4, 5, 6, 7]
        )
        form = LocatieForm(
            {
                "location_id": str(location.pk),
                "name": "Bakkerij Voorbeeld",
                "type": "shop",
                "extra_date": ["2026-11-11"],
                "extra_from": ["08:00"],
                "extra_until": ["13:00"],
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("extra_date", form.errors)


class SettingsLocatiesExtraDaysRenderTests(FrozenTimeMixin, TwoTenantTestCase):
    """Het blok "Extra open dagen" en de kaartregel op de instellingenpagina."""

    FIXED_NOW = datetime(2026, 11, 15, 9, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        owner = get_user_model().objects.create_user(username="extra-render", password="x")
        TenantStaff.objects.create(user=owner, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(owner)
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            type="shop",
            open_days=[4, 5, 6, 7],
            extra_open_days={
                "2026-11-04": {"from": "07:00", "until": "09:00"},  # verleden
                "2026-12-23": {"from": "08:00", "until": "13:00"},
            },
        )

    def test_kaart_en_formulier_tonen_de_komende_extra_dag(self) -> None:
        page = self.client.get(self.url).content.decode()

        self.assertIn("Extra open: wo 23-12-2026 08:00-13:00", page)
        self.assertIn(f'id="extra_date_{self.winkel.pk}_1"', page)
        self.assertIn('value="2026-12-23"', page)
        self.assertIn('aria-label="Extra dag 23-12-2026 verwijderen"', page)
        self.assertIn("+ Extra dag toevoegen", page)

    def test_verleden_extra_dag_wordt_niet_getoond(self) -> None:
        page = self.client.get(self.url).content.decode()

        self.assertNotIn("04-11-2026", page)
        self.assertNotIn('value="2026-11-04"', page)

    def test_elk_formulier_heeft_een_lege_rij_en_het_script_is_geladen(self) -> None:
        page = self.client.get(self.url).content.decode()

        self.assertIn('id="extra_date_new_new"', page)
        self.assertIn(f'id="extra_date_{self.winkel.pk}_new"', page)
        self.assertIn("js/settings/locatie-extra-dagen.js", page)

    def test_opslaan_met_de_getoonde_rij_houdt_verleden_en_komende_dag(self) -> None:
        # Wat de pagina toont terugsturen mag niets kwijtraken, ook de verborgen verleden dag niet.
        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(self.winkel.pk),
                "name": self.winkel.name,
                "type": "shop",
                "is_active": "on",
                "extra_date": ["2026-12-23", ""],
                "extra_from": ["08:00", ""],
                "extra_until": ["13:00", ""],
            },
        )

        self.winkel.refresh_from_db()
        self.assertEqual(sorted(self.winkel.extra_open_days), ["2026-11-04", "2026-12-23"])
