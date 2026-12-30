"""De lade van een geplande levering (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_22).

Basis `_AgendaBase` (klok wo 6 mei 12:00): wekelijks 2x Brood op vrijdag vanaf 15 mei,
klaarstaand vr 8 mei.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.models.audit_log import ActorType
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleRunException,
)
from shop.services.agenda import komende_leveringen
from shop.tests_services_agenda import VR_15, VR_22, _AgendaBase
from shop.views.agenda import lade_data


class LadeDataTests(_AgendaBase):
    def _lade(self, dag: date) -> dict[str, Any]:
        rij = next(r for r in komende_leveringen(self.customer, self.tenant) if r.datum == dag)
        return lade_data(rij)

    def test_geplande_levering_met_regels_en_ritmedag(self) -> None:
        lade = self._lade(VR_15)
        self.assertEqual(lade["run_date"], "2026-05-15")
        self.assertEqual(lade["schedule_id"], self.schedule.pk)
        self.assertEqual(lade["titel"], "Je bestelling van vrijdag 15 mei")
        self.assertEqual(
            [(r["product_id"], r["quantity"]) for r in lade["regels"]], [(self.brood.pk, 2)]
        )
        self.assertEqual(lade["vraag"], "Voor welke vrijdagen?")
        self.assertEqual(lade["volgende_titel"], "Vr 15 mei en alle volgende vrijdagen")
        self.assertEqual(lade["volgende_sub"], "Je vaste bestelling verandert mee")
        self.assertTrue(lade["tot"].startswith("Wijzigen kan tot "))

    def test_afwijkend_toont_de_eenmalige_regels(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_AFWIJKEND,
            regels=[
                {"product_id": self.croissant.pk, "quantity": 5, "selected_options": [{"id": 7}]}
            ],
            created_by_actor=ActorType.CUSTOMER,
        )
        lade = self._lade(VR_22)
        self.assertEqual(lade["soort"], "afwijkend")
        self.assertEqual(lade["regels"][0]["option_ids"], [7])
        self.assertEqual(lade["regels"][0]["quantity"], 5)

    def test_overgeslagen(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_22,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        lade = self._lade(VR_22)
        self.assertEqual(lade["soort"], "overgeslagen")
        self.assertEqual(lade["melding_gewoon"], "Op vr 22 mei krijg je weer je gewone bestelling.")

    def test_meerdere_weekdagen_noemt_de_eigen_dag(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            frequency="specific_weekdays", weekday_mask=[1, 4]
        )
        rijen = komende_leveringen(self.customer, self.tenant)
        dinsdag = next(r for r in rijen if r.datum.weekday() == 1 and r.order is None)
        lade = lade_data(dinsdag)
        self.assertEqual(lade["vraag"], "Voor welke dinsdagen?")
        self.assertIn("en alle volgende dinsdagen", lade["volgende_titel"])
        self.assertEqual(lade["volgende_sub"], "Je vrijdagen blijven zoals ze zijn")

    def test_maandelijks_zegt_leveringen(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(frequency="monthly")
        lade = self._lade(VR_15)
        self.assertEqual(lade["vraag"], "Voor welke leveringen?")
        self.assertEqual(lade["volgende_titel"], "Vr 15 mei en alle volgende leveringen")


@override_settings(ROOT_URLCONF="shop.urls")
class LadePaginaTests(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="lade-klant", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="lade-klant", password="pw")

    def test_geplande_rij_opent_de_lade_met_zijn_eigen_json(self) -> None:
        html = self.browser.get("/account/bestellingen/").content.decode()
        lade_id = f"lade-{self.schedule.pk}-2026-05-15"
        self.assertIn(f"$dispatch('lade-open', '{lade_id}')", html)
        start = html.index(f'id="{lade_id}"')
        blob = html[html.index(">", start) + 1 : html.index("</script>", start)]
        self.assertEqual(json.loads(blob)["run_date"], "2026-05-15")
        self.assertIn('aria-labelledby="lade-titel"', html)
        self.assertIn("js/webshop/levering_lade.js", html)

    def test_datumkiezer_begint_niet_op_een_overgeslagen_dag(self) -> None:
        """Koude blik Fase B, bevinding 8."""
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VR_15,
            soort=SOORT_OVERSLAAN,
            regels=[],
            created_by_actor=ActorType.CUSTOMER,
        )
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertIn("currentNextRunDate: '2026-05-22'", html)

    def test_gepauzeerde_rij_heeft_geen_lade(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(
            paused_until=VR_22, next_run_date=date(2026, 5, 29)
        )
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertNotIn(f"lade-open', 'lade-{self.schedule.pk}-2026-05-15'", html)


class LadeMisbruikTests(_AgendaBase):
    """Gemanipuleerde invoer via de route van de lade: de server weigert."""

    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="lade-api", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="lade-api", password="pw")

    def _post(self, schedule_id: int, body: dict[str, Any]) -> Any:
        return self.browser.post(
            f"/api/order-schedules/{schedule_id}/levering/",
            data=json.dumps(body),
            content_type="application/json",
        )

    def test_datum_die_geen_levering_is(self) -> None:
        r = self._post(
            self.schedule.pk,
            {"run_date": "2026-05-16", "scope": "alleen_deze", "actie": "overslaan"},
        )
        self.assertEqual(r.status_code, 400, r.content)

    def test_onbekende_scope(self) -> None:
        r = self._post(
            self.schedule.pk, {"run_date": "2026-05-15", "scope": "alles", "actie": "overslaan"}
        )
        self.assertEqual(r.status_code, 400, r.content)

    def test_vaste_bestelling_van_een_ander(self) -> None:
        from customers.models import Customer
        from orders.models import Order

        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@x.nl")
        start = Order.objects.create(
            tenant=self.tenant,
            customer=ander,
            status="completed",
            payment_method="on_account",
            order_date=self.klaar.order_date,
            total=Decimal("1.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 4, 1),
        )
        vreemd = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=ander,
            template_order=start,
            frequency="weekly",
            start_date=VR_15,
            next_run_date=VR_15,
            created_by_tenant=False,
        )
        r = self._post(
            vreemd.pk, {"run_date": "2026-05-15", "scope": "alleen_deze", "actie": "overslaan"}
        )
        self.assertEqual(r.status_code, 404, r.content)
        self.assertFalse(ScheduleRunException.objects.filter(schedule=vreemd).exists())

    def test_geldige_invoer_via_dezelfde_route_werkt(self) -> None:
        """Bewijst dat de weigeringen hierboven echt van de API komen, niet van een foute URL."""
        r = self._post(
            self.schedule.pk,
            {"run_date": "2026-05-15", "scope": "alleen_deze", "actie": "overslaan"},
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(
            ScheduleRunException.objects.filter(
                schedule=self.schedule, run_date=VR_15, soort=SOORT_OVERSLAAN
            ).exists()
        )

    def test_product_dat_op_die_dag_niet_kan_geeft_400_met_uitleg(self) -> None:
        """Koude blik Fase B, bevinding 6: was een 500."""
        from datetime import timedelta

        self.croissant.available_until = VR_15 - timedelta(days=1)
        self.croissant.save(update_fields=["available_until"])
        r = self._post(
            self.schedule.pk,
            {
                "run_date": "2026-05-15",
                "scope": "alleen_deze",
                "actie": "regels",
                "lines": [{"product_id": self.croissant.pk, "quantity": 1}],
            },
        )
        self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(r.json()["veld"], "lines")
        self.assertTrue(r.json()["detail"])


@override_settings(ROOT_URLCONF="shop.urls")
class KlaarstaandeLadeTests(_AgendaBase):
    """Mockup 8a/8b: een klaarstaande bestelling uit de vaste bestelling opent dezelfde lade."""

    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="lade-klaar", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="lade-klaar", password="pw")

    def _lade(self, html: str, lade_id: str) -> dict[str, Any]:
        start = html.index(f'id="{lade_id}"')
        lade: dict[str, Any] = json.loads(
            html[html.index(">", start) + 1 : html.index("</script>", start)]
        )
        return lade

    def test_klaarstaande_opent_de_lade_met_de_leverdag(self) -> None:
        html = self.browser.get("/account/bestellingen/").content.decode()
        lade_id = f"lade-order-{self.klaar.pk}"
        self.assertIn(f"$dispatch('lade-open', '{lade_id}')", html)
        lade = self._lade(html, lade_id)
        self.assertEqual((lade["soort"], lade["run_date"]), ("klaarstaand", "2026-05-08"))
        self.assertEqual(lade["meer_url"], f"/account/bestellingen/{self.klaar.pk}/wijzig/")
        self.assertTrue(lade["toon_scope"])
        self.assertEqual(
            [(r["product_id"], r["quantity"]) for r in lade["regels"]], [(self.brood.pk, 2)]
        )

    def test_losse_bestelling_houdt_de_wijzigpagina(self) -> None:
        los = self._order(date(2026, 5, 9))
        self._regel(los, self.croissant, 1, Decimal("2.00"))
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertNotIn(f"lade-order-{los.pk}", html)
        self.assertIn(f'href="/account/bestellingen/{los.pk}/wijzig/"', html)

    def test_niet_alles_paste_melding_en_lade_zonder_scope(self) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 8),
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.brood.pk, "quantity": 4}],
            created_by_actor=ActorType.CUSTOMER,
            toegepast_op_order=self.klaar,
            niet_ingepland=[{"product_id": self.brood.pk, "gevraagd": 4, "ingepland": 2}],
        )
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertIn("konden we 2 van je 4x Brood niet meer inplannen", html)
        lade = self._lade(html, f"lade-order-{self.klaar.pk}")
        self.assertEqual(lade["vol_ids"], [self.brood.pk])
        self.assertFalse(lade["toon_scope"])
        self.assertTrue(lade["toon_gewoon"])
        self.assertEqual(
            lade["vol_tekst"], "Brood is vol op vr 8 mei. Van de rest kun je nog iets kiezen."
        )
        self.assertTrue(lade["tot"].startswith("Kiezen kan tot "))

    def test_eigen_keuze_beantwoordt_de_vraag(self) -> None:
        from recurring_orders.services.levering_scope import wijzig_alleen_deze

        u = ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=date(2026, 5, 8),
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.brood.pk, "quantity": 4}],
            created_by_actor=ActorType.CUSTOMER,
            toegepast_op_order=self.klaar,
            niet_ingepland=[{"product_id": self.brood.pk, "gevraagd": 4, "ingepland": 2}],
        )
        wijzig_alleen_deze(
            self.schedule,
            date(2026, 5, 8),
            actie="regels",
            regels=[{"product_id": self.croissant.pk, "quantity": 1}],
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        u.refresh_from_db()
        self.assertEqual(u.niet_ingepland, [])
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertNotIn("niet meer inplannen", html)

    def test_online_betaalde_bestelling_houdt_de_wijzigpagina(self) -> None:
        self.klaar.payment_method = "mollie"
        self.klaar.save(update_fields=["payment_method"])
        html = self.browser.get("/account/bestellingen/").content.decode()
        self.assertNotIn(f"lade-order-{self.klaar.pk}", html)


@override_settings(ROOT_URLCONF="shop.urls")
class KlaarstaandeLadeExtraTests(_AgendaBase):
    """Koude blik ronde 2, bevinding 1: een eenmalige extra telt nooit dubbel (geld)."""

    def setUp(self) -> None:
        super().setUp()
        from recurring_orders.services.extra_lines import add_extra_line

        # Komt in de klaarstaande van vr 8 mei (samengevoegd met een kale regel).
        add_extra_line(self.schedule, self.brood, 1, actor_user=self.user)
        self.klaar.refresh_from_db()

    def _brood(self) -> int:
        return sum(r.quantity for r in self.klaar.lines.all() if r.product_id == self.brood.pk)

    def _lade(self) -> dict[str, Any]:
        rij = next(
            r for r in komende_leveringen(self.customer, self.tenant) if r.order == self.klaar
        )
        return lade_data(rij)

    def test_lade_toont_het_vaste_deel_en_de_extra_apart(self) -> None:
        self.assertEqual(self._brood(), 3)
        lade = self._lade()
        self.assertEqual(
            [(r["product_id"], r["quantity"]) for r in lade["regels"]], [(self.brood.pk, 2)]
        )
        self.assertEqual(lade["extra_tekst"], "Eenmalig erbij: 1x Brood.")

    def test_opslaan_zonder_wijziging_aan_brood_houdt_drie(self) -> None:
        from recurring_orders.services.levering_scope import wijzig_alleen_deze

        lade = self._lade()
        regels = [
            {"product_id": r["product_id"], "quantity": r["quantity"]} for r in lade["regels"]
        ]
        regels.append({"product_id": self.croissant.pk, "quantity": 1})
        wijzig_alleen_deze(
            self.schedule,
            date(2026, 5, 8),
            actie="regels",
            regels=regels,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        self.klaar.refresh_from_db()
        self.assertEqual(self._brood(), 3)
