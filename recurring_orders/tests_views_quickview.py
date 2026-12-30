"""Het detailpaneel van een vaste afspraak in de backoffice.

Wat hier vastligt: het paneel is tenant-dicht (een afspraak van een andere
bakkerij bestaat niet), alleen personeel komt erbij, en de acties volgen de
toestand van de afspraak uit één bron (``schedule_actions``).

Zie ``docs/features/herhaalde-bestellingen.md``, sectie "Het overzicht en het
detailpaneel".
"""

from __future__ import annotations

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models.audit_log import ActorType
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule, ScheduleExtraLine, ScheduleOrderLink
from recurring_orders.tests_closure_skip import (
    _make_delivery_template_order,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_shipping_product,
    _make_template_order,
)

TODAY = date(2026, 5, 6)


class ScheduleQuickviewTests(FrozenTimeMixin, TwoTenantTestCase):
    """De bakker opent het paneel van een eigen afspraak, en van niets anders."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Zorgcentrum Sonnevanck locatie Noord"
        self.customer.save(update_fields=["name"])
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant, name="Winkel Hoofdstraat")
        template_order = _make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        self.schedule = _make_schedule(
            self.tenant, self.customer, template_order, next_run=TODAY + timedelta(days=3)
        )

    def _url(self, schedule: OrderSchedule) -> str:
        return reverse("recurring-quickview", kwargs={"pk": schedule.pk})

    def _html(self, schedule: OrderSchedule) -> str:
        # Geen HTTP_HOST: de testclient-host "testserver" is de eigen bakkerij.
        # Met TENANT_DOMAIN geeft de tenant-routing een 404 op élke pagina,
        # en dan test een assertNotIn niets meer.
        response = self.client.get(self._url(schedule))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def _wachtend(self, *, met_mandaat: bool = True) -> OrderSchedule:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        if met_mandaat:
            DirectDebitMandate.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                schedule=self.schedule,
                status=DirectDebitMandate.STATUS_PENDING,
                invite_sent_at=timezone.now(),
            )
        return self.schedule

    def test_paneel_toont_de_afspraak_van_de_eigen_bakkerij(self) -> None:
        html = self._html(self.schedule)

        self.assertIn("Zorgcentrum Sonnevanck locatie Noord", html)
        self.assertIn("Wekelijks", html)
        self.assertIn("Brood", html)
        self.assertIn("Winkel Hoofdstraat", html)
        self.assertIn("09-05-2026", html)
        self.assertIn(f"customers/{self.customer.pk}/", html)

    def test_paneel_toont_de_productregels_met_aantal_en_prijs(self) -> None:
        """Verhuisd van de overzichtspagina: daar staan de regels niet meer."""
        html = self._html(self.schedule)

        self.assertIn("qv-products-card", html)
        self.assertIn("qv-product-name", html)
        self.assertIn("2&times;", html)
        self.assertIn("€ 10,90", html)

    def test_overzichtspagina_toont_de_productregels_niet_meer(self) -> None:
        html = self.client.get("/herhalingen/").content.decode()

        self.assertIn("Zorgcentrum Sonnevanck locatie Noord", html)
        self.assertNotIn("qv-products-card", html)
        self.assertNotIn("x25B6", html)

    def test_afspraak_van_een_andere_bakkerij_bestaat_niet(self) -> None:
        """Misbruikscenario: het id raden mag niets opleveren, ook geen 403."""
        ander_product = _make_product(self.other_tenant, self.other_vat_laag, self.price_category)
        ander_template = _make_template_order(
            self.other_tenant,
            self.other_customer,
            ander_product,
            _make_pickup_location(self.other_tenant),
        )
        van_ander = _make_schedule(
            self.other_tenant, self.other_customer, ander_template, next_run=TODAY
        )

        response = self.client.get(self._url(van_ander))

        self.assertEqual(response.status_code, 404)

    def test_zonder_personeelsrol_kom_je_er_niet_in(self) -> None:
        User.objects.create_user(username="klant", password="klantpass")
        vreemde = Client()
        vreemde.login(username="klant", password="klantpass")

        response = vreemde.get(self._url(self.schedule))

        self.assertEqual(response.status_code, 403)

    def test_niet_ingelogd_gaat_naar_de_login(self) -> None:
        response = Client().get(self._url(self.schedule))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_wachtende_aanvraag_toont_vervaldatum_en_intrekken(self) -> None:
        wachtend = self._wachtend()

        html = self._html(wachtend)

        # Zeven dagen na de bevroren woensdag 6 mei 2026.
        self.assertIn("Aanvraag vervalt 13 mei", html)
        self.assertIn("Aanvraag intrekken", html)
        self.assertIn("Mail opnieuw sturen", html)
        self.assertNotIn("Pauzeren", html)
        self.assertNotIn(">Stoppen<", html)

    def test_wachtend_zonder_mandaat_toont_geen_lege_regel(self) -> None:
        wachtend = self._wachtend(met_mandaat=False)

        html = self._html(wachtend)

        self.assertIn("Wacht op bevestiging", html)
        self.assertNotIn("Aanvraag vervalt", html)
        self.assertNotIn("Mail opnieuw sturen", html)

    def test_gestopte_afspraak_heeft_geen_acties_meer(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])

        html = self._html(self.schedule)

        self.assertIn("Gestopt", html)
        self.assertNotIn("Pauzeren", html)
        self.assertNotIn("Stoppen", html)
        self.assertNotIn("Betaalwijze wijzigen", html)

    def test_lopende_afspraak_kan_pauzeren_en_stoppen(self) -> None:
        html = self._html(self.schedule)

        self.assertIn("Betaalwijze wijzigen", html)
        self.assertIn("Pauzeren", html)
        self.assertIn("Stoppen", html)
        self.assertIn("Doorlopend, geen einddatum", html)

    def test_open_eenmalige_extra_staat_in_het_paneel(self) -> None:
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=3,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html(self.schedule)

        self.assertIn("eenmalig", html)
        self.assertIn("3&times;", html)

    def test_klaarstaande_bestelling_is_vanuit_het_paneel_te_openen(self) -> None:
        """29 sep 2026: de bakker kon de bestelling van een vaste klant niet openen."""
        order = _make_template_order(self.tenant, self.customer, self.product, self.location)
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=order, run_date=date(2026, 6, 1)
        )

        html = self._html(self.schedule)

        self.assertIn("Klaar voor de bakkerij", html)
        self.assertIn(reverse("orders:detail", args=[order.pk]), html)
        self.assertIn(f"Open bestelling {order.order_number}", html)

    def test_open_extra_noemt_de_bestelling_waar_hij_in_komt(self) -> None:
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html(self.schedule)

        self.assertIn("komt in de bestelling van za 9 mei", html)
        self.assertIn("Haal weg", html)
        self.assertIn("De klant krijgt hier geen bericht van.", html)

    def test_variant_toont_zijn_maat_in_vaste_inhoud_en_extra(self) -> None:
        """Koude blik 30 sep: een variant heet als het hoofdproduct, de maat staat apart."""
        from products.models import Product

        variant = Product.objects.create(
            tenant=self.tenant,
            name=self.product.name,
            parent=self.product,
            variant_name="Groot 1 kg",
            vat_category=self.vat_laag,
            is_active=True,
        )
        assert self.schedule.template is not None
        self.schedule.template.lines.update(product=variant)
        ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=variant,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html(self.schedule)

        self.assertEqual(html.count('<span class="qv-product-variant">Groot 1 kg</span>'), 2)
        self.assertIn("(Groot 1 kg) weghalen", html)

    def test_eenmalige_extra_van_een_andere_bakkerij_lekt_niet(self) -> None:
        """Een extra-regel die per ongeluk aan een vreemde tenant hangt blijft weg."""
        ander_product = _make_product(self.other_tenant, self.other_vat_laag, self.price_category)
        ScheduleExtraLine.objects.create(
            tenant=self.other_tenant,
            schedule=self.schedule,
            product=ander_product,
            quantity=4,
            created_by_actor=ActorType.CUSTOMER,
        )

        html = self._html(self.schedule)

        self.assertNotIn("eenmalig", html)
        self.assertNotIn("4&times;", html)


class BezorgafspraakInHetPaneelTests(FrozenTimeMixin, TwoTenantTestCase):
    """Het paneel spreekt bezorgen: geen leeg afhaalpunt-vak, maar een adres."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        _make_shipping_product(self.tenant, self.vat_laag, self.price_category)
        self.schedule = _make_schedule(
            self.tenant,
            self.customer,
            _make_delivery_template_order(self.tenant, self.customer, self.product),
            next_run=TODAY + timedelta(days=3),
        )

    def _html(self) -> str:
        response = self.client.get(reverse("recurring-quickview", kwargs={"pk": self.schedule.pk}))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_paneel_toont_bezorgadres_in_plaats_van_afhaalpunt(self) -> None:
        html = self._html()

        self.assertIn("Bezorgadres", html)
        self.assertIn("Keukenstraat 4", html)
        self.assertIn("1234 AB Teststad", html)
        self.assertNotIn("Afhaalpunt", html)

    def test_paneel_spreekt_over_de_volgende_bezorging(self) -> None:
        html = self._html()

        self.assertIn("Volgende bezorging", html)
        self.assertNotIn("Volgende pickup", html)

    def test_afhaalafspraak_blijft_precies_hetzelfde(self) -> None:
        """Regressie: de afhaalvorm verandert geen millimeter."""
        locatie = _make_pickup_location(self.tenant, name="Winkel Hoofdstraat")
        afhaal = _make_schedule(
            self.tenant,
            self.customer,
            _make_template_order(self.tenant, self.customer, self.product, locatie),
            next_run=TODAY + timedelta(days=4),
        )

        response = self.client.get(reverse("recurring-quickview", kwargs={"pk": afhaal.pk}))
        html = response.content.decode()

        self.assertIn("Afhaalpunt", html)
        self.assertIn("Winkel Hoofdstraat", html)
        self.assertIn("Volgende pickup", html)
        self.assertNotIn("Bezorgadres", html)
