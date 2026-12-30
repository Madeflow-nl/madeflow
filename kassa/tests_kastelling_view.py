"""HTTP-tests voor het telscherm op de kassa-host: rolgating, opslaan, fail-closed.

Cashier-gated en tenant-gescoopt via host-routing, zoals de andere kassa-pagina's.
De rekenregels zelf staan getest in `kassa/tests_services_kastelling_opslag.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings, Kastelling
from kassa.tests_kastelling_model import maak_telling
from orders.models import Order
from payments.models import Payment

URL = "/kassatelling/"


def _pdf_tekst(pdf_bytes: bytes) -> str:
    """De tekst uit een gegenereerde PDF, zoals de andere PDF-tests dat doen."""
    from io import BytesIO

    from pypdf import PdfReader

    reader = PdfReader(BytesIO(pdf_bytes))
    return "\n".join((pagina.extract_text() or "") for pagina in reader.pages)


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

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
        self.kassa_client = Client()
        self.kassa_client.login(username="kassa1", password="pw")  # noqa: S106

    def _get(self) -> Any:
        return self.kassa_client.get(URL, HTTP_HOST=self.kassa_host)

    def _post(self, **overrides: Any) -> Any:
        data: dict[str, Any] = {
            "coupure_5000": "3",
            "coupure_2000": "2",
            "bankafdracht": "0,00",
            "reden": "",
            "vorige_telling_id": "",
            # Een eerste telling zet de eerste schakel: bedrag EN moment.
            "begindatum": "2026-07-01",
            "begintijd": "06:00",
        }
        data.update(overrides)
        return self.kassa_client.post(URL, data, HTTP_HOST=self.kassa_host)

    def _verkoop(self, bedrag: Decimal, op: datetime | None = None) -> Order:
        """Een contante balie-verkoop met de bijbehorende betaling."""
        moment = op or datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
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

    def test_eerste_telling_toont_een_invulbaar_startbedrag(self) -> None:
        resp = self._get()

        self.assertEqual(resp.status_code, 200)
        inhoud = resp.content.decode()
        self.assertIn("Nog geen eerdere telling", inhoud)
        self.assertIn('name="startbedrag"', inhoud)

    def test_vervolgtelling_toont_het_startbedrag_uit_de_ketting(self) -> None:
        vorige = maak_telling(self.tenant)

        resp = self._get()

        inhoud = resp.content.decode()
        self.assertNotIn('name="startbedrag"', inhoud)
        self.assertIn("190,83", inhoud.replace("190.83", "190,83"))
        self.assertIn(f'value="{vorige.pk}"', inhoud)

    def test_eerste_telling_zonder_verkopen_noemt_het_moment_waarvandaan_geteld_is(self) -> None:
        """Geen blinde bewering: de melding zegt vanaf welk moment hij geldt."""
        resp = self._get()

        inhoud = resp.content.decode()
        self.assertIn("nog geen contante verkopen", inhoud)
        self.assertIn("Zet je het beginmoment eerder", inhoud)

    def test_vervolgtelling_zonder_verkopen_meldt_een_leeg_tijdvak(self) -> None:
        maak_telling(self.tenant)

        resp = self._get()

        self.assertIn("geen contante verkopen geregistreerd", resp.content.decode())

    def test_opslaan_legt_de_telling_vast_en_redirect(self) -> None:
        self._verkoop(Decimal("150.00"))

        resp = self._post(startbedrag="40,00", reden="Eerste telling in MadeFlow.")

        self.assertEqual(resp.status_code, 302)
        telling = Kastelling.objects.for_tenant(self.tenant).get()
        self.assertEqual(resp["Location"], f"/kassatelling/{telling.pk}/")
        self.assertEqual(telling.totaal_geteld, Decimal("190.00"))
        self.assertEqual(telling.systeem_kasgeld, Decimal("150.00"))
        self.assertEqual(telling.verwacht_in_la, Decimal("190.00"))
        self.assertEqual(telling.verschil, Decimal("0.00"))
        self.assertEqual(telling.aangemaakt_door, self.cashier)

    def test_na_opslaan_de_telling_met_bevestiging_en_geen_lege_periode_melding(self) -> None:
        # Terug naar het telscherm opende meteen een lege periode vanaf het
        # telmoment, met "geen contante verkopen" net nadat de la geteld was.
        self._verkoop(Decimal("150.00"))
        resp = self._post(startbedrag="40,00", reden="Eerste telling in MadeFlow.")

        inhoud = self.kassa_client.get(resp["Location"], HTTP_HOST=self.kassa_host).content.decode()

        self.assertIn("Telling vastgelegd.", inhoud)
        self.assertIn("Deze cijfers staan vast.", inhoud)
        self.assertNotIn("geen contante verkopen", inhoud)

    def test_bankafdracht_boven_het_totaal_geeft_een_formulierfout_en_geen_opslag(self) -> None:
        resp = self._post(startbedrag="0,00", bankafdracht="900,00")

        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            "niet meer naar de bank brengen dan er geteld in de kassalade ligt",
            resp.content.decode(),
        )
        self.assertFalse(Kastelling.objects.for_tenant(self.tenant).exists())

    def test_verschil_boven_de_meldgrens_zonder_reden_wordt_geweigerd(self) -> None:
        resp = self._post(startbedrag="0,00", reden="")

        self.assertEqual(resp.status_code, 200)
        self.assertIn("reden", resp.content.decode())
        self.assertFalse(Kastelling.objects.for_tenant(self.tenant).exists())

    def test_verschoven_ketting_wordt_geweigerd(self) -> None:
        """Iemand anders sloeg op terwijl dit scherm openstond."""
        maak_telling(self.tenant)

        resp = self._post(vorige_telling_id="", reden="Toch nog geteld.")

        self.assertEqual(resp.status_code, 200)
        self.assertIn("Ververs het scherm", resp.content.decode())
        self.assertEqual(Kastelling.objects.for_tenant(self.tenant).count(), 1)

    def test_de_ruimere_meldgrens_van_de_tenant_telt(self) -> None:
        instellingen, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.kassatelling_meldgrens = Decimal("200.00")
        instellingen.save(update_fields=["kassatelling_meldgrens"])

        resp = self._post(startbedrag="0,00", reden="")

        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Kastelling.objects.for_tenant(self.tenant).exists())

    def test_gebruiker_zonder_kassarol_komt_er_niet_in(self) -> None:
        User.objects.create_user(username="klant", password="pw")  # noqa: S106
        client = Client()
        client.login(username="klant", password="pw")  # noqa: S106

        resp = client.get(URL, HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 403)

    def test_niet_ingelogd_gaat_naar_de_kassa_login(self) -> None:
        resp = Client().get(URL, HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def _verkopen(self, aantal: int) -> None:
        for n in range(aantal):
            self._verkoop(
                Decimal("10.00"), op=datetime(2026, 7, 1, 8, 0, tzinfo=UTC) + timedelta(hours=n)
            )

    def test_meer_verkopen_kosten_geen_extra_queries(self) -> None:
        """Het systeembedrag is een aggregatie, geen loop per dag of per order.

        Het absolute aantal queries wordt bewust niet vastgelegd: daar zitten de
        middleware en de context-processors van elke kassa-pagina in, en die zouden
        deze test laten breken op wijzigingen die niets met dit scherm te maken
        hebben. Wat telt is dat het aantal niet meegroeit met de omzet.
        """
        self._verkopen(2)
        self._get()  # sessie- en tenant-cache warm
        with CaptureQueriesContext(connection) as weinig:
            self._get()

        self._verkopen(40)
        with CaptureQueriesContext(connection) as veel:
            self._get()

        self.assertEqual(len(veel.captured_queries), len(weinig.captured_queries))

    def test_de_telling_van_een_andere_tenant_is_nooit_het_vertrekpunt(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        maak_telling(andere)

        resp = self._get()

        self.assertIn("Nog geen eerdere telling", resp.content.decode())


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingLijstEnDetailTests(KastellingViewTests):
    """De lijst en de detailweergave op de kassa-host."""

    def _telling(self, dagen_terug: int) -> Kastelling:
        moment = datetime(2026, 7, 7, 18, 0, tzinfo=UTC) - timedelta(days=dagen_terug)
        return Kastelling.objects.create(
            tenant=self.tenant,
            geteld_op=moment,
            periode_start=moment.date() - timedelta(days=7),
            periode_eind=moment.date(),
            coupures={"5000": 2, "200": 3},
            totaal_geteld=Decimal("106.00"),
            startbedrag=Decimal("100.00"),
            bankafdracht=Decimal("50.00"),
            restbedrag=Decimal("56.00"),
            systeem_kasgeld=Decimal("6.00"),
            verwacht_in_la=Decimal("106.00"),
            verschil=Decimal("0.00"),
        )

    def test_lijst_toont_de_tellingen_nieuwste_eerst(self) -> None:
        oud = self._telling(30)
        nieuw = self._telling(1)

        resp = self.kassa_client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(list(resp.context["tellingen"]), [nieuw, oud])

    def test_lijst_pagineert_op_vijfentwintig(self) -> None:
        for n in range(26):
            self._telling(n)

        eerste = self.kassa_client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)
        tweede = self.kassa_client.get("/kassatelling/eerdere/?page=2", HTTP_HOST=self.kassa_host)

        self.assertEqual(len(eerste.context["tellingen"]), 25)
        self.assertEqual(len(tweede.context["tellingen"]), 1)

    def test_detail_toont_de_coupures_met_hun_regelbedrag(self) -> None:
        telling = self._telling(1)

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        regels = {r["label"]: r for r in resp.context["regels"]}
        self.assertEqual(len(regels), 15)
        self.assertEqual(regels["Aantal briefjes van 50 euro"]["bedrag"], Decimal("100.00"))
        self.assertEqual(regels["Aantal munten van 2 euro"]["bedrag"], Decimal("6.00"))

    def test_detail_blijft_de_bevroren_cijfers_tonen_na_een_gewijzigde_order(self) -> None:
        """Bevroren is bevroren: de detailweergave kijkt nooit naar orders."""
        telling = self._telling(1)
        order = self._verkoop(Decimal("999.00"))
        order.total = Decimal("1.00")
        order.save(update_fields=["total"])

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.context["telling"].systeem_kasgeld, Decimal("6.00"))
        self.assertEqual(resp.context["telling"].verschil, Decimal("0.00"))

    def test_detail_van_een_andere_tenant_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        vreemd = maak_telling(andere)

        resp = self.kassa_client.get(f"/kassatelling/{vreemd.pk}/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 404)

    def test_lijst_is_niet_bereikbaar_zonder_kassarol(self) -> None:
        User.objects.create_user(username="klant", password="pw")  # noqa: S106
        client = Client()
        client.login(username="klant", password="pw")  # noqa: S106

        resp = client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 403)

    def test_de_gebruikerskolom_kost_geen_query_per_rij(self) -> None:
        for n in range(6):
            gebruiker = User.objects.create_user(username=f"teller{n}", password="pw")  # noqa: S106
            telling = self._telling(n)
            telling.aangemaakt_door = gebruiker
            telling.save(update_fields=["aangemaakt_door"])
        self.kassa_client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)

        with CaptureQueriesContext(connection) as weinig:
            self.kassa_client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)
        for n in range(6, 18):
            gebruiker = User.objects.create_user(username=f"teller{n}", password="pw")  # noqa: S106
            telling = self._telling(n)
            telling.aangemaakt_door = gebruiker
            telling.save(update_fields=["aangemaakt_door"])
        with CaptureQueriesContext(connection) as veel:
            self.kassa_client.get("/kassatelling/eerdere/", HTTP_HOST=self.kassa_host)

        self.assertEqual(len(veel.captured_queries), len(weinig.captured_queries))


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingPdfTests(KastellingLijstEnDetailTests):
    """De PDF: bytes, de bevroren bedragen erin, en dezelfde poortwachters."""

    def test_pdf_komt_terug_als_pdf(self) -> None:
        telling = self._telling(1)

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/pdf/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("inline", resp["Content-Disposition"])
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_pdf_bevat_de_bevroren_bedragen_en_de_coupures(self) -> None:
        telling = self._telling(1)

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/pdf/", HTTP_HOST=self.kassa_host)
        tekst = _pdf_tekst(resp.content)

        self.assertIn("Aantal briefjes van 50 euro", tekst)
        self.assertIn("Aantal munten van 1 cent", tekst)
        self.assertIn("106,00", tekst)  # totaal geteld
        self.assertIn("100,00", tekst)  # 2 briefjes van 50
        self.assertIn("56,00", tekst)  # restbedrag

    def test_pdf_van_een_andere_tenant_geeft_404(self) -> None:
        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        vreemd = maak_telling(andere)

        resp = self.kassa_client.get(f"/kassatelling/{vreemd.pk}/pdf/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 404)

    def test_pdf_is_niet_bereikbaar_zonder_kassarol(self) -> None:
        telling = self._telling(1)
        User.objects.create_user(username="klant3", password="pw")  # noqa: S106
        client = Client()
        client.login(username="klant3", password="pw")  # noqa: S106

        resp = client.get(f"/kassatelling/{telling.pk}/pdf/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 403)

    def test_pdf_overleeft_een_reden_met_een_open_markup_tag(self) -> None:
        """Paragraph leest een mini-XML-dialect: `<b>` zonder sluittag laat hem crashen."""
        telling = self._telling(1)
        telling.reden = "afgerekend door <b>Jan zonder bon"
        telling.save(update_fields=["reden"])

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/pdf/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("afgerekend door <b>Jan zonder bon", _pdf_tekst(resp.content))

    def test_pdf_leest_geen_bestand_uit_een_img_tag_in_de_reden(self) -> None:
        """ReportLab vertrouwt file:// in <img>; ongeescaped is dat een leespad."""
        telling = self._telling(1)
        telling.reden = '<img src="file:///etc/passwd"/>'
        telling.save(update_fields=["reden"])

        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/pdf/", HTTP_HOST=self.kassa_host)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("/etc/passwd", _pdf_tekst(resp.content))


