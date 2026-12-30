"""Na de markt: invullen wat er van een interne bestelling over was."""

from __future__ import annotations

from datetime import timedelta

from django.http import HttpResponse
from django.urls import reverse

from orders.models import InterneRetour, Order, PickupLocation
from orders.services.interne_voorstel import voorstel_voor
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis


class _Basis(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.order: Order = self._maak(ZATERDAG, 6).order
        self.url = reverse("orders:interne_over", args=[self.order.pk])

    def _get(self, url: str | None = None, **params: str) -> HttpResponse:
        return self.client.get(url or self.url, params, HTTP_HOST=self.host)  # type: ignore[return-value]

    def _post(self, **velden: object) -> HttpResponse:
        return self.client.post(self.url, velden, HTTP_HOST=self.host)  # type: ignore[return-value]

    def _veld(self) -> str:
        return f"over_{self.brood.pk}"


class InterneOverTests(_Basis):
    def test_toont_mee_per_product(self) -> None:
        antwoord = self._get()
        self.assertEqual(antwoord.status_code, 200)
        tekst = antwoord.content.decode()
        self.assertIn(self.brood.name, tekst)
        self.assertIn("6 mee", tekst)
        self.assertIn(f'name="{self._veld()}"', tekst)
        self.assertNotIn("Derving", tekst)  # nog niets opgeslagen

    def test_opslaan_wordt_derving_en_verkleint_het_voorstel(self) -> None:
        antwoord = self._post(**{self._veld(): 2})
        self.assertRedirects(antwoord, self.url, fetch_redirect_response=False)
        retour = InterneRetour.objects.get(order=self.order, product=self.brood)
        self.assertEqual(retour.aantal, 2)

        tekst = self._get().content.decode()
        self.assertIn("Derving", tekst)
        self.assertIn("2 stuks", tekst)
        # Volgende week: 6 mee min 2 over.
        self.assertIn("4 stuks", tekst)
        self.assertIn("al ingevuld", tekst)

    def test_vinkje_alleen_derving_voorstel_blijft_heel(self) -> None:
        antwoord = self._post(**{self._veld(): 2, "voorstel_houden": "on"})
        self.assertRedirects(antwoord, self.url, fetch_redirect_response=False)
        retour = InterneRetour.objects.get(order=self.order)
        self.assertEqual((retour.aantal, retour.verkleint_voorstel), (2, False))
        volgende_week = ZATERDAG + timedelta(days=7)
        self.assertEqual(voorstel_voor(self.punt, volgende_week), {self.brood.pk: 6})

        tekst = self._get().content.decode()
        self.assertIn("2 stuks", tekst)  # derving
        self.assertIn("6 stuks", tekst)  # voorstel ongewijzigd
        self.assertIn("derving telt niet mee", tekst)
        self.assertIn("checked", tekst)  # vinkje blijft aan bij openen

    def test_vinkje_weer_uit_verkleint_het_voorstel(self) -> None:
        self._post(**{self._veld(): 2, "voorstel_houden": "on"})
        self._post(**{self._veld(): 2})
        self.assertEqual(voorstel_voor(self.punt, ZATERDAG + timedelta(days=7)), {self.brood.pk: 4})

    def test_tweede_keer_opslaan_overschrijft(self) -> None:
        self._post(**{self._veld(): 2})
        self._post(**{self._veld(): 1})
        self.assertEqual(InterneRetour.objects.get(order=self.order).aantal, 1)

    def test_meer_over_dan_mee_geweigerd(self) -> None:
        antwoord = self._post(**{self._veld(): 7})
        self.assertEqual(antwoord.status_code, 200)
        self.assertIn("Er kan niet meer over zijn dan er mee ging.", antwoord.content.decode())
        self.assertFalse(InterneRetour.objects.exists())

    def test_negatief_geweigerd(self) -> None:
        self._post(**{self._veld(): -1})
        self.assertFalse(InterneRetour.objects.exists())

    def test_gewone_klantorder_404(self) -> None:
        klant = self._bestel(ZATERDAG, 3)
        url = reverse("orders:interne_over", args=[klant.pk])
        self.assertEqual(self._get(url).status_code, 404)
        antwoord = self.client.post(url, {f"over_{self.brood.pk}": 1}, HTTP_HOST=self.host)
        self.assertEqual(antwoord.status_code, 404)

    def test_order_van_andere_tenant_404(self) -> None:
        host = f"backoffice.{self.OTHER_DOMAIN}"
        self.assertEqual(self.other_client.get(self.url, HTTP_HOST=host).status_code, 404)
        antwoord = self.other_client.post(self.url, {self._veld(): 1}, HTTP_HOST=host)
        self.assertEqual(antwoord.status_code, 404)
        self.assertFalse(InterneRetour.objects.exists())

    def test_noemt_andere_bestelling_van_hetzelfde_punt_die_dag(self) -> None:
        tweede = self._maak(ZATERDAG, 2).order
        self.assertIn(
            reverse("orders:interne_over", args=[tweede.pk]), self._get().content.decode()
        )


class InterneOverDagTests(_Basis):
    def test_dagpaneel_gaat_naar_de_bestelling_van_het_punt(self) -> None:
        winkel = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Teststad", is_eigen_verkooppunt=True
        )
        self._maak(ZATERDAG, 3, punt=winkel)
        antwoord = self._get(
            reverse("orders:interne_over_dag"), datum=ZATERDAG.isoformat(), punt="Markt Teststad"
        )
        self.assertRedirects(antwoord, self.url, fetch_redirect_response=False)

    def test_niets_op_die_dag_404(self) -> None:
        dag = (ZATERDAG + timedelta(days=7)).isoformat()
        url = reverse("orders:interne_over_dag")
        self.assertEqual(self._get(url, datum=dag, punt="Markt Teststad").status_code, 404)
        self.assertEqual(self._get(url, datum="gisteren", punt="Markt Teststad").status_code, 404)
