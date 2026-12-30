"""Label aanvragen, taken en printbatch (COMMIT_18b). Taken draaien synchroon via een patch op delay."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pypdf import PdfReader

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from core.test_utils import TempMediaMixin
from integrations.models import LabelHuisstijl, VervoerderKoppeling, Zending
from integrations.services.verzendstap import verzendstap
from integrations.services.zending_label import (
    LabelGeweigerd,
    label_ontbreekt,
    printbatch_pdf,
    vraag_label_aan,
    vraag_labels_aan,
    weigerreden,
    zending_aanvraag,
    zending_blok,
    zending_colli,
    zending_hangt,
)
from integrations.tasks import haal_label_taak, maak_zending_taak
from integrations.tests.test_services_label_huisstijlvel import gouden_png
from integrations.tests.test_services_label_opmaak import myparcel_achtig_label
from integrations.vervoerders.base import VervoerderFout, VervoerderTijdelijkeFout
from orders.models import Order, OrderLine
from products.models import Product


def _synchroon() -> Any:
    """Laat .delay direct draaien (zoals Celery eager)."""
    return [
        patch.object(maak_zending_taak, "delay", side_effect=lambda t, z: maak_zending_taak(t, z)),
        patch.object(haal_label_taak, "delay", side_effect=lambda t, z: haal_label_taak(t, z)),
    ]


class _LabelBasis(TempMediaMixin, TwoTenantTestCase):
    """Elke klas een eigen mediamap: parallelle klassen gooiden elkaars labels weg (3 dec 2026)."""

    def setUp(self) -> None:
        super().setUp()
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.order = self._order(self.tenant, self.customer)
        self.patches = _synchroon()
        for p in self.patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def _order(self, tenant: Any, customer: Any, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "production_date": timezone.localdate(),
            "total": Decimal("10.00"),
            "order_number": f"T-{Order.objects.count() + 1}",
            "shipping_name": "Anne",
            "shipping_street": "Dorpsstraat",
            "shipping_house_number": "12",
            "shipping_postcode": "1234AB",
            "shipping_city": "Ergens",
        }
        data.update(velden)
        order = Order.objects.create(**data)
        product = Product.objects.create(tenant=tenant, name="Koffie", vat_category=None)
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("10"),
            total_price=Decimal("10"),
        )
        return order

    def _aanvragen(self, order: Order | None = None) -> Zending:
        with self.captureOnCommitCallbacks(execute=True):
            return vraag_label_aan(tenant=self.tenant, order=order or self.order, actor=self.user)


class ZendingLabelTests(_LabelBasis):
    def test_aanvragen_maakt_zending_en_label(self) -> None:
        zending = self._aanvragen()
        zending.refresh_from_db()
        self.assertEqual(zending.status, "label_gemaakt")
        self.assertEqual(zending.extern_id, f"NEP-{self.order.order_number}-heen")
        self.assertTrue(zending.barcode.startswith("3SNEP"))
        self.assertRegex(zending.label_pdf.name, r"label-T-\d+-[0-9a-f]{32}\.pdf$")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        self.assertTrue(ActivityLog.objects.filter(action="label_aangevraagd").exists())

    def test_twee_keer_aanvragen_een_zending(self) -> None:
        self._aanvragen()
        self._aanvragen()
        self.assertEqual(Zending.objects.filter(order=self.order).count(), 1)

    def test_hangende_aanvraag_mag_opnieuw_en_start_de_taak(self) -> None:
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie=f"{self.order.order_number}-heen",
            status="aangevraagd",
        )
        stap = verzendstap(self.order, zending)
        assert stap is not None
        self.assertEqual(stap.acties, ())  # net aangevraagd: geduld
        Zending.objects.filter(pk=zending.pk).update(
            updated_at=timezone.now() - timedelta(minutes=11)
        )
        zending.refresh_from_db()
        stap = verzendstap(self.order, zending)
        assert stap is not None
        self.assertEqual(stap.acties, ("label_maken",))
        self._aanvragen()
        zending.refresh_from_db()
        self.assertEqual(zending.status, "label_gemaakt")
        self.assertEqual(Zending.objects.filter(order=self.order).count(), 1)

    def test_zending_hangt_en_label_ontbreekt(self) -> None:
        nu = timezone.now()
        bezig = Zending(status="aangevraagd", updated_at=nu - timedelta(minutes=9))
        self.assertFalse(zending_hangt(bezig, nu))
        bezig.updated_at = nu - timedelta(minutes=11)
        self.assertTrue(zending_hangt(bezig, nu))
        self.assertFalse(zending_hangt(Zending(status="fout", updated_at=bezig.updated_at), nu))
        self.assertFalse(zending_hangt(None, nu))
        self.assertTrue(label_ontbreekt(Zending(status="label_gemaakt")))
        self.assertFalse(label_ontbreekt(Zending(status="label_gemaakt", label_pdf="l.pdf")))
        self.assertFalse(label_ontbreekt(Zending(status="onderweg")))

    def test_label_zonder_pdf_kan_opnieuw_opgehaald_worden(self) -> None:
        zending = self._aanvragen()
        zending.refresh_from_db()
        Zending.objects.filter(pk=zending.pk).update(label_pdf="")
        zending.refresh_from_db()
        stap = verzendstap(self.order, zending)
        assert stap is not None
        self.assertIn("label_maken", stap.acties)
        self.assertNotIn("printen", stap.acties)
        self._aanvragen()
        zending.refresh_from_db()
        self.assertTrue(zending.label_pdf)

    def test_fout_mag_opnieuw(self) -> None:
        with patch(
            "integrations.vervoerders.nep.NepAdapter.maak_zending",
            side_effect=VervoerderFout("Adres onbekend."),
        ):
            zending = self._aanvragen()
        zending.refresh_from_db()
        self.assertEqual((zending.status, zending.fout_melding), ("fout", "Adres onbekend."))
        zending = self._aanvragen()
        zending.refresh_from_db()
        self.assertEqual(zending.status, "label_gemaakt")
        self.assertEqual(Zending.objects.filter(order=self.order).count(), 1)

    def test_herroeping_tussen_aanvragen_en_aanmelden_meldt_niet_aan(self) -> None:
        from orders.models import Herroeping

        zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="R-herroep",
        )
        Herroeping.objects.create(
            tenant=self.tenant, order=self.order, naam="K", email="k@k.nl", voor_verzending=True
        )
        nep = MagicMock()
        with patch("integrations.tasks.adapter_voor", return_value=nep):
            maak_zending_taak.apply(args=(self.tenant.pk, zending.pk))
        nep.maak_zending.assert_not_called()
        zending.refresh_from_db()
        self.assertEqual(zending.status, "fout")
        self.assertIn("herroeping binnengekomen", zending.fout_melding)

    def test_tijdelijke_fout_wordt_opnieuw_geprobeerd(self) -> None:
        self.assertIn(VervoerderTijdelijkeFout, maak_zending_taak.autoretry_for)
        self.assertIn(VervoerderTijdelijkeFout, haal_label_taak.autoretry_for)

    def test_na_de_laatste_poging_mislukt_het_label_zodat_opnieuw_kan(self) -> None:
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="R-hang",
        )
        nep = MagicMock()
        nep.maak_zending.side_effect = VervoerderTijdelijkeFout("time-out")
        with patch("integrations.tasks.adapter_voor", return_value=nep):
            maak_zending_taak.apply(args=(self.tenant.pk, zending.pk), retries=3)
        zending.refresh_from_db()
        self.assertEqual(zending.status, "fout")
        self.assertIn("reageerde niet", zending.fout_melding)
        self.assertIsNone(weigerreden(self.tenant, self.order))  # opnieuw aanvragen mag

    def test_weigeringen(self) -> None:
        gevallen = [
            self._order(self.tenant, self.customer, fulfilment_type="pickup", shipping_method=""),
            self._order(self.tenant, self.customer, shipping_method=""),
            self._order(self.tenant, self.customer, status="pending"),
            self._order(self.tenant, self.customer, shipping_house_number=None),
            self._order(self.other_tenant, self.other_customer),
        ]
        for order in gevallen:
            with self.subTest(order=order.order_number), self.assertRaises(LabelGeweigerd):
                self._aanvragen(order)
        self.assertFalse(Zending.objects.exclude(order=self.order).exists())

    def test_geen_koppeling_geweigerd(self) -> None:
        VervoerderKoppeling.objects.filter(pk=self.koppeling.pk).update(is_active=False)
        with self.assertRaisesMessage(LabelGeweigerd, "Er is geen vervoerder gekoppeld."):
            self._aanvragen()

    def test_taak_verkeerde_tenant_doet_niets(self) -> None:
        zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="R",
        )
        maak_zending_taak(self.other_tenant.pk, zending.pk)
        zending.refresh_from_db()
        self.assertEqual(zending.extern_id, "")

    def test_meerdere_en_printbatch(self) -> None:
        tweede = self._order(self.tenant, self.customer)
        afhaal = self._order(
            self.tenant, self.customer, fulfilment_type="pickup", shipping_method=""
        )
        with self.captureOnCommitCallbacks(execute=True):
            gelukt, overgeslagen = vraag_labels_aan(
                tenant=self.tenant, orders=[self.order, tweede, afhaal], actor=self.user
            )
        self.assertEqual((len(gelukt), len(overgeslagen)), (2, 1))
        orders = list(
            Order.objects.filter(pk__in=[self.order.pk, tweede.pk]).prefetch_related(
                "lines__product"
            )
        )
        pdf = printbatch_pdf(tenant=self.tenant, orders=orders)
        pagina_s = PdfReader(BytesIO(pdf)).pages
        self.assertEqual(round(float(pagina_s[0].mediabox.width)), 595)  # labelvel A4
        self.assertEqual(len(pagina_s), 1 + 2)  # een labelvel + twee pakbonnen
        self.assertEqual(pagina_s[0].extract_text().count("NEPLABEL"), 2)

    def test_zending_blok(self) -> None:
        blok = zending_blok(self.tenant, self.order)
        assert blok is not None
        self.assertEqual(blok["stap"].stap, "betaald")
        self.assertIn("label_maken", blok["stap"].acties)
        self.assertEqual(
            [r["naam"] for r in blok["regels"]],
            ["Betaald", "Ingepakt", "Label", "Onderweg", "Bezorgd"],
        )
        self._aanvragen()
        blok = zending_blok(self.tenant, self.order)
        assert blok is not None
        self.assertEqual(
            (blok["stap"].stap, blok["stap"].acties), ("label_klaar", ("printen", "ingepakt"))
        )
        horeca = self._order(self.tenant, self.customer, shipping_method="")
        self.assertIsNone(zending_blok(self.tenant, horeca))

    def test_aanvraag_en_weigerreden(self) -> None:
        self.assertIsNone(weigerreden(self.tenant, self.order))
        zending = Zending(order=self.order, referentie="R", soort="pakket")
        aanvraag = zending_aanvraag(zending)
        self.assertEqual(
            (aanvraag.straat, aanvraag.huisnummer, aanvraag.plaats), ("Dorpsstraat", "12", "Ergens")
        )


class MultiColloLabelTests(_LabelBasis):
    """Order van 50 kg bij max 20 kg: één zending met drie labels (multi collo)."""

    def setUp(self) -> None:
        super().setUp()
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(pakket_max_gram=20000)
        self.tenant.refresh_from_db()
        self.order.lines.all().delete()
        meel = Product.objects.create(tenant=self.tenant, name="Meel 25 kg", weight_grams=25000)
        OrderLine.objects.create(
            order=self.order,
            product=meel,
            quantity=2,
            unit_price=Decimal("30"),
            total_price=Decimal("60"),
        )
        self.order = Order.objects.select_related("tenant").get(pk=self.order.pk)

    def test_aanvraag_heeft_drie_colli(self) -> None:
        zending = Zending(tenant=self.tenant, order=self.order, soort="pakket", referentie="x")
        self.assertEqual(zending_aanvraag(zending).colli, 3)
        zending.soort = "brievenbuspakje"
        self.assertEqual(zending_aanvraag(zending).colli, 1)

    def test_zending_colli_volgt_soort_en_gewicht(self) -> None:
        zending = Zending(tenant=self.tenant, order=self.order, soort="pakket", referentie="x")
        self.assertEqual(zending_colli(zending), 3)
        zending.soort = "brievenbuspakje"
        self.assertEqual(zending_colli(zending), 1)

    def test_zonder_maximum_een_label(self) -> None:
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(pakket_max_gram=None)
        order = Order.objects.select_related("tenant").get(pk=self.order.pk)
        zending = Zending(tenant=self.tenant, order=order, soort="pakket", referentie="x")
        self.assertEqual(zending_aanvraag(zending).colli, 1)

    def test_label_pdf_bevat_alle_pakketten_en_printbatch_ook(self) -> None:
        zending = self._aanvragen()
        zending.refresh_from_db()
        with zending.label_pdf.open("rb") as bestand:
            label = bestand.read()
        paginas = PdfReader(BytesIO(label)).pages
        self.assertEqual(len(paginas), 3)
        self.assertIn("pakket 3 van 3", paginas[2].extract_text())
        orders = list(Order.objects.filter(pk=self.order.pk).prefetch_related("lines__product"))
        vel = PdfReader(BytesIO(printbatch_pdf(tenant=self.tenant, orders=orders))).pages[0]
        self.assertEqual(vel.extract_text().count("NEPLABEL"), 3)

    def test_colli_vastgelegd_label_volgt_de_zending_niet_de_order(self) -> None:
        zending = self._aanvragen()
        zending.refresh_from_db()
        self.assertEqual(zending.colli, 3)
        # Order daarna lichter (bijvoorbeeld betaald en door de bakker gewijzigd): het
        # label vraagt nog steeds de drie pakketten die bij de vervoerder bestaan.
        self.order.lines.update(quantity=1)
        zending.label_pdf = None
        zending.save(update_fields=["label_pdf"])
        haal_label_taak(self.tenant.pk, zending.pk)
        zending.refresh_from_db()
        with zending.label_pdf.open("rb") as bestand:
            self.assertEqual(len(PdfReader(BytesIO(bestand.read())).pages), 3)


class PrintbatchHuisstijlTests(_LabelBasis):
    """Standaard het gewone label 4 per A4; met het huisstijllabel aan een A5-vel per label."""

    def setUp(self) -> None:
        super().setUp()
        nep = patch(
            "integrations.vervoerders.nep.NepAdapter.haal_label",
            return_value=myparcel_achtig_label(),
        )
        nep.start()
        self.addCleanup(nep.stop)

    def _batch(self, *orders: Order) -> list[Any]:
        for order in orders:
            self._aanvragen(order)
        lijst = list(
            Order.objects.filter(pk__in=[o.pk for o in orders]).prefetch_related("lines__product")
        )
        return list(PdfReader(BytesIO(printbatch_pdf(tenant=self.tenant, orders=lijst))).pages)

    def _huisstijl(self, tenant: Any = None, *, aan: bool = True) -> LabelHuisstijl:
        huisstijl = LabelHuisstijl(tenant=tenant or self.tenant, aan=aan)
        huisstijl.versiering.save("v.png", ContentFile(gouden_png()), save=False)
        huisstijl.save()
        return huisstijl

    def test_standaard_het_gewone_label_op_a4(self) -> None:
        paginas = self._batch(self.order)
        self.assertEqual(round(float(paginas[0].mediabox.width)), 595)
        self.assertNotIn("VOOR", paginas[0].extract_text())

    def test_uitgezet_blijft_a4(self) -> None:
        self._huisstijl(aan=False)
        self.assertEqual(round(float(self._batch(self.order)[0].mediabox.width)), 595)

    def test_aan_een_a5_vel_per_label_en_dan_de_pakbonnen(self) -> None:
        self._huisstijl()
        tweede = self._order(self.tenant, self.customer)
        paginas = self._batch(self.order, tweede)
        self.assertEqual(len(paginas), 2 + 2)
        for vel in paginas[:2]:
            self.assertEqual(round(float(vel.mediabox.width)), 420)
            self.assertIn("VOOR", vel.extract_text())

    def test_al_opgemaakt_label_krijgt_geen_tweede_blok(self) -> None:
        self._huisstijl()
        zending = self._aanvragen()
        Zending.objects.filter(pk=zending.pk).update(opgemaakt=True)
        orders = list(Order.objects.filter(pk=self.order.pk).prefetch_related("lines__product"))
        vel = PdfReader(BytesIO(printbatch_pdf(tenant=self.tenant, orders=orders))).pages[0]
        self.assertEqual(round(float(vel.mediabox.width)), 420)
        self.assertNotIn("VOOR", vel.extract_text())

    def test_huisstijl_van_een_andere_tenant_telt_niet(self) -> None:
        self._huisstijl(self.other_tenant)
        self.assertEqual(round(float(self._batch(self.order)[0].mediabox.width)), 595)

    def test_verdwenen_versiering_batch_gaat_door(self) -> None:
        huisstijl = self._huisstijl()
        huisstijl.versiering.storage.delete(huisstijl.versiering.name)
        self.assertEqual(round(float(self._batch(self.order)[0].mediabox.width)), 420)

    def test_huisstijl_een_keer_per_batch_gelezen(self) -> None:
        self._huisstijl()
        tweede = self._order(self.tenant, self.customer)
        for order in (self.order, tweede):
            self._aanvragen(order)
        orders = list(
            Order.objects.filter(pk__in=[self.order.pk, tweede.pk]).prefetch_related(
                "lines__product"
            )
        )
        with CaptureQueriesContext(connection) as vragen:
            printbatch_pdf(tenant=self.tenant, orders=orders)
        aantal = sum("integrations_labelhuisstijl" in q["sql"] for q in vragen.captured_queries)
        self.assertEqual(aantal, 1)