@override_settings(ALLOWED_HOSTS=["*"])
class KastellingDetailOordeelTests(KastellingLijstEnDetailTests):
    """Rood of groen bij het terugkijken hangt aan de bevroren meldgrens.

    Niet aan "is er een reden ingevuld": een reden mag ook onder de grens, en dan
    zou een kloppende telling bij het terugkijken alsnog rood staan.
    """

    def _telling_met(self, verschil: Decimal, meldgrens: Decimal, reden: str) -> Kastelling:
        telling = self._telling(1)
        telling.verschil = verschil
        telling.meldgrens = meldgrens
        telling.reden = reden
        telling.save(update_fields=["verschil", "meldgrens", "reden"])
        return telling

    def _oordeel(self, telling: Kastelling) -> bool:
        resp = self.kassa_client.get(f"/kassatelling/{telling.pk}/", HTTP_HOST=self.kassa_host)
        return bool(resp.context["boven_grens"])

    def test_vrijwillige_reden_onder_de_grens_blijft_groen(self) -> None:
        telling = self._telling_met(
            Decimal("-4.50"), Decimal("10.00"), "5 euro aan de bezorger meegegeven."
        )

        self.assertFalse(self._oordeel(telling))

    def test_verschil_boven_de_grens_is_rood(self) -> None:
        telling = self._telling_met(Decimal("-45.00"), Decimal("10.00"), "Onderzocht.")

        self.assertTrue(self._oordeel(telling))

    def test_een_ruimere_grens_bij_het_vastleggen_telt_ook_bij_het_terugkijken(self) -> None:
        """De bevroren grens beslist, niet de grens die de tenant nu heeft staan."""
        telling = self._telling_met(Decimal("-45.00"), Decimal("50.00"), "")
        instellingen, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.kassatelling_meldgrens = Decimal("10.00")
        instellingen.save(update_fields=["kassatelling_meldgrens"])

        self.assertFalse(self._oordeel(telling))

    def test_de_meldgrens_wordt_bevroren_bij_het_opslaan(self) -> None:
        instellingen, _ = KassaSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.kassatelling_meldgrens = Decimal("25.00")
        instellingen.save(update_fields=["kassatelling_meldgrens"])
        self._verkoop(Decimal("150.00"))

        self._post(startbedrag="40,00", reden="Eerste telling in MadeFlow.")

        telling = Kastelling.objects.for_tenant(self.tenant).get()
        self.assertEqual(telling.meldgrens, Decimal("25.00"))


