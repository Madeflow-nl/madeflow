"""Tests voor KassaSettingsForm (auto-lock-tijd + lock-na-verkoop).

PLAN_KASSA_PINCODE_LOGIN COMMIT_8a. Vaste keuzes -> negatieve/rare minuten
kunnen niet eens.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.forms import (
    FreeLinePresetActionForm,
    FreeLinePresetForm,
    KassaSettingsForm,
    RevokeDeviceForm,
)
from kassa.services.device_trust import enroll_device, revoke_device


class KassaSettingsFormTests(MadeFlowTestCase):
    def test_meldgrens_wordt_overgenomen(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "kassatelling_meldgrens": "25.00"},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_meldgrens(), Decimal("25.00"))

    def test_negatieve_meldgrens_wordt_geweigerd(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "kassatelling_meldgrens": "-1.00"},
            tenant=self.tenant,
        )

        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["kassatelling_meldgrens"], ["Kan niet negatief zijn."])

    def test_lege_meldgrens_valt_terug_op_de_standaard_en_niet_op_nul(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "kassatelling_meldgrens": ""},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_meldgrens(), Decimal("10.00"))

    def test_bedragen_met_punt_komma_en_duizendtal(self) -> None:
        gevallen = (
            ("250,00", "250"),
            ("250.00", "250"),
            ("1.250", "1250"),
            ("1.250,50", "1250.50"),
        )
        for veld in ("max_free_amount", "kassatelling_meldgrens"):
            for invoer, verwacht in gevallen:
                with self.subTest(veld=veld, invoer=invoer):
                    form = KassaSettingsForm(
                        data={"auto_lock_after_minutes": "0", veld: invoer}, tenant=self.tenant
                    )
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual(form.cleaned_data[veld], Decimal(verwacht))

    def test_kapotte_bedragen_geweigerd_niet_afgerond(self) -> None:
        for veld in ("max_free_amount", "kassatelling_meldgrens"):
            for invoer in ("12,34,56", "1.250.55", "abc", "-1", "1,250", "10,005"):
                with self.subTest(veld=veld, invoer=invoer):
                    form = KassaSettingsForm(
                        data={"auto_lock_after_minutes": "0", veld: invoer}, tenant=self.tenant
                    )
                    self.assertFalse(form.is_valid())
                    self.assertIn(veld, form.errors)

    def test_geldige_keuze_en_toggle(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "10", "lock_after_each_sale": "on"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["auto_lock_after_minutes"], 10)
        self.assertTrue(form.cleaned_data["lock_after_each_sale"])

    def test_uit_en_geen_toggle(self) -> None:
        form = KassaSettingsForm(data={"auto_lock_after_minutes": "0"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["auto_lock_after_minutes"], 0)
        self.assertFalse(form.cleaned_data["lock_after_each_sale"])

    def test_negatieve_minuten_geweigerd(self) -> None:
        form = KassaSettingsForm(data={"auto_lock_after_minutes": "-5"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("auto_lock_after_minutes", form.errors)

    def test_onbekende_keuze_geweigerd(self) -> None:
        form = KassaSettingsForm(data={"auto_lock_after_minutes": "7"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("auto_lock_after_minutes", form.errors)

    def test_max_free_amount_geldig(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "max_free_amount": "100.00"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["max_free_amount"], Decimal("100.00"))

    def test_max_free_amount_leeg_is_none(self) -> None:
        """Leeg veld = geen eigen plafond -> None (checkout valt terug op de default)."""
        form = KassaSettingsForm(data={"auto_lock_after_minutes": "0"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["max_free_amount"])

    def test_max_free_amount_negatief_geweigerd(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "max_free_amount": "-5"},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("max_free_amount", form.errors)

    def test_max_free_amount_nul_geweigerd(self) -> None:
        form = KassaSettingsForm(
            data={"auto_lock_after_minutes": "0", "max_free_amount": "0"},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("max_free_amount", form.errors)


class FreeLinePresetFormTests(MadeFlowTestCase):
    """FreeLinePresetForm: geldige preset + verplichte velden (Diversen-knop)."""

    def _data(self, **over: object) -> dict[str, object]:
        data: dict[str, object] = {
            "name": "Diversen 9%",
            "vat_category": self.vat_laag.pk,
            "ledger_category": "8001",
            "sort_order": "0",
            "is_active": "on",
        }
        data.update(over)
        return data

    def test_geldige_preset(self) -> None:
        form = FreeLinePresetForm(data=self._data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_naam_verplicht(self) -> None:
        form = FreeLinePresetForm(data=self._data(name=""), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_grootboek_verplicht(self) -> None:
        form = FreeLinePresetForm(data=self._data(ledger_category=""), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("ledger_category", form.errors)


class FreeLinePresetActionFormTests(MadeFlowTestCase):
    """FreeLinePresetActionForm: de buitendeur voor preset-acties (alleen een id)."""

    def test_geldig_preset_id(self) -> None:
        form = FreeLinePresetActionForm(data={"preset_id": "5"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["preset_id"], 5)

    def test_ontbrekend_preset_id_geweigerd(self) -> None:
        form = FreeLinePresetActionForm(data={}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("preset_id", form.errors)


class FreeLinePresetFormIsolationTests(TwoTenantTestCase):
    """De vat_category-keuze is tenant-gescoped: een vreemde categorie wordt geweigerd."""

    def test_vreemde_tenant_vatcategory_geweigerd(self) -> None:
        form = FreeLinePresetForm(
            data={
                "name": "X",
                "vat_category": self.other_vat_laag.pk,
                "ledger_category": "8001",
                "sort_order": "0",
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("vat_category", form.errors)


class RevokeDeviceFormTests(TwoTenantTestCase):
    """RevokeDeviceForm valideert tenant-gescoped (de noodknop)."""

    def setUp(self) -> None:
        super().setUp()
        self.device = enroll_device(self.tenant, self.user, "tok_revoke_form")

    def test_geldig_apparaat_van_eigen_tenant(self) -> None:
        form = RevokeDeviceForm(data={"device_id": self.device.pk}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.device, self.device)

    def test_onbekend_id_geweigerd(self) -> None:
        form = RevokeDeviceForm(data={"device_id": 999999}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_al_ingetrokken_apparaat_geweigerd(self) -> None:
        revoke_device(self.device, actor=self.user)
        form = RevokeDeviceForm(data={"device_id": self.device.pk}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_apparaat_van_andere_tenant_geweigerd(self) -> None:
        # device hoort bij self.tenant; tenant B mag het niet intrekken.
        form = RevokeDeviceForm(data={"device_id": self.device.pk}, tenant=self.other_tenant)
        self.assertFalse(form.is_valid())


class KasladeFormsTests(TwoTenantTestCase):
    """PLAN_KASLADES: formulieren van het blok Kaslades."""

    def test_nieuw_vraagt_een_naam(self) -> None:
        from kassa.forms_kaslades import KasladeNieuwForm

        self.assertFalse(KasladeNieuwForm({"naam": ""}, tenant=self.tenant).is_valid())
        self.assertTrue(KasladeNieuwForm({"naam": "Markt"}, tenant=self.tenant).is_valid())

    def test_koppel_alleen_eigen_toestellen_en_bestaande_lades(self) -> None:
        from kassa.forms_kaslades import KasladeKoppelForm
        from kassa.models import KassaTrustedDevice
        from kassa.models_kaslade import Kaslade, standaard_la

        lades = [
            standaard_la(self.tenant),
            Kaslade.objects.create(tenant=self.tenant, naam="Markt"),
        ]
        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="f", label="iPad"
        )
        form = KasladeKoppelForm(
            {f"toestel_{toestel.pk}": str(lades[1].pk), "toestel_999": str(lades[1].pk)},
            tenant=self.tenant,
            toestellen=[toestel],
            locaties=[],
            lades=lades,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.toestellen(), {toestel.pk: lades[1].pk})
        fout = KasladeKoppelForm(
            {f"toestel_{toestel.pk}": "12345"},
            tenant=self.tenant,
            toestellen=[toestel],
            locaties=[],
            lades=lades,
        )
        self.assertFalse(fout.is_valid())

    def test_uit_vraagt_een_getal(self) -> None:
        from kassa.forms_kaslades import KasladeUitForm

        self.assertFalse(KasladeUitForm({"la_id": "x"}, tenant=self.tenant).is_valid())
