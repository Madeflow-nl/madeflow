"""Preview van Sla over: orderkaart, inhoud E1/E2/E3 en het endpoint (COMMIT_10b).

Fixtures uit `tests_services_extra_in_order` (FIXED_NOW woensdag 6 mei 2026, klaarstaande
bestelling voor vrijdag 8 mei, `next_run_date` 15 mei).
"""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import patch

from django.utils import translation

from orders.models import Order
from recurring_orders import tests_api_extra_lines as api_tests
from recurring_orders.services.levering_preview import (
    dag_datum,
    dag_datum_taal,
    order_kaart,
    skip_preview,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"


class SkipPreviewTests(_ExtraInOrderBase):
    def test_e1_preview(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.croissant, 1)
        preview = skip_preview(self.schedule)
        self.assertEqual(preview["soort"], "klaarstaand")
        self.assertEqual(preview["datum_tekst"], "vrijdag 08 mei")
        self.assertEqual(preview["volgende_tekst"], "vrijdag 15 mei")
        self.assertEqual(preview["order"]["order_number"], self.klaar.order_number or "")
        self.assertEqual(preview["extras"], [{"quantity": 1, "name": "Croissant"}])
        eenmalig = [r["name"] for r in preview["order"]["regels"] if r["eenmalig"]]
        self.assertEqual(eenmalig, ["Croissant"])

    def test_e1_preview_dagen_in_de_taal_van_de_klant(self) -> None:
        """61T013: dagen per taal; datum (ISO) en bestelling blijven gelijk."""
        verwacht = {
            "en": ("Friday 8 May", "Friday 15 May"),
            "de": ("Freitag, 8. Mai", "Freitag, 15. Mai"),
            "fr": ("vendredi 8 mai", "vendredi 15 mai"),
        }
        for taal, dagen in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                preview = skip_preview(self.schedule)
                self.assertEqual((preview["datum_tekst"], preview["volgende_tekst"]), dagen)
                self.assertEqual(preview["datum"], "2026-05-08")

    def test_e2_preview(self) -> None:
        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        preview = skip_preview(self.schedule)
        self.assertEqual(preview["soort"], "vast")
        self.assertEqual(preview["vast_tekst"], "donderdag 07 mei")
        self.assertEqual(preview["datum_tekst"], "vrijdag 15 mei")
        self.assertEqual(preview["volgende_tekst"], "vrijdag 22 mei")
        self.assertEqual(preview["wijzigen_tot_tekst"], "dinsdag 05 mei, 18:00")
        # 61T014: de grens in de taal van de klant, de tijd blijft 24-uurs.
        with translation.override("en"):
            self.assertEqual(
                skip_preview(self.schedule)["wijzigen_tot_tekst"], "Tuesday 5 May, 18:00"
            )

    def test_e3_preview(self) -> None:
        self.klaar.delete()
        preview = skip_preview(self.schedule)
        self.assertEqual(preview["soort"], "run")
        self.assertIsNone(preview["order"])


class OrderKaartTests(_ExtraInOrderBase):
    def test_kaart_bevat_wat_de_klant_kent(self) -> None:
        kaart = order_kaart(Order.objects.get(pk=self.klaar.pk))
        self.assertEqual(kaart["datum_tekst"], "Vrijdag 08 mei")
        self.assertEqual(kaart["relatief"], "over 2 dagen")  # zelfde helper als Mijn bestellingen
        self.assertEqual(kaart["locatie"], "Bakkerij")
        self.assertEqual([r["name"] for r in kaart["regels"]], ["Brood"])

    def test_kaart_in_de_taal_van_de_klant_en_nl_gelijk(self) -> None:
        """61T012: dag, label en bedrag in de actieve taal; `bedrag` blijft "10,41"."""
        verwacht = {
            "nl": ("Vrijdag 08 mei", "Afhalen bij", "€ 10,41"),
            "en": ("Friday 8 May", "Collection at", "€10.41"),
            "de": ("Freitag, 8. Mai", "Abholung bei", "10,41\u00a0€"),
            "fr": ("Vendredi 8 mai", "Retrait à", "10,41\u00a0€"),
        }
        order = Order.objects.get(pk=self.klaar.pk)
        for taal, (datum, label, totaal) in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                kaart = order_kaart(order)
                self.assertEqual(
                    (kaart["datum_tekst"], kaart["locatie_label"], kaart["bedrag_tekst"]),
                    (datum, label, totaal),
                )
                self.assertEqual(kaart["bedrag"], "10,41")
                self.assertTrue(kaart["regels"][0]["bedrag_tekst"])

    def test_samengevoegde_regel_noemt_het_eenmalige_deel(self) -> None:
        # Brood staat vast (2) in de bestelling; een extra Brood voegt samen tot 4.
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.brood, 2)
        regels = order_kaart(Order.objects.get(pk=self.klaar.pk))["regels"]
        brood = next(r for r in regels if r["name"] == "Brood")
        self.assertTrue(brood["eenmalig"])
        self.assertEqual(brood["eenmalig_deel"], 2)
        self.assertLess(brood["eenmalig_deel"], brood["quantity"])

    def test_losse_extra_regel_is_helemaal_eenmalig(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            self._voeg_toe(self.croissant, 2)
        regels = order_kaart(Order.objects.get(pk=self.klaar.pk))["regels"]
        croissant = next(r for r in regels if r["name"] == "Croissant")
        self.assertEqual(croissant["eenmalig_deel"], croissant["quantity"])

    def test_dag_datum_voluit_met_voorloopnul(self) -> None:
        self.assertEqual(dag_datum(date(2026, 10, 1)), "donderdag 01 oktober")

    def test_dag_datum_taal_per_taal_en_dag_datum_blijft_nl(self) -> None:
        """61T010: voluit in de actieve taal; NL exact `dag_datum`, dat zelf NL blijft."""
        dag = date(2026, 5, 8)
        verwacht = {
            "nl": "vrijdag 08 mei",
            "en": "Friday 8 May",
            "de": "Freitag, 8. Mai",
            "fr": "vendredi 8 mai",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(dag_datum_taal(dag), tekst)
                self.assertEqual(dag_datum(dag), "vrijdag 08 mei")


ENDPOINT = api_tests.ENDPOINT


class SkipPreviewApiTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_eigenaar_krijgt_de_preview(self) -> None:
        response = self.klant_client.get(f"{ENDPOINT}{self.schedule.id}/skip-preview/")
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)
        self.assertEqual(body["soort"], "klaarstaand")
        self.assertEqual(body["datum_tekst"], "vrijdag 08 mei")
        self.assertEqual(body["order"]["order_number"], self.klaar.order_number or "")

    def test_ander_schedule_geeft_404(self) -> None:
        from customers.models import Customer
        from recurring_orders.models import OrderSchedule

        ander = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=Customer.objects.create(tenant=self.tenant, name="Iemand anders"),
            frequency="weekly",
            start_date=date(2026, 5, 15),
            next_run_date=date(2026, 5, 15),
            created_by_tenant=True,
        )
        response = self.klant_client.get(f"{ENDPOINT}{ander.id}/skip-preview/")
        self.assertEqual(response.status_code, 404)


