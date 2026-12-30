"""Betaalwijzes per klantgroep op de tab Betalingen (PLAN_BACKOFFICE_OPRUIMEN COMMIT_16b)."""

from __future__ import annotations

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from payments.services_betaalwijzes import sla_betaalwijzes_op
from products.models import PriceCategory


class SlaBetaalwijzesOpTests(TwoTenantTestCase):
    def _cat(self) -> PriceCategory:
        cat: PriceCategory | None = PriceCategory.objects.for_tenant(self.tenant).first()
        assert cat is not None
        return cat

    def test_slaat_aangevinkte_wijzes_op_in_vaste_volgorde(self) -> None:
        cat = self._cat()
        sla_betaalwijzes_op(self.tenant, {cat.pk: {"cod", "mollie"}})
        cat.refresh_from_db()
        self.assertEqual(cat.allowed_payment_methods, ["mollie", "cod"])

    def test_niets_aangevinkt_valt_terug_op_online(self) -> None:
        cat = self._cat()
        sla_betaalwijzes_op(self.tenant, {cat.pk: set()})
        cat.refresh_from_db()
        self.assertEqual(cat.allowed_payment_methods, ["mollie"])

    def test_groep_van_andere_bakkerij_blijft_onaangeroerd(self) -> None:
        ander = self.other_price_category
        voor = list(ander.allowed_payment_methods)
        sla_betaalwijzes_op(self.tenant, {ander.pk: {"cod"}})
        ander.refresh_from_db()
        self.assertEqual(ander.allowed_payment_methods, voor)

    def test_opslaan_op_bestelproces_raakt_betaalwijzes_niet(self) -> None:
        cat = self._cat()
        sla_betaalwijzes_op(self.tenant, {cat.pk: {"mollie", "cod"}})
        self.client.post(
            reverse("core:settings_tab", kwargs={"tab": "bestelproces"}),
            {"fulfilment_mode": "pickup_only", "order_cutoff_days": "1"},
        )
        cat.refresh_from_db()
        self.assertEqual(cat.allowed_payment_methods, ["mollie", "cod"])

    def test_kaart_op_betalingen_slaat_op(self) -> None:
        cat = self._cat()
        response = self.client.post(
            reverse("core:settings_tab", kwargs={"tab": "betalingen"}),
            {"betaalwijzes_form": "1", f"payment_cod_{cat.pk}": "on"},
        )
        self.assertEqual(response.status_code, 302)
        cat.refresh_from_db()
        self.assertEqual(cat.allowed_payment_methods, ["cod"])
        pagina = self.client.get(reverse("core:settings_tab", kwargs={"tab": "betalingen"}))
        self.assertContains(pagina, "Betaalwijzes per klantgroep")
        bestelproces = self.client.get(reverse("core:settings_tab", kwargs={"tab": "bestelproces"}))
        self.assertNotContains(bestelproces, "Betaalwijzes per klantgroep")
