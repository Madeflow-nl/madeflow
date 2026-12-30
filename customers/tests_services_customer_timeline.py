"""Klant-tijdlijn-service (customers/services/customer_timeline.py).

De boerderij-de-linde-fixture is de acceptatietest van de Definition of Beautiful uit
docs/plans/PLAN_KLANT_TIJDLIJN.md: herinnering bezorgd 9:30, binnengekomen via de link
9:58, bestelling geweigerd 10:01, daarna een order uit de backoffice met bevestiging.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from customers.services.customer_timeline import (
    PAGINA_GROOTTE,
    Tijdlijn,
    TijdlijnRij,
    bedrag_zin,
    bouw_tijdlijn,
    korte_datum,
    mandje_zin,
)
from notifications.models import EmailDeliveryLog
from orders.models import Order, OrderStatusLog
from products.models import Product, ProductRating


def _om(dag: int, uur: int, minuut: int, seconde: int = 0) -> datetime.datetime:
    """Lokale tijd in oktober 2026 als aware datetime."""
    return timezone.make_aware(datetime.datetime(2026, 10, dag, uur, minuut, seconde))


def _rijen(tijdlijn: Tijdlijn) -> list[TijdlijnRij]:
    return [rij for dag in tijdlijn.dagen for rij in dag.rijen]


class TijdlijnBasis(FrozenTimeMixin, TwoTenantTestCase):
    """Dinsdag 6 okt 2026, 17:30: de dag na Boerderij De Wilg."""

    FIXED_NOW = datetime.datetime(2026, 10, 6, 17, 30, 0)

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Boerderij De Wilg en Boerin Isa Kruimelaar"
        self.customer.email = "wout@boer.example"
        self.customer.save(update_fields=["name", "email"])
        self.sil_user = User.objects.create_user(username="sil", password="x")
        self.account = CustomerAccount.objects.create(
            user=self.sil_user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.desem = Product.objects.create(
            tenant=self.tenant, name="Desembrood", sku="D1", vat_category=self.vat_laag
        )
        self.spelt = Product.objects.create(
            tenant=self.tenant, name="Speltbol", sku="S1", vat_category=self.vat_laag
        )

    def _mail(self, tijd: datetime.datetime, email_type: str, **extra: Any) -> None:
        log = EmailDeliveryLog.objects.create(
            tenant=extra.pop("tenant", self.tenant),
            event_type=extra.pop("event_type", EmailDeliveryLog.EventType.DELIVERED),
            recipient_email=extra.pop("recipient_email", "wout@boer.example"),
            sender_domain="mail.example.com",
            email_type=email_type,
            **extra,
        )
        EmailDeliveryLog.objects.filter(pk=log.pk).update(created_at=tijd)

    def _activiteit(self, tijd: datetime.datetime, action: str, **extra: Any) -> None:
        log = ActivityLog.objects.create(
            tenant=extra.pop("tenant", self.tenant),
            action=action,
            target_type=extra.pop("target_type", "customer"),
            target_id=extra.pop("target_id", self.customer.pk),
            **extra,
        )
        ActivityLog.objects.filter(pk=log.pk).update(created_at=tijd)

    def _order(self, tijd: datetime.datetime, nummer: str, **extra: Any) -> Order:
        order = Order.objects.create(
            tenant=extra.pop("tenant", self.tenant),
            customer=extra.pop("customer", self.customer),
            order_number=nummer,
            order_date=tijd,
            total=extra.pop("total", Decimal("377.75")),
            fulfilment_type=extra.pop("fulfilment_type", "delivery"),
            delivery_date=extra.pop("delivery_date", datetime.date(2026, 10, 8)),
            **extra,
        )
        Order.objects.filter(pk=order.pk).update(created_at=tijd)
        return order

    def _beoordeling(
        self,
        tijd: datetime.datetime,
        sterren: int,
        *,
        product: Product | None = None,
        feedback: str = "",
        order: Order | None = None,
        **extra: Any,
    ) -> ProductRating:
        """Beoordeling op een eigen bestelling (unique_together op product plus order)."""
        self.beoordeling_nr = getattr(self, "beoordeling_nr", 0) + 1
        if order is None:
            order = self._order(tijd, f"KRS-R{self.beoordeling_nr}", **extra)
        rating = ProductRating.objects.create(
            product=product or self.desem,
            order=order,
            customer=extra.pop("customer", self.customer),
            stars=sterren,
            feedback=feedback,
        )
        ProductRating.objects.filter(pk=rating.pk).update(created_at=tijd)
        return rating

    def _boerderij_de_linde(self) -> Order:
        self._mail(_om(5, 9, 30), "order_reminder")
        self._activiteit(_om(5, 9, 58), "webshop_ingelogd_via_link")
        self._activiteit(
            _om(5, 10, 1),
            "bestelpoging_geweigerd",
            changes={
                "reden": "botcontrole",
                "melding": "De beveiligingscontrole lukte niet.",
                "fulfilment": "delivery",
                "datum": "2026-10-08",
                "regels": [
                    {"product_id": self.desem.pk, "aantal": 10},
                    {"product_id": self.spelt.pk, "aantal": 3},
                ],
            },
        )
        order = self._order(_om(6, 17, 17, 0), "KRS-2026-2013", created_via="staff_backoffice")
        self._mail(_om(6, 17, 17, 30), "order_confirmation", order_id=order.pk)
        return order


class BoerSilTijdlijnTests(TijdlijnBasis):
    def test_boerderij_de_linde_staat_er_in_een_blik(self) -> None:
        order = self._boerderij_de_linde()
        tijdlijn = bouw_tijdlijn(self.customer, self.tenant)

        self.assertEqual([dag.label for dag in tijdlijn.dagen], ["Vandaag", "Gisteren"])
        rijen = _rijen(tijdlijn)
        self.assertEqual(
            [(timezone.localtime(r.tijd).strftime("%H:%M"), r.zin) for r in rijen],
            [
                ("17:17", "Bestelbevestiging bezorgd"),
                (
                    "17:17",
                    "Bestelling KRS-2026-2013 aangemaakt in de backoffice, "
                    "bezorgen do 8 okt, € 377,75",
                ),
                ("10:01", "Bestelling geweigerd: de beveiligingscontrole lukte niet."),
                ("09:58", "Binnengekomen in de webshop via de link in een mail"),
                ("09:30", "Bestel-herinnering bezorgd"),
            ],
        )
        # Ingeklapt ziet de bakker korte koppen die het soort gebeurtenis eerst noemen.
        self.assertEqual(
            [r.titel for r in rijen],
            [
                "Bestelbevestiging bezorgd",
                "Besteld: KRS-2026-2013",
                "Bestelling geweigerd",
                "Binnen via link in mail",
                "Bestel-herinnering bezorgd",
            ],
        )
        self.assertEqual([r.heeft_inhoud for r in rijen], [True, True, True, True, False])
        poging = rijen[2]
        self.assertTrue(poging.misging)
        self.assertEqual(poging.detail, "In het mandje: 13 producten, bezorgen do 8 okt.")
        self.assertEqual(poging.producten, ("10x Desembrood", "3x Speltbol"))
        self.assertFalse(any(r.misging for r in rijen if r is not poging))
        self.assertEqual(rijen[0].link, f"/orders/{order.pk}/")
        self.assertEqual(rijen[1].link_label, "Bekijk bestelling")

    def test_hooguit_zes_queries_voor_een_pagina(self) -> None:
        self._boerderij_de_linde()
        with CaptureQueriesContext(connection) as ctx:
            bouw_tijdlijn(self.customer, self.tenant)
        self.assertLessEqual(len(ctx.captured_queries), 6)

    def test_lege_tijdlijn(self) -> None:
        tijdlijn = bouw_tijdlijn(self.customer, self.tenant)
        self.assertEqual(tijdlijn.dagen, [])
        self.assertFalse(tijdlijn.heeft_volgende)


class TijdlijnZinnenTests(TijdlijnBasis):
    def test_annulering_en_webshoporder(self) -> None:
        order = self._order(
            _om(1, 8, 0),
            "KRS-1",
            created_via="webshop",
            fulfilment_type="pickup",
            delivery_date=None,
            pickup_date=datetime.date(2026, 10, 3),
            total=Decimal("1234.5"),
        )
        log = OrderStatusLog.objects.create(
            order=order, old_status="pending", new_status="cancelled", via="backoffice"
        )
        OrderStatusLog.objects.filter(pk=log.pk).update(created_at=_om(2, 9, 0))
        zinnen = [r.zin for r in _rijen(bouw_tijdlijn(self.customer, self.tenant))]
        self.assertEqual(
            zinnen,
            [
                "Bestelling KRS-1 geannuleerd",
                "Bestelling KRS-1 geplaatst in de webshop, afhalen za 3 okt, € 1.234,50",
            ],
        )

    def test_kassa_order_zonder_datum(self) -> None:
        self._order(
            _om(1, 8, 0), "K-1", created_via="kassa", fulfilment_type="counter", delivery_date=None
        )
        zin = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0].zin
        self.assertEqual(zin, "Bestelling K-1 aangemaakt aan de kassa, € 377,75")

    def test_gebouncede_mail_is_misgegaan(self) -> None:
        self._mail(_om(4, 12, 0), "invoice", event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL)
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(rij.zin, "Factuur kwam niet aan: het adres weigerde de mail")
        self.assertTrue(rij.misging)

    def test_validatie_toont_de_melding_die_de_klant_zag(self) -> None:
        self._activiteit(
            _om(4, 12, 0),
            "bestelpoging_geweigerd",
            changes={"reden": "capaciteit", "melding": "Zondagsbrood is uitverkocht."},
        )
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(
            rij.zin, 'Bestelling geweigerd met de melding "Zondagsbrood is uitverkocht".'
        )
        self.assertEqual(rij.detail, "")

    def test_activiteit_op_het_account_telt_mee(self) -> None:
        self._activiteit(
            _om(4, 12, 0),
            "magic_link_aangevraagd",
            target_type="customeraccount",
            target_id=self.account.pk,
        )
        self._activiteit(_om(4, 13, 0), "iets_nieuws_zonder_zin")
        zinnen = [r.zin for r in _rijen(bouw_tijdlijn(self.customer, self.tenant))]
        self.assertEqual(
            zinnen, ["Wijziging bij deze klant", "Inloglink voor de webshop aangevraagd"]
        )

    def test_kassa_bestelling_voor_later_toont_de_afhaaldag(self) -> None:
        self._order(
            _om(1, 8, 0),
            "K-2",
            created_via="kassa",
            fulfilment_type="pickup",
            delivery_date=None,
            pickup_date=datetime.date(2026, 10, 3),
        )
        zin = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0].zin
        self.assertEqual(
            zin, "Bestelling K-2 aangemaakt aan de kassa, afhalen za 3 okt, €\u00a0377,75"
        )

    def test_geimporteerde_order_staat_op_de_besteldatum(self) -> None:
        order = self._order(_om(1, 8, 0), "WOO-1", created_via="")
        Order.objects.filter(pk=order.pk).update(
            order_date=timezone.make_aware(datetime.datetime(2025, 3, 2, 14, 0)),
            created_at=_om(6, 2, 0),
        )
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(timezone.localtime(rij.tijd).date(), datetime.date(2025, 3, 2))

    def test_klantactie_in_de_webshop_heeft_eigen_zin(self) -> None:
        self._activiteit(
            _om(4, 12, 0),
            "bestelherinnering_ingesteld",
            target_type="customeraccount",
            target_id=self.account.pk,
        )
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(rij.zin, "Bestelherinnering ingesteld in de webshop")

    def test_mislukte_betaling_is_misgegaan_en_staat_onder_het_filter(self) -> None:
        order = self._order(_om(5, 10, 0), "WS-1", created_via="webshop")
        log = OrderStatusLog.objects.create(
            order=order, old_status="pending", new_status="failed", via="webhook"
        )
        OrderStatusLog.objects.filter(pk=log.pk).update(created_at=_om(5, 10, 20))
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(rij.zin, "Betaling van bestelling WS-1 mislukt; de bestelling staat niet")
        self.assertTrue(rij.misging)
        misging = _rijen(bouw_tijdlijn(self.customer, self.tenant, alleen_misging=True))
        self.assertEqual([r.zin for r in misging], [rij.zin])

    def test_deelorder_staat_op_het_splitmoment(self) -> None:
        moeder = self._order(_om(5, 9, 58), "KRS-1", created_via="webshop")
        kind = self._order(_om(5, 9, 58), "KRS-1-B", created_via="staff_backoffice")
        Order.objects.filter(pk=kind.pk).update(split_parent=moeder, created_at=_om(6, 11, 0))
        rijen = _rijen(bouw_tijdlijn(self.customer, self.tenant))
        self.assertEqual(
            [(timezone.localtime(r.tijd).strftime("%d %H:%M"), r.zin.split(",")[0]) for r in rijen],
            [
                ("06 11:00", "Bestelling KRS-1-B aangemaakt in de backoffice"),
                ("05 09:58", "Bestelling KRS-1 geplaatst in de webshop"),
            ],
        )

    def test_bedrag_zin(self) -> None:
        self.assertEqual(bedrag_zin({}), "")
        self.assertEqual(bedrag_zin({"bedrag": "21.75"}), "Samen ca. €\u00a021,75.")

    def test_korte_datum(self) -> None:
        self.assertEqual(korte_datum(datetime.date(2026, 10, 5)), "ma 5 okt")
        self.assertEqual(korte_datum(datetime.date(2025, 3, 2)), "zo 2 mrt 2025")

    def test_mandje_zin_met_en_zonder_datum(self) -> None:
        regels = ((1, 2), (2, 3))
        self.assertEqual(
            mandje_zin(regels, {"fulfilment": "pickup", "datum": "2026-10-10"}),
            "In het mandje: 5 producten, afhalen za 10 okt.",
        )
        self.assertEqual(mandje_zin(regels, {}), "In het mandje: 5 producten.")
        self.assertEqual(mandje_zin(((1, 1),), {}), "In het mandje: 1 product.")
        self.assertEqual(
            mandje_zin(((1, 1),), {"fulfilment": "delivery", "datum": "2026-10-08"}),
            "In het mandje: 1 product, bezorgen do 8 okt.",
        )
        self.assertEqual(
            mandje_zin(regels, {"bedrag": "1234.50", "bedrag_incl_btw": True}),
            "In het mandje: 5 producten. Samen ca. €\u00a01.234,50.",
        )
        self.assertEqual(
            mandje_zin(regels, {"bedrag": "40.00", "bedrag_incl_btw": False}),
            "In het mandje: 5 producten. Samen ca. €\u00a040,00 excl. btw.",
        )
        # Begrensd mandje: het bewaarde totaal wint van de (afgekapte) regels.
        self.assertEqual(
            mandje_zin(((1, 2),), {"aantal_producten": 900}), "In het mandje: 900 producten."
        )


class TijdlijnBeoordelingTests(TijdlijnBasis):
    """Elke sterren-beoordeling is een rij, ook de hoge: 1 tot en met 5 sterren."""

    def _beoordelingsrijen(self, **kwargs: Any) -> list[TijdlijnRij]:
        rijen = _rijen(bouw_tijdlijn(self.customer, self.tenant, **kwargs))
        return [rij for rij in rijen if rij.kop.startswith("Beoordeling:")]

    def test_elke_score_van_een_tot_vijf_levert_een_rij(self) -> None:
        self._beoordeling(_om(2, 9, 0), 1, product=self.desem)
        self._beoordeling(_om(3, 9, 0), 3, product=self.desem)
        self._beoordeling(_om(4, 9, 0), 5, product=self.spelt)
        self.assertEqual(
            [rij.kop for rij in self._beoordelingsrijen()],
            [
                "Beoordeling: 5 sterren, Speltbol",
                "Beoordeling: 3 sterren, Desembrood",
                "Beoordeling: 1 ster, Desembrood",
            ],
        )

    def test_hele_zin_reactietekst_en_link_naar_de_bestelling(self) -> None:
        rating = self._beoordeling(
            _om(4, 9, 0), 2, product=self.desem, feedback="Minder lucht er in."
        )
        rij = self._beoordelingsrijen()[0]
        self.assertEqual(rij.zin, "Desembrood beoordeeld met 2 van de 5 sterren.")
        self.assertEqual(rij.detail, "Minder lucht er in.")
        self.assertEqual(rij.link, f"/orders/{rating.order_id}/")
        self.assertEqual(rij.link_label, "Bekijk bestelling")
        self.assertEqual(timezone.localtime(rij.tijd).strftime("%d %H:%M"), "04 09:00")

    def test_een_ster_staat_in_het_enkelvoud(self) -> None:
        self._beoordeling(_om(4, 9, 0), 1, product=self.spelt)
        rij = self._beoordelingsrijen()[0]
        self.assertEqual(rij.kop, "Beoordeling: 1 ster, Speltbol")
        self.assertEqual(rij.zin, "Speltbol beoordeeld met 1 van de 5 sterren.")

    def test_beoordeling_zonder_tekst_heeft_geen_detail(self) -> None:
        self._beoordeling(_om(4, 9, 0), 5, product=self.desem)
        self.assertEqual(self._beoordelingsrijen()[0].detail, "")

    def test_product_zonder_naam_valt_terug_op_onbekend_product(self) -> None:
        self._beoordeling(_om(4, 9, 0), 5, product=self.desem)
        Product.objects.filter(pk=self.desem.pk).update(name="")
        self.assertEqual(
            self._beoordelingsrijen()[0].kop,
            "Beoordeling: 5 sterren, Product dat niet meer bestaat",
        )

    def test_drie_sterren_ging_mis_en_vier_sterren_niet(self) -> None:
        self._beoordeling(_om(3, 9, 0), 3, product=self.desem)
        self._beoordeling(_om(4, 9, 0), 4, product=self.spelt)
        self.assertEqual(
            [(rij.kop, rij.misging) for rij in self._beoordelingsrijen()],
            [
                ("Beoordeling: 4 sterren, Speltbol", False),
                ("Beoordeling: 3 sterren, Desembrood", True),
            ],
        )

    def test_alleen_wat_misging_houdt_de_lage_beoordelingen_over(self) -> None:
        self._beoordeling(_om(3, 9, 0), 3, product=self.desem)
        self._beoordeling(_om(4, 9, 0), 4, product=self.spelt)
        self.assertEqual(
            [rij.kop for rij in self._beoordelingsrijen(alleen_misging=True)],
            ["Beoordeling: 3 sterren, Desembrood"],
        )

    def test_beoordeling_valt_onder_bestellingen_en_niet_onder_de_andere_soorten(self) -> None:
        self._beoordeling(_om(4, 9, 0), 5, product=self.desem)
        self.assertEqual(len(self._beoordelingsrijen(soort="bestellingen")), 1)
        self.assertEqual(self._beoordelingsrijen(soort="mails"), [])
        self.assertEqual(self._beoordelingsrijen(soort="inloggen"), [])
        self.assertEqual(self._beoordelingsrijen(soort="overig"), [])

    def test_beoordeling_van_een_andere_klant_komt_er_niet_bij(self) -> None:
        andere = Customer.objects.create(
            tenant=self.tenant, name="Andere klant", email="anders@example.com"
        )
        self._beoordeling(_om(4, 9, 0), 1, product=self.desem, customer=andere)
        self.assertEqual(self._beoordelingsrijen(), [])

    def test_alleen_de_beoordelingsrij_heeft_de_eigen_subsoort(self) -> None:
        # De template kiest het ster-icoon op de subsoort; de soort blijft "bestellingen",
        # zodat er geen filterknop bij komt.
        self._boerderij_de_linde()
        self._beoordeling(_om(6, 18, 0), 5, product=self.desem)
        rijen = _rijen(bouw_tijdlijn(self.customer, self.tenant))
        met_subsoort = [rij for rij in rijen if rij.subsoort]
        self.assertEqual([rij.kop for rij in met_subsoort], ["Beoordeling: 5 sterren, Desembrood"])
        self.assertEqual(met_subsoort[0].subsoort, "beoordeling")
        self.assertEqual(met_subsoort[0].soort, "bestellingen")

    def test_de_zesde_query_is_de_laatste_die_past(self) -> None:
        self._boerderij_de_linde()
        self._beoordeling(_om(6, 18, 0), 2, product=self.desem, feedback="Te vast.")
        with CaptureQueriesContext(connection) as ctx:
            bouw_tijdlijn(self.customer, self.tenant)
        self.assertLessEqual(len(ctx.captured_queries), 6)


class TijdlijnFilterTests(TijdlijnBasis):
    def setUp(self) -> None:
        super().setUp()
        self._boerderij_de_linde()
        self._activiteit(_om(3, 9, 0), "customer_edited")
        self._mail(_om(3, 8, 0), "invoice", event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL)

    def _soorten(self, **kwargs: Any) -> list[str]:
        return [r.zin for r in _rijen(bouw_tijdlijn(self.customer, self.tenant, **kwargs))]

    def test_filter_bestellingen(self) -> None:
        zinnen = self._soorten(soort="bestellingen")
        self.assertEqual(len(zinnen), 2)
        self.assertTrue(all(z.startswith("Bestelling") for z in zinnen))

    def test_filter_mails(self) -> None:
        self.assertEqual(
            self._soorten(soort="mails"),
            [
                "Bestelbevestiging bezorgd",
                "Bestel-herinnering bezorgd",
                "Factuur kon tijdelijk niet worden afgeleverd",
            ],
        )

    def test_filter_inloggen(self) -> None:
        self.assertEqual(
            self._soorten(soort="inloggen"),
            ["Binnengekomen in de webshop via de link in een mail"],
        )

    def test_filter_overig(self) -> None:
        self.assertEqual(self._soorten(soort="overig"), ["Klantgegevens gewijzigd"])

    def test_alleen_wat_misging(self) -> None:
        self.assertEqual(
            self._soorten(alleen_misging=True),
            [
                "Bestelling geweigerd: de beveiligingscontrole lukte niet.",
                "Factuur kon tijdelijk niet worden afgeleverd",
            ],
        )

    def test_filter_zonder_resultaat(self) -> None:
        self.assertEqual(self._soorten(soort="inloggen", alleen_misging=True), [])


class TijdlijnPagineringTests(TijdlijnBasis):
    def test_vijftig_per_pagina_over_bronnen_heen(self) -> None:
        for i in range(30):
            self._mail(_om(1, 8, 0) + datetime.timedelta(minutes=2 * i), "order_reminder")
            self._activiteit(
                _om(1, 8, 1) + datetime.timedelta(minutes=2 * i), "webshop_ingelogd_via_link"
            )
        eerste = bouw_tijdlijn(self.customer, self.tenant)
        tweede = bouw_tijdlijn(self.customer, self.tenant, pagina=2)
        self.assertEqual(len(_rijen(eerste)), PAGINA_GROOTTE)
        self.assertTrue(eerste.heeft_volgende)
        self.assertEqual(len(_rijen(tweede)), 10)
        self.assertFalse(tweede.heeft_volgende)
        alle = _rijen(eerste) + _rijen(tweede)
        self.assertEqual([r.tijd for r in alle], sorted((r.tijd for r in alle), reverse=True))
        self.assertEqual(alle[-1].tijd, _om(1, 8, 0))


class TijdlijnTenantIsolatieTests(TijdlijnBasis):
    def test_zelfde_email_bij_andere_tenant_levert_niets(self) -> None:
        self.other_customer.email = "wout@boer.example"
        self.other_customer.save(update_fields=["email"])
        self._mail(_om(5, 9, 30), "order_reminder", tenant=self.other_tenant)
        self._activiteit(_om(5, 9, 58), "webshop_ingelogd_via_link", tenant=self.other_tenant)
        self._order(
            _om(5, 10, 0), "ANDER-1", tenant=self.other_tenant, customer=self.other_customer
        )
        self.assertEqual(_rijen(bouw_tijdlijn(self.customer, self.tenant)), [])

    def test_klant_van_andere_tenant_geeft_lege_tijdlijn(self) -> None:
        self._boerderij_de_linde()
        self.assertEqual(bouw_tijdlijn(self.customer, self.other_tenant).dagen, [])

    def test_beoordeling_op_een_order_van_een_andere_tenant_lekt_niet(self) -> None:
        # Geconstrueerd datalek: de order hangt aan de andere tenant, de beoordeling aan
        # deze klant. ProductRating heeft geen tenant-veld, dus order__tenant is de enige
        # bewaker en de statische scoping-guard kijkt hier niet naar.
        self._beoordeling(_om(4, 9, 0), 1, product=self.desem, tenant=self.other_tenant)
        self.assertEqual(_rijen(bouw_tijdlijn(self.customer, self.tenant)), [])

    def test_productnamen_alleen_uit_de_eigen_tenant(self) -> None:
        vreemd = Product.objects.create(
            tenant=self.other_tenant, name="Geheim", sku="X", vat_category=self.other_vat_laag
        )
        self._activiteit(
            _om(5, 10, 1),
            "bestelpoging_geweigerd",
            changes={"reden": "botcontrole", "regels": [{"product_id": vreemd.pk, "aantal": 1}]},
        )
        rij = _rijen(bouw_tijdlijn(self.customer, self.tenant))[0]
        self.assertEqual(rij.producten, ("1x Product dat niet meer bestaat",))
