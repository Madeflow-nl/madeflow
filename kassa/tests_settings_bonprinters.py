"""Instellingen > Bonprinters: eigenaar richt printers, klantbon en la in (PLAN_BONPRINTERS C6)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import override_settings

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import (
    BonPrinter,
    KassaSettings,
    KassaTrustedDevice,
    PrintBrug,
    PrintRoute,
    ProductieSoort,
)
from kassa.services.printbrug import actieve_printbrug

URL = "/settings/bonprinters/"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class BonprintersTabTests(TwoTenantTestCase):
    def _printer(self, **extra: Any) -> dict[str, Any]:
        gegevens = {
            "action": "printer_opslaan",
            "naam": "Bar",
            "adres": "192.168.2.222",
            "poort": "9100",
            "tekens_per_regel": "48",
            "codepage": "pc858",
            "la_pin": "0",
            "heeft_kassalade": "on",
            "snijmes": "on",
            "actief": "on",
        }
        gegevens.update(extra)
        return gegevens

    def _meldingen(self, resp: Any) -> list[str]:
        return [str(m) for m in resp.context["messages"]]

    def test_tab_staat_in_de_zijbalk_en_toont_lege_stand(self) -> None:
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('href="/settings/bonprinters/"', html)
        self.assertIn("Nog geen bonprinters", html)
        self.assertIn("Klantbon printen", html)

    def test_printer_toevoegen_wijzigen_en_verwijderen(self) -> None:
        resp = self.client.post(URL, self._printer(), follow=True)
        printer = BonPrinter.objects.get(tenant=self.tenant)
        self.assertEqual(
            (printer.adres, printer.heeft_kassalade, printer.negatief),
            ("192.168.2.222", True, False),
        )
        self.assertIn('Bonprinter "Bar" opgeslagen.', self._meldingen(resp))
        self.assertIn("Status: nog niet gezien", resp.content.decode())

        self.client.post(URL, self._printer(printer_id=printer.pk, tekens_per_regel="32"))
        printer.refresh_from_db()
        self.assertEqual(printer.tekens_per_regel, 32)
        self.assertEqual(BonPrinter.objects.for_tenant(self.tenant).count(), 1)

        resp = self.client.post(
            URL, {"action": "printer_verwijderen", "printer_id": printer.pk}, follow=True
        )
        self.assertFalse(BonPrinter.objects.for_tenant(self.tenant).exists())
        self.assertIn('Bonprinter "Bar" verwijderd.', self._meldingen(resp))

    def test_dubbele_naam_en_ongeldige_invoer_geven_een_melding(self) -> None:
        self.client.post(URL, self._printer())
        resp = self.client.post(URL, self._printer(), follow=True)
        self.assertEqual(BonPrinter.objects.for_tenant(self.tenant).count(), 1)
        self.assertTrue(self._meldingen(resp))
        resp = self.client.post(URL, self._printer(naam="Keuken", poort="nul"), follow=True)
        self.assertFalse(BonPrinter.objects.for_tenant(self.tenant).filter(naam="Keuken").exists())
        self.assertTrue(self._meldingen(resp))

    def test_printer_van_andere_bakkerij_blijft_onaangeroerd(self) -> None:
        vreemd = BonPrinter.objects.create(tenant=self.other_tenant, naam="Bar", adres="10.0.0.1")
        for gegevens in (
            self._printer(printer_id=vreemd.pk, naam="Overgenomen"),
            {"action": "printer_verwijderen", "printer_id": vreemd.pk},
        ):
            resp = self.client.post(URL, gegevens, follow=True)
            self.assertIn(
                "Niet gevonden. Ververs de pagina en probeer het opnieuw.", self._meldingen(resp)
            )
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.naam, "Bar")

    def test_soorten_en_routes(self) -> None:
        self.client.post(URL, self._printer())
        printer = BonPrinter.objects.get(tenant=self.tenant)
        self.client.post(URL, {"action": "soort_opslaan", "naam": "Bar"})
        bar = ProductieSoort.objects.get(tenant=self.tenant)
        html = self.client.get(URL).content.decode()
        self.assertIn('name="route_klantbon"', html)
        self.assertIn(f'name="route_{bar.pk}"', html)
        self.assertIn("wordt niet geprint", html)

        resp = self.client.post(
            URL,
            {
                "action": "routes_opslaan",
                f"route_{bar.pk}": [printer.pk],
                "route_klantbon": [printer.pk],
            },
            follow=True,
        )
        self.assertIn("Routes opgeslagen.", self._meldingen(resp))
        self.assertEqual(PrintRoute.objects.for_tenant(self.tenant).count(), 2)
        self.assertNotIn("wordt niet geprint", resp.content.decode())

        self.client.post(
            URL, {"action": "soort_opslaan", "soort_id": bar.pk, "naam": "Bar 2", "volgorde": "3"}
        )
        bar.refresh_from_db()
        self.assertEqual((bar.naam, bar.volgorde), ("Bar 2", 3))
        self.client.post(URL, {"action": "soort_verwijderen", "soort_id": bar.pk})
        self.assertFalse(ProductieSoort.objects.for_tenant(self.tenant).exists())
        self.assertEqual(PrintRoute.objects.for_tenant(self.tenant).count(), 1)

    def test_routes_naar_vreemde_printer_worden_geweigerd(self) -> None:
        vreemd = BonPrinter.objects.create(tenant=self.other_tenant, naam="Bar")
        resp = self.client.post(
            URL, {"action": "routes_opslaan", "route_klantbon": [vreemd.pk]}, follow=True
        )
        self.assertFalse(PrintRoute.objects.exists())
        self.assertTrue(self._meldingen(resp))

    def test_scherm_alles_naar_een_printer(self) -> None:
        self.client.post(URL, self._printer())
        printer = BonPrinter.objects.get(tenant=self.tenant)
        scherm = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h1", label="Balie 1"
        )
        self.assertIn("Balie 1", self.client.get(URL).content.decode())
        self.client.post(
            URL, {"action": "scherm_printer", "apparaat_id": scherm.pk, "printer_id": printer.pk}
        )
        scherm.refresh_from_db()
        self.assertEqual(scherm.alles_naar_printer, printer)
        self.client.post(
            URL, {"action": "scherm_printer", "apparaat_id": scherm.pk, "printer_id": ""}
        )
        scherm.refresh_from_db()
        self.assertIsNone(scherm.alles_naar_printer)

    def test_scherm_categorieen_vooraan(self) -> None:
        """Per scherm de categorieën vooraan kiezen (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""
        from products.models import ProductCategory

        for naam in ("Koffie", "Dranken"):
            ProductCategory.objects.create(tenant=self.tenant, name=naam, slug=naam.lower())
        scherm = KassaTrustedDevice.objects.create(
            tenant=self.tenant, user=self.user, device_token_hash="h2", label="Bar"
        )
        self.assertIn("Categorieën vooraan", self.client.get(URL).content.decode())
        self.client.post(
            URL,
            {
                "action": "scherm_printer",
                "apparaat_id": scherm.pk,
                "printer_id": "",
                "snelle_categorieen": "dranken,koffie,bestaat-niet",
            },
        )
        scherm.refresh_from_db()
        self.assertEqual(scherm.snelle_categorieen, ["dranken", "koffie"])

    def test_printbrug_sleutel_een_keer_en_intrekken(self) -> None:
        resp = self.client.post(URL, {"action": "brug_maken", "naam": "Balie-tablet"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-store", resp["Cache-Control"])
        brug = PrintBrug.objects.get(tenant=self.tenant)
        sleutel = resp.context["nieuwe_brug"]["sleutel"]
        self.assertIn(sleutel, resp.content.decode())
        self.assertEqual(actieve_printbrug(tenant=self.tenant, raw_secret=sleutel), brug)
        self.assertNotIn(sleutel, self.client.get(URL).content.decode())

        resp = self.client.post(URL, {"action": "brug_maken", "naam": "Balie-tablet"}, follow=True)
        self.assertIn("Er is al een printbrug met deze naam.", self._meldingen(resp))

        vreemd = PrintBrug.objects.create(tenant=self.other_tenant, naam="X", token_hash="x" * 64)
        resp = self.client.post(
            URL, {"action": "brug_intrekken", "brug_id": vreemd.pk}, follow=True
        )
        self.assertIn(
            "Niet gevonden. Ververs de pagina en probeer het opnieuw.", self._meldingen(resp)
        )
        resp = self.client.post(URL, {"action": "brug_intrekken", "brug_id": brug.pk}, follow=True)
        self.assertIn('Printbrug "Balie-tablet" ingetrokken.', self._meldingen(resp))
        self.assertIsNone(actieve_printbrug(tenant=self.tenant, raw_secret=sleutel))

    def test_klantbon_en_la(self) -> None:
        self.client.post(URL, {"action": "printinstellingen", "klantbon_printen": "altijd"})
        instellingen = KassaSettings.objects.get(tenant=self.tenant)
        self.assertEqual(
            (instellingen.klantbon_printen, instellingen.la_bij_contant), ("altijd", False)
        )
        self.client.post(URL, {"action": "printinstellingen", "klantbon_printen": "soms"})
        instellingen.refresh_from_db()
        self.assertEqual(instellingen.klantbon_printen, "altijd")

    def test_kassamedewerker_mag_niet(self) -> None:
        kassa = User.objects.create_user(username="kassa_c6", password="pw")
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.client.logout()
        self.client.login(username="kassa_c6", password="pw")
        resp = self.client.post(URL, self._printer())
        self.assertIn(resp.status_code, (403, 302))
        self.assertFalse(BonPrinter.objects.for_tenant(self.tenant).exists())
