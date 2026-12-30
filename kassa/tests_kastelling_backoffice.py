"""HTTP-tests voor de backoffice-schil van de kassatelling.

De kern van deze commit is niet dat het scherm werkt maar dat het hetzelfde
scherm is: dezelfde service, andere jas. `test_beide_schillen_leggen_dezelfde
_telling_vast` is daarvan het bewijs.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.urls import reverse

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import Kastelling
from kassa.tests_kastelling_model import maak_telling
from orders.models import Order
from payments.models import Payment


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingBackofficeTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()
        self.bo_host = "backoffice.testbakkerij.nl"
        self.url = reverse("kastelling:tellen")

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            # De kassarechten aan (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT): standaard staan ze uit.
            mag_derving=True,
            mag_kastelling=True,
            mag_dagrapport=True,
        )
        self.bo_client = Client()
        self.bo_client.login(username="kassa1", password="pw")  # noqa: S106

    def _post_data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "coupure_5000": "3",
            "coupure_2000": "2",
            "bankafdracht": "0,00",
            "reden": "Eerste telling in MadeFlow.",
            "vorige_telling_id": "",
            # Een eerste telling zet de eerste schakel: bedrag EN moment.
            "begindatum": "2026-07-01",
            "begintijd": "06:00",
            "startbedrag": "40,00",
        }
        data.update(overrides)
        return data

    def _verkoop(self, bedrag: Decimal) -> Order:
        """Een contante balie-verkoop met de bijbehorende betaling."""
        moment = datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=moment,
            completed_at=moment,
            payment_method="contant",
            total=bedrag,
        )
        Payment.objects.create(
            order=order, method="contant", status="paid", amount=bedrag, paid_at=moment
        )
        return order

    def test_scherm_toont_de_periode_en_de_vijftien_coupures(self) -> None:
        resp = self.bo_client.get(self.url, HTTP_HOST=self.bo_host)

        self.assertEqual(resp.status_code, 200)
        inhoud = resp.content.decode()
        self.assertIn("Kassatelling", inhoud)
        self.assertEqual(inhoud.count('data-centen="'), 15)

    def test_opslaan_legt_de_telling_vast_en_redirect(self) -> None:
        self._verkoop(Decimal("150.00"))

        resp = self.bo_client.post(self.url, self._post_data(), HTTP_HOST=self.bo_host)

        self.assertEqual(resp.status_code, 302)
        telling = Kastelling.objects.for_tenant(self.tenant).get()
        self.assertEqual(resp["Location"], reverse("kastelling:detail", args=[telling.pk]))
        self.assertEqual(telling.totaal_geteld, Decimal("190.00"))
        self.assertEqual(telling.systeem_kasgeld, Decimal("150.00"))
        self.assertEqual(telling.verschil, Decimal("0.00"))

    def test_bankafdracht_boven_het_totaal_geeft_een_melding_en_geen_opslag(self) -> None:
        resp = self.bo_client.post(
            self.url, self._post_data(bankafdracht="900,00"), HTTP_HOST=self.bo_host
        )

        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            "niet meer naar de bank brengen dan er geteld in de kassalade ligt",
            resp.content.decode(),
        )
        self.assertFalse(Kastelling.objects.for_tenant(self.tenant).exists())

    def test_beide_schillen_leggen_dezelfde_telling_vast(self) -> None:
        """Zelfde invoer, zelfde uitkomst: er is maar een rekenpad."""
        self._verkoop(Decimal("150.00"))
        kassa_client = Client()
        kassa_client.login(username="kassa1", password="pw")  # noqa: S106

        self.bo_client.post(self.url, self._post_data(), HTTP_HOST=self.bo_host)
        via_backoffice = Kastelling.objects.for_tenant(self.tenant).get()
        velden = [
            "totaal_geteld",
            "startbedrag",
            "bankafdracht",
            "restbedrag",
            "systeem_kasgeld",
            "verwacht_in_la",
            "verschil",
            "coupures",
        ]
        eerste = {veld: getattr(via_backoffice, veld) for veld in velden}
        via_backoffice.delete()

        kassa_client.post("/kassatelling/", self._post_data(), HTTP_HOST="kassa.testbakkerij.nl")
        via_kassa = Kastelling.objects.for_tenant(self.tenant).get()

        self.assertEqual({veld: getattr(via_kassa, veld) for veld in velden}, eerste)

    def test_gebruiker_zonder_kassarol_komt_er_niet_in(self) -> None:
        User.objects.create_user(username="klant", password="pw")  # noqa: S106
        client = Client()
        client.login(username="klant", password="pw")  # noqa: S106

        resp = client.get(self.url, HTTP_HOST=self.bo_host)

        self.assertEqual(resp.status_code, 403)

    def test_de_telling_van_een_andere_tenant_is_nooit_het_vertrekpunt(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        maak_telling(andere)

        resp = self.bo_client.get(self.url, HTTP_HOST=self.bo_host)

        self.assertIn("Nog geen eerdere telling", resp.content.decode())


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingBackofficeLijstTests(KastellingBackofficeTests):
    """De lijst en de detailweergave in de backoffice-schil."""

    def _telling(self) -> Kastelling:
        return maak_telling(self.tenant)

    def test_lijst_toont_de_telling_met_een_klikbare_rij(self) -> None:
        telling = self._telling()

        resp = self.bo_client.get(reverse("kastelling:lijst"), HTTP_HOST=self.bo_host)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            f'data-row-href="{reverse("kastelling:detail", args=[telling.pk])}"',
            resp.content.decode(),
        )

    def test_detail_toont_de_bevroren_bedragen(self) -> None:
        telling = self._telling()

        resp = self.bo_client.get(
            reverse("kastelling:detail", args=[telling.pk]), HTTP_HOST=self.bo_host
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["telling"], telling)
        self.assertEqual(len(resp.context["regels"]), 15)

    def test_detail_van_een_andere_tenant_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        vreemd = maak_telling(andere)

        resp = self.bo_client.get(
            reverse("kastelling:detail", args=[vreemd.pk]), HTTP_HOST=self.bo_host
        )

        self.assertEqual(resp.status_code, 404)

    def test_lijst_is_niet_bereikbaar_zonder_kassarol(self) -> None:
        User.objects.create_user(username="klant2", password="pw")  # noqa: S106
        client = Client()
        client.login(username="klant2", password="pw")  # noqa: S106

        resp = client.get(reverse("kastelling:lijst"), HTTP_HOST=self.bo_host)

        self.assertEqual(resp.status_code, 403)


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingBackofficePdfTests(KastellingBackofficeTests):
    def test_pdf_komt_terug_als_pdf(self) -> None:
        telling = maak_telling(self.tenant)

        resp = self.bo_client.get(
            reverse("kastelling:pdf", args=[telling.pk]), HTTP_HOST=self.bo_host
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_pdf_van_een_andere_tenant_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        vreemd = maak_telling(andere)

        resp = self.bo_client.get(
            reverse("kastelling:pdf", args=[vreemd.pk]), HTTP_HOST=self.bo_host
        )

        self.assertEqual(resp.status_code, 404)


class KastellingPerLaTests(KastellingBackofficeTests):
    """Tellen per la in de backoffice (PLAN_KASLADES COMMIT_3b)."""

    def test_een_la_geen_keuze_op_het_scherm(self) -> None:
        resp = self.bo_client.get(self.url, HTTP_HOST=self.bo_host)
        self.assertNotIn("Welke kassalade tel je?", resp.content.decode())

    def test_twee_lades_keuze_en_opslaan_op_de_gekozen_la(self) -> None:
        from kassa.models_kaslade import Kaslade, standaard_la

        standaard_la(self.tenant)
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Marktkraam")
        resp = self.bo_client.get(self.url, {"la": markt.pk}, HTTP_HOST=self.bo_host)
        inhoud = resp.content.decode()
        self.assertIn("Welke kassalade tel je?", inhoud)
        self.assertRegex(inhoud, rf'value="{markt.pk}"\s+selected')
        self.assertIn(f'<input type="hidden" name="la" value="{markt.pk}">', inhoud)

        resp = self.bo_client.post(
            self.url, self._post_data(la=str(markt.pk)), HTTP_HOST=self.bo_host
        )
        self.assertEqual(resp.status_code, 302)
        telling = Kastelling.objects.for_tenant(self.tenant).get()
        self.assertEqual(telling.kaslade_id, markt.pk)
        # De standaardla heeft nog geen telling: zijn scherm vraagt om een beginstand.
        resp = self.bo_client.get(self.url, HTTP_HOST=self.bo_host)
        self.assertIn("Nog geen eerdere telling", resp.content.decode())