@override_settings(ALLOWED_HOSTS=["*"])
class EersteTellingSchermTests(KastellingViewTests):
    """Het scherm mag niets beweren dat de service bij het opslaan tegenspreekt."""

    def test_het_scherm_rekent_met_het_gekozen_beginmoment(self) -> None:
        """Niet blind vanaf nu: dat venster is leeg en toont altijd 0,00."""
        self._verkoop(Decimal("320.00"), op=timezone.now() - timedelta(hours=6))

        resp = self._post(
            begindatum=(timezone.localdate() - timedelta(days=2)).isoformat(),
            begintijd="18:28",
            startbedrag="155,70",
            bankafdracht="900,00",  # forceert een her-render met dezelfde invoer
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["systeem_kasgeld"], Decimal("320.00"))

    def test_de_ingevulde_begindatum_overleeft_een_fout(self) -> None:
        """Corpus: een error-response behoudt de ingevulde formulierdata."""
        datum = (timezone.localdate() - timedelta(days=2)).isoformat()

        resp = self._post(
            begindatum=datum, begintijd="18:28", startbedrag="155,70", bankafdracht="900,00"
        )

        inhoud = resp.content.decode()
        self.assertIn(f'value="{datum}"', inhoud)
        self.assertIn('value="18:28"', inhoud)
