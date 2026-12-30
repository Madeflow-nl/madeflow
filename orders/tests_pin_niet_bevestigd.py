"""Mijn dag > Pin niet bevestigd: lijst, teller, afhandelen en de melding (CCV_9d)."""

from __future__ import annotations

from uuid import uuid4

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from alerts.models import Alert
from alerts.services import AlertService
from core.models import TenantStaff
from orders.services.sidebar_service import get_sidebar_counts
from payments.models import Payment
from payments.pin_alerts import ALERT_UNCONFIRMED
from payments.services_pin_unconfirmed import unconfirmed_pin_rows
from payments.tests_services_pin_unconfirmed import _NietBevestigd


class _Lijst(_NietBevestigd):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.url = reverse("orders:pin_niet_bevestigd")

    def afhandel_url(self, pk: int | None = None) -> str:
        return reverse("orders:pin_niet_bevestigd_afhandelen", kwargs={"pk": pk or self.payment.pk})

    def html(self, client: Client | None = None) -> str:
        response = (client or self.client).get(self.url)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def bestelnummer(self) -> str:
        order = self.payment.order
        assert order is not None
        return str(order.order_number)

    def ingelogd_als(self, rol: str) -> Client:
        user = User.objects.create_user(username=f"rol-{rol}", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol)
        client = Client()
        client.login(username=f"rol-{rol}", password="pw")  # noqa: S106
        return client


class LijstTests(_Lijst):
    def test_eigenaar_ziet_de_betaling_met_bestelling_bedrag_en_beide_acties(self) -> None:
        html = self.html()

        self.assertIn(str(self.bestelnummer()), html)
        self.assertIn("Het geld is binnen", html)
        self.assertIn("Ja, afschrijven", html)
        self.assertIn(self.afhandel_url(), html)

    def test_bedrag_boven_duizend_in_de_taal_van_de_medewerker(self) -> None:
        # Via het filter `bedrag` (NL-13b): kop en beide bevestigzinnen.
        Payment.objects.filter(pk=self.payment.pk).update(amount="1128.55")
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        verwacht = {
            "nl": (
                "<strong>€ 1.128,55</strong>",
                "met € 1.128,55 pin",
                "pinbetaling van € 1.128,55 wordt",
            ),
            "en": (
                "<strong>€1,128.55</strong>",
                "with €1,128.55 by card",
                "payment of €1,128.55 will",
            ),
        }
        for taal, teksten in verwacht.items():
            TenantStaff.objects.filter(user=self.user).update(language_preference=taal)
            html = " ".join(self.html().split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_andere_bakkerij_ziet_hem_niet_en_kan_hem_niet_afhandelen(self) -> None:
        self.assertEqual(self.other_client.get(self.url).status_code, 403)

        post = self.other_client.post(self.afhandel_url(), {"actie": "binnen", "bevestigd": "on"})

        self.assertEqual(post.status_code, 403)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_kassier_medewerker_en_bakker_komen_er_niet_in(self) -> None:
        for rol in (TenantStaff.ROLE_CASHIER, TenantStaff.ROLE_EMPLOYEE, TenantStaff.ROLE_BAKER):
            with self.subTest(rol=rol):
                client = self.ingelogd_als(rol)
                self.assertEqual(client.get(self.url).status_code, 403)
                post = client.post(self.afhandel_url(), {"actie": "binnen", "bevestigd": "on"})
                self.assertEqual(post.status_code, 403)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_lijst_kost_geen_query_per_rij(self) -> None:
        with self.assertNumQueries(2):
            een = unconfirmed_pin_rows(self.tenant)
        kopie = Payment.objects.get(pk=self.payment.pk)
        for nummer in range(3):
            kopie.pk = None
            kopie.pos_reference = f"extra-{nummer}"
            kopie.idempotency_key = str(uuid4())
            kopie.save()
        with self.assertNumQueries(2):
            vier = unconfirmed_pin_rows(self.tenant)
        self.assertEqual((len(een), len(vier)), (1, 4))
        self.assertEqual(vier[0].payment.pk, self.payment.pk)  # oudste eerst

    def test_lege_staat(self) -> None:
        Payment.objects.filter(pk=self.payment.pk).update(pos_needs_human_at=None)

        html = self.html()

        self.assertIn("Geen niet bevestigde betalingen", html)
        self.assertNotIn("Ja, afschrijven", html)


class TellerTests(_Lijst):
    def test_teller_telt_alleen_de_eigen_niet_bevestigde_pins(self) -> None:
        self.assertEqual(get_sidebar_counts(self.tenant)["pin_unconfirmed"], 1)
        self.assertEqual(get_sidebar_counts(self.other_tenant)["pin_unconfirmed"], 0)

    def test_menu_toont_de_teller_voor_de_eigenaar_en_niets_voor_de_medewerker(self) -> None:
        self.assertIn(self.url, self.html())

        medewerker = self.ingelogd_als(TenantStaff.ROLE_EMPLOYEE)
        pagina = medewerker.get(reverse("orders:mislukte_pogingen")).content.decode()

        self.assertNotIn(self.url, pagina)
        self.assertNotIn("Pin niet bevestigd", pagina)


class AfhandelenTests(_Lijst):
    def test_bevestigen_zet_op_betaald_en_werkt_de_teller_bij(self) -> None:
        get_sidebar_counts(self.tenant)  # warme cache met 1

        resp = self.client.post(self.afhandel_url(), {"actie": "binnen", "bevestigd": "on"})

        self.assertRedirects(resp, self.url)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(get_sidebar_counts(self.tenant)["pin_unconfirmed"], 0)

    def test_afschrijven_sluit_de_betaling_als_niet_betaald(self) -> None:
        self.client.post(self.afhandel_url(), {"actie": "afschrijven", "bevestigd": "on"})

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")

    def test_zonder_bevestiging_of_met_een_onbekende_actie_gebeurt_er_niets(self) -> None:
        for invoer in ({"actie": "binnen"}, {"actie": "weg", "bevestigd": "on"}, {}):
            with self.subTest(invoer=invoer):
                self.assertRedirects(self.client.post(self.afhandel_url(), invoer), self.url)
                self.payment.refresh_from_db()
                self.assertEqual(self.payment.status, "pending")

    def test_dubbel_versturen_geeft_een_nette_melding(self) -> None:
        invoer = {"actie": "binnen", "bevestigd": "on"}
        self.client.post(self.afhandel_url(), invoer)

        resp = self.client.post(self.afhandel_url(), invoer, follow=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn("al afgehandeld", resp.content.decode())
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    def test_get_op_afhandelen_wordt_geweigerd(self) -> None:
        self.assertEqual(self.client.get(self.afhandel_url()).status_code, 405)


class MeldingTests(_Lijst):
    def melding(self) -> Alert:
        return Alert.objects.get(tenant=self.tenant, alert_type=ALERT_UNCONFIRMED)

    def test_melding_linkt_naar_de_lijst(self) -> None:
        self.assertEqual(self.melding().link, self.url)

    def test_melding_is_niet_weg_te_klikken(self) -> None:
        melding = self.melding()

        AlertService.mark_read(melding.pk, self.tenant)
        AlertService.mark_all_read(self.tenant)

        melding.refresh_from_db()
        self.assertFalse(melding.is_read)

    def test_melding_sluit_na_afhandelen(self) -> None:
        self.client.post(self.afhandel_url(), {"actie": "afschrijven", "bevestigd": "on"})

        self.assertTrue(self.melding().is_read)
