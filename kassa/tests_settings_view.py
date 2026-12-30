"""Integratietests voor de Kassa-instellingen-tab (backoffice, eigenaar-gated).

PLAN_KASSA_PINCODE_LOGIN COMMIT_8a. De settings-router gate't alles op ROLE_OWNER;
hier: eigenaar slaat op (+ log_activity), niet-eigenaar wordt geweigerd.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings

from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaSettings
from kassa.services.device_trust import enroll_device, is_trusted
from orders.models import FreeLinePreset


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class KassaSettingsTabTests(MadeFlowTestCase):
    """/settings/kassa/ - eigenaar (self.user) mag, cashier niet."""

    URL = "/settings/kassa/"

    def test_eigenaar_ziet_de_tab(self) -> None:
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Kassa automatisch vergrendelen", resp.content.decode())

    def test_eigenaar_slaat_op_met_log(self) -> None:
        resp = self.client.post(
            self.URL,
            {"auto_lock_after_minutes": "10", "lock_after_each_sale": "on"},
        )
        self.assertEqual(resp.status_code, 302)
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(settings.auto_lock_after_minutes, 10)
        self.assertTrue(settings.lock_after_each_sale)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_settings_updated").exists()
        )

    def test_max_free_amount_slaat_op_met_log(self) -> None:
        resp = self.client.post(
            self.URL,
            {"auto_lock_after_minutes": "0", "max_free_amount": "100.00"},
        )
        self.assertEqual(resp.status_code, 302)
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(settings.max_free_amount, Decimal("100.00"))
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_settings_updated").exists()
        )

    def test_meldgrens_slaat_op(self) -> None:
        resp = self.client.post(
            self.URL,
            {"auto_lock_after_minutes": "0", "kassatelling_meldgrens": "25.00"},
        )

        self.assertEqual(resp.status_code, 302)
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(settings.kassatelling_meldgrens, Decimal("25.00"))

    def test_bedragen_met_komma_getoond_en_rondreis_verandert_niets(self) -> None:
        self.client.post(
            self.URL,
            {
                "auto_lock_after_minutes": "5",
                "max_free_amount": "1.250",
                "kassatelling_meldgrens": "12,50",
            },
        )
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(settings.max_free_amount, Decimal("1250.00"))
        self.assertEqual(settings.kassatelling_meldgrens, Decimal("12.50"))
        for _ronde in range(2):
            resp = self.client.get(self.URL)
            velden = resp.context["bedragvelden"]
            getoond = {naam: velden[naam]["waarde"] for naam in velden}
            self.assertEqual(
                getoond, {"max_free_amount": "1250,00", "kassatelling_meldgrens": "12,50"}
            )
            self.assertContains(resp, 'value="1250,00"')
            self.client.post(self.URL, {"auto_lock_after_minutes": "5", **getoond})
            opnieuw = KassaSettings.objects.get(tenant=self.tenant)
            self.assertEqual(opnieuw.max_free_amount, Decimal("1250.00"))
            self.assertEqual(opnieuw.kassatelling_meldgrens, Decimal("12.50"))

    def test_rondreis_leeg_los_bedrag_blijft_leeg(self) -> None:
        velden = self.client.get(self.URL).context["bedragvelden"]
        self.assertEqual(velden["max_free_amount"]["waarde"], "")
        self.assertEqual(velden["kassatelling_meldgrens"]["waarde"], "10,00")
        self.client.post(
            self.URL,
            {"auto_lock_after_minutes": "0", **{n: velden[n]["waarde"] for n in velden}},
        )
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertIsNone(settings.max_free_amount)
        self.assertEqual(settings.kassatelling_meldgrens, Decimal("10.00"))

    def test_onzin_geeft_fout_bij_het_veld_en_tekst_blijft_staan(self) -> None:
        self.client.post(
            self.URL,
            {
                "auto_lock_after_minutes": "0",
                "max_free_amount": "12,34,56",
                "kassatelling_meldgrens": "-1",
            },
        )
        # Niets opgeslagen, dus ook niets stil omgerekend.
        self.assertFalse(KassaSettings.objects.filter(tenant=self.tenant).exists())
        resp = self.client.get(self.URL)
        velden = resp.context["bedragvelden"]
        self.assertEqual(velden["max_free_amount"]["waarde"], "12,34,56")
        self.assertTrue(velden["max_free_amount"]["fout"])
        self.assertEqual(
            velden["kassatelling_meldgrens"], {"waarde": "-1", "fout": "Kan niet negatief zijn."}
        )
        self.assertContains(resp, 'id="max_free_amount-fout"')
        opnieuw = self.client.get(self.URL).context["bedragvelden"]
        self.assertEqual(opnieuw["max_free_amount"], {"waarde": "", "fout": ""})

    def test_nieuwe_tenant_krijgt_de_standaard_meldgrens(self) -> None:
        settings, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)

        self.assertEqual(settings.kassatelling_meldgrens, Decimal("10.00"))

    def test_max_free_amount_leeg_wist_de_instelling(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"max_free_amount": Decimal("100.00")}
        )
        self.client.post(self.URL, {"auto_lock_after_minutes": "0"})
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertIsNone(settings.max_free_amount)

    def test_uit_zetten_slaat_nul_op(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"auto_lock_after_minutes": 10}
        )
        self.client.post(self.URL, {"auto_lock_after_minutes": "0"})
        settings = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(settings.auto_lock_after_minutes, 0)
        self.assertFalse(settings.lock_after_each_sale)

    def test_cashier_geweigerd_geen_change(self) -> None:
        cashier_user = User.objects.create_user(username="cashier8a", password="pw")
        TenantStaff.objects.create(
            user=cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client.logout()
        self.client.login(username="cashier8a", password="pw")
        resp = self.client.post(
            self.URL, {"auto_lock_after_minutes": "15", "lock_after_each_sale": "on"}
        )
        self.assertIn(resp.status_code, (403, 302))
        # Geen wijziging doorgevoerd.
        self.assertFalse(
            KassaSettings.objects.filter(tenant=self.tenant, auto_lock_after_minutes=15).exists()
        )

    def test_preset_aanmaken_via_tab_met_log(self) -> None:
        resp = self.client.post(
            self.URL,
            {
                "action": "preset_create",
                "name": "Statiegeld",
                "vat_category": self.vat_laag.pk,
                "ledger_category": "8001",
                "sort_order": "1",
                "is_active": "on",
            },
        )
        self.assertEqual(resp.status_code, 302)
        preset = FreeLinePreset.objects.for_tenant(self.tenant).get()
        self.assertEqual(preset.name, "Statiegeld")
        self.assertEqual(preset.vat_category, self.vat_laag)
        self.assertEqual(preset.ledger_category, "8001")
        self.assertTrue(preset.is_active)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="free_line_preset_created"
            ).exists()
        )

    def test_preset_bewerken_via_tab(self) -> None:
        preset = FreeLinePreset.objects.create(
            tenant=self.tenant, name="Oud", vat_category=self.vat_laag, ledger_category="8001"
        )
        self.client.post(
            self.URL,
            {
                "action": "preset_update",
                "preset_id": preset.pk,
                "name": "Nieuw",
                "vat_category": self.vat_laag.pk,
                "ledger_category": "8002",
                "sort_order": "3",
                # is_active niet meegegeven (geen "on") -> wordt False
            },
        )
        preset.refresh_from_db()
        self.assertEqual(preset.name, "Nieuw")
        self.assertEqual(preset.ledger_category, "8002")
        self.assertEqual(preset.sort_order, 3)
        self.assertFalse(preset.is_active)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="free_line_preset_updated"
            ).exists()
        )

    def test_preset_verwijderen_via_tab(self) -> None:
        preset = FreeLinePreset.objects.create(
            tenant=self.tenant, name="Weg", vat_category=self.vat_laag, ledger_category="8001"
        )
        self.client.post(self.URL, {"action": "preset_delete", "preset_id": preset.pk})
        self.assertFalse(FreeLinePreset.objects.filter(pk=preset.pk).exists())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="free_line_preset_deleted"
            ).exists()
        )

    def test_context_ledger_choices_uit_productcategorieen(self) -> None:
        """De grootboek-keuzelijst komt uit de productcategorie-codes (de standaard regels)."""
        from products.models import ProductCategory

        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8001"
        )
        resp = self.client.get(self.URL)
        codes = [c["code"] for c in resp.context["ledger_choices"]]
        self.assertIn("8001", codes)

    def test_context_ledger_choices_leeg_zonder_mapping(self) -> None:
        """Geen productcategorie-codes -> lege keuzelijst (template valt terug op tekstveld)."""
        resp = self.client.get(self.URL)
        self.assertEqual(resp.context["ledger_choices"], [])

    def test_cashier_kan_preset_niet_beheren(self) -> None:
        cashier_user = User.objects.create_user(username="cashier_preset", password="pw")
        TenantStaff.objects.create(
            user=cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client.logout()
        self.client.login(username="cashier_preset", password="pw")
        resp = self.client.post(
            self.URL,
            {
                "action": "preset_create",
                "name": "X",
                "vat_category": self.vat_laag.pk,
                "ledger_category": "8001",
                "sort_order": "0",
            },
        )
        self.assertIn(resp.status_code, (403, 302))
        self.assertFalse(FreeLinePreset.objects.for_tenant(self.tenant).exists())

    def test_eigenaar_trekt_apparaat_in_unlock_faalt(self) -> None:
        device = enroll_device(self.tenant, self.user, "tok_view_revoke")
        self.assertTrue(is_trusted(self.tenant, "tok_view_revoke"))
        resp = self.client.post(self.URL, {"action": "revoke_device", "device_id": device.pk})
        self.assertEqual(resp.status_code, 302)
        device.refresh_from_db()
        self.assertIsNotNone(device.revoked_at)
        # De noodknop werkt: het apparaat is niet meer vertrouwd.
        self.assertFalse(is_trusted(self.tenant, "tok_view_revoke"))
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="kassa_device_revoked").exists()
        )

    def test_cashier_kan_apparaat_niet_intrekken(self) -> None:
        device = enroll_device(self.tenant, self.user, "tok_cashier_norevoke")
        cashier_user = User.objects.create_user(username="cashier8b", password="pw")
        TenantStaff.objects.create(
            user=cashier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client.logout()
        self.client.login(username="cashier8b", password="pw")
        resp = self.client.post(self.URL, {"action": "revoke_device", "device_id": device.pk})
        self.assertIn(resp.status_code, (403, 302))
        device.refresh_from_db()
        self.assertIsNone(device.revoked_at)


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class KassaPresetIsolationTests(TwoTenantTestCase):
    """Een tenant beheert alleen eigen presets (for_tenant-scoping)."""

    URL = "/settings/kassa/"

    def test_preset_van_andere_tenant_niet_verwijderbaar(self) -> None:
        other_preset = FreeLinePreset.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            vat_category=self.other_vat_laag,
            ledger_category="8001",
        )
        # self.client is ingelogd als eigenaar van self.tenant; de view scope't op
        # for_tenant(self.tenant), dus de vreemde preset wordt niet gevonden/verwijderd.
        self.client.post(self.URL, {"action": "preset_delete", "preset_id": other_preset.pk})
        self.assertTrue(FreeLinePreset.objects.filter(pk=other_preset.pk).exists())


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class KasladesTabTests(MadeFlowTestCase):
    """Blok Kaslades op /settings/kassa/ (PLAN_KASLADES COMMIT_3b)."""

    URL = "/settings/kassa/"

    def test_een_la_toont_de_kassalade_zonder_koppelformulier(self) -> None:
        inhoud = self.client.get(self.URL).content.decode()
        self.assertIn("Kaslades", inhoud)
        self.assertIn("Kassalade", inhoud)
        self.assertIn("Kassalade toevoegen", inhoud)
        self.assertNotIn("Welke kassalade hoort waarbij", inhoud)

    def test_la_toevoegen_koppelen_en_uitzetten(self) -> None:
        from kassa.models import KassaTrustedDevice
        from kassa.models_kaslade import Kaslade

        toestel = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="tab", label="Sunmi markt"
        )
        self.client.post(self.URL, {"action": "kaslade_nieuw", "naam": "Marktkraam"})
        markt = Kaslade.objects.get(tenant=self.tenant, naam="Marktkraam")
        self.assertTrue(ActivityLog.objects.filter(action="kaslade_toegevoegd").exists())
        inhoud = self.client.get(self.URL).content.decode()
        self.assertIn("Welke kassalade hoort waarbij", inhoud)

        self.client.post(
            self.URL, {"action": "kaslade_koppel", f"toestel_{toestel.pk}": str(markt.pk)}
        )
        toestel.refresh_from_db()
        self.assertEqual(toestel.kaslade_id, markt.pk)

        self.client.post(self.URL, {"action": "kaslade_uit", "la_id": str(markt.pk)})
        markt.refresh_from_db()
        toestel.refresh_from_db()
        self.assertFalse(markt.actief)
        self.assertIsNone(toestel.kaslade_id)

    def test_kassamedewerker_kan_niets_aan_lades_doen(self) -> None:
        from kassa.models_kaslade import Kaslade

        kassa = User.objects.create_user(username="kassa_la", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.logout()
        self.client.login(username="kassa_la", password="pw")  # noqa: S106
        self.client.post(self.URL, {"action": "kaslade_nieuw", "naam": "Stiekem"})
        self.assertFalse(Kaslade.objects.filter(naam="Stiekem").exists())
