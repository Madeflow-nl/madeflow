"""Kaart "Verzending" op de orderdetail: statuslijn, tijden, acties ter plekke (verzendflow COMMIT_14)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from integrations.models import VervoerderKoppeling, Zending
from orders.models import Order


class ZendingBlokTests(MadeFlowTestCase):
    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": Decimal("10"),
            "shipping_street": "Dorpsstraat",
            "shipping_house_number": "12",
            "shipping_postcode": "1234AB",
            "shipping_city": "Ergens",
        }
        data.update(velden)
        return Order.objects.create(**data)

    def _detail(self, order: Order) -> Any:
        return self.client.get(reverse("orders:detail", args=[order.pk]))

    def test_post_order_toont_kaart_in_plaats_van_statusblok(self) -> None:
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        response = self._detail(self._order())
        self.assertContains(response, "Status · Pakket")
        self.assertContains(response, 'class="card status-track-card"', count=1)  # één statuskaart
        self.assertContains(response, "Ingepakt melden")
        self.assertContains(response, "tik om door te zetten")
        self.assertContains(response, reverse("orders:ingepakt"))
        self.assertContains(response, 'value="label_maken"')

    def test_label_klaar_toont_barcode_en_print(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="R",
            status="label_gemaakt",
            barcode="3SNEPX",
            label_pdf="labels/x.pdf",
        )
        response = self._detail(order)
        self.assertContains(response, "3SNEPX")
        self.assertContains(response, reverse("orders:verzend_print"))
        self.assertNotContains(response, 'value="label_maken"')

    def test_mislukt_label_toont_melding_bij_de_stap(self) -> None:
        order = self._order()
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant,
            order=order,
            koppeling=koppeling,
            soort="pakket",
            referentie="R",
            status="fout",
            fout_melding="Postcode onbekend.",
        )
        response = self._detail(order)
        self.assertContains(response, "Postcode onbekend.")
        self.assertContains(response, "Opnieuw proberen")

    def test_label_maken_vanaf_detail_gaat_terug_naar_detail(self) -> None:
        from unittest.mock import patch

        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        order = self._order()
        detail = reverse("orders:detail", args=[order.pk])
        with patch("integrations.tasks.maak_zending_taak.delay"):
            response = self.client.post(
                reverse("orders:verzend_actie"),
                {"actie": "label_maken", "orders": [order.pk], "next": detail},
            )
        self.assertRedirects(response, detail, fetch_redirect_response=False)
        self.assertTrue(Zending.objects.filter(order=order).exists())

    def test_gewone_bezorging_houdt_statusblok(self) -> None:
        response = self._detail(self._order(shipping_method=""))
        self.assertContains(response, 'name="new_status"')
        self.assertNotContains(response, "Status · ")
        self.assertIsNone(response.context["zending_blok"])

    def test_verzendregel_heeft_geen_aantal_knoppen(self) -> None:
        from orders.models import OrderLine
        from products.models import Product

        order = self._order()
        porto = Product.objects.create(tenant=self.tenant, name="Pakket", is_shipping_fee=True)
        brood = Product.objects.create(tenant=self.tenant, name="Brood")
        OrderLine.objects.create(order=order, product=porto, quantity=1, unit_price=Decimal("7"))
        OrderLine.objects.create(order=order, product=brood, quantity=2, unit_price=Decimal("3"))
        response = self._detail(order)
        self.assertContains(response, '"isShippingFee": true')
        self.assertContains(response, '"isShippingFee": false')
        self.assertContains(response, 'x-show="!line.isShippingFee"')

    def test_andere_status_biedt_bij_post_geen_klaar_voor_verzending(self) -> None:
        response = self._detail(self._order())
        self.assertNotIn("ready_shipping", response.context["statuses"])
        self.assertNotIn("ready_pickup", response.context["statuses"])
        gewoon = self._detail(self._order(shipping_method=""))
        self.assertIn("ready_shipping", gewoon.context["statuses"])

    def test_zonder_koppeling_verzonden_melden_en_pakbon_printen(self) -> None:
        order = self._order(ingepakt_op=timezone.now())
        response = self._detail(order)
        self.assertContains(response, "Zonder koppeling maak je het label zelf bij PostNL")
        self.assertContains(response, reverse("orders:verzend_verzonden"))
        self.assertNotContains(response, 'value="label_maken"')
        self.assertContains(response, "Pakbon printen")

    def test_zonder_koppeling_onderweg_bezorgd_melden(self) -> None:
        response = self._detail(self._order(status="ready_shipping", ingepakt_op=timezone.now()))
        self.assertContains(response, "Bezorgd melden")
        self.assertContains(response, 'value="bezorgd"')

    def test_detail_houdt_status_tegen_bij_niet_opgeslagen_regels(self) -> None:
        """Chip en verzendacties: eerst regels opslaan (koude blik 14 okt, zelfde wachter als afhalen)."""
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        html = self._detail(self._order()).content.decode()
        # Chip "Ingepakt melden": wachter vóór de bevestigvraag, geen losse onsubmit.
        self.assertIn(
            "@submit=\"blockIfUnsaved($event) || confirm('Bestelling als ingepakt melden?", html
        )
        self.assertIn('|| $event.preventDefault()"', html)
        self.assertNotIn("onsubmit=", html)
        # Overige verzendacties (label maken) krijgen dezelfde wachter.
        self.assertIn('@submit="blockIfUnsaved($event)"', html)

    def test_snelweergave_zonder_regelwachter(self) -> None:
        """De snelweergave heeft geen orderregels om op te slaan en geen orderDetail-scope."""
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        order = self._order()
        response = self.client.get(reverse("orders:order_quickview", args=[order.pk]))
        self.assertNotContains(response, "blockIfUnsaved")
        self.assertContains(response, "onsubmit=\"return confirm('Bestelling als ingepakt melden?")