class PauzePreviewTests(_ExtraInOrderBase):
    def test_klaarstaande_voor_cutoff_vervalt_en_runs_komen_niet(self) -> None:
        from recurring_orders.services.levering_preview import pauze_preview

        preview = pauze_preview(self.schedule, date(2026, 5, 23))
        self.assertEqual(
            [k["order_number"] for k in preview["vervalt"]], [self.klaar.order_number or ""]
        )
        self.assertEqual(preview["gaat_door"], [])
        self.assertEqual(preview["ook_niet"], ["vrijdag 15 mei", "vrijdag 22 mei"])

    def test_vastliggende_gaat_door(self) -> None:
        from recurring_orders.services.levering_preview import pauze_preview

        self.klaar.delete()
        self._klaarstaand(date(2026, 5, 7))
        preview = pauze_preview(self.schedule, date(2026, 5, 16))
        self.assertEqual(preview["vervalt"], [])
        self.assertEqual(len(preview["gaat_door"]), 1)

    def test_preview_belooft_precies_wat_pauzeren_annuleert(self) -> None:
        from recurring_orders.services.create import pause_schedule
        from recurring_orders.services.levering_preview import pauze_preview

        vast = self._klaarstaand(date(2026, 5, 7))
        preview = pauze_preview(self.schedule, date(2026, 5, 23))
        beloofd = {k["order_number"] for k in preview["vervalt"]}
        with patch("recurring_orders.services.create.enqueue"):
            pause_schedule(self.schedule, until_date=date(2026, 5, 23), actor_user=self.user)
        geannuleerd = {
            o.order_number
            for o in Order.objects.filter(pk__in=[self.klaar.pk, vast.pk], status="cancelled")
        }
        self.assertEqual(beloofd, geannuleerd)


class PauzePreviewApiTests(api_tests.ExtraInKlaarstaandeBestellingApiTests):
    def test_preview_bevat_orderkaart_en_hervatdag(self) -> None:
        response = self.klant_client.get(
            f"{ENDPOINT}{self.schedule.id}/pause-preview/?until_date=2026-05-16"
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = json.loads(response.content)
        self.assertEqual(body["resume_date"], "2026-05-22")
        self.assertEqual(body["resume_tekst"], "vrijdag 22 mei")
        self.assertEqual(len(body["vervalt"]), 1)
        self.assertEqual(body["ook_niet"], ["vrijdag 15 mei"])


class VensterLinksTests(_ExtraInOrderBase):
    def test_venster_tot_en_met_de_grens(self) -> None:
        from recurring_orders.services.create import venster_links

        later = self._klaarstaand(date(2026, 5, 20))
        orders = [link.order for link in venster_links(self.schedule, date(2026, 5, 15))]
        self.assertEqual(orders, [self.klaar])
        self.assertNotIn(later, orders)

    def test_alleen_precies_die_run(self) -> None:
        from recurring_orders.services.create import venster_links

        self._klaarstaand(date(2026, 5, 20))
        links = list(venster_links(self.schedule, date(2026, 5, 20), only_run_date=True))
        self.assertEqual([link.run_date for link in links], [date(2026, 5, 20)])
