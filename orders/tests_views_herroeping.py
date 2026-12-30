"""Orderdetail: kaart Herroeping en de POST om te verwerken (herroepingsknop COMMIT_09)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from orders.models import Herroeping, Order
from orders.tests_services_herroeping_verwerken import CANCEL, VerwerkenBasis


class VerwerkenViewTests(VerwerkenBasis):
    def _url(self, order_id: int | None = None, h_id: int | None = None) -> str:
        return reverse(
            "orders:herroeping_verwerken",
            args=[order_id or self.order.pk, h_id or self.h.pk],
        )

    def test_kaart_op_de_orderdetail(self) -> None:
        self._deel()
        resp = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertContains(resp, "Herroeping")
        self.assertContains(resp, "Haal 1x Deegschraper uit de bestelling en betaal € 6,50 terug.")
        self.assertContains(resp, 'value="verwerkt"')
        self.assertNotContains(resp, "Niet versturen en terugbetalen</button>")

    def test_kaart_onbetaald_zegt_niets_terug(self) -> None:
        self._deel()
        Order.objects.filter(pk=self.order.pk).update(payment_method="not_paid")
        resp = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertContains(resp, "Er is nog niets betaald, dus er hoeft niets terug.")

    def test_kaart_hele_bestelling_toont_annuleerknop(self) -> None:
        resp = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertContains(resp, 'value="annuleren_en_terugbetalen"')

    def test_post_verwerkt(self) -> None:
        self._deel()
        resp = self.client.post(self._url(), {"actie": "verwerkt"})
        self.assertRedirects(
            resp, reverse("orders:detail", args=[self.order.pk]), fetch_redirect_response=False
        )
        self.h.refresh_from_db()
        self.assertIsNotNone(self.h.verwerkt_op)

    def test_gemanipuleerde_annulering_bij_deel(self) -> None:
        self._deel()
        with patch(CANCEL) as cancel:
            self.client.post(self._url(), {"actie": "annuleren_en_terugbetalen"})
        cancel.assert_not_called()
        self.h.refresh_from_db()
        self.assertIsNone(self.h.verwerkt_op)

    def test_alleen_eigenaar(self) -> None:
        TenantStaff.objects.filter(pk=self.staff.pk).update(role=TenantStaff.ROLE_EMPLOYEE)
        resp = self.client.post(self._url(), {"actie": "verwerkt"})
        self.assertEqual(resp.status_code, 403)

    def test_vreemde_herroeping_404(self) -> None:
        ander = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("1"),
            fulfilment_type="delivery",
            shipping_method="pakket",
        )
        self.assertEqual(
            self.client.post(self._url(order_id=ander.pk), {"actie": "verwerkt"}).status_code, 404
        )
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_date=timezone.now(),
            total=Decimal("1"),
            fulfilment_type="delivery",
            shipping_method="pakket",
        )
        h2: Any = Herroeping.objects.create(
            tenant=self.other_tenant, order=vreemd, naam="X", email="x@x.nl", voor_verzending=True
        )
        self.assertEqual(
            self.client.post(
                self._url(order_id=vreemd.pk, h_id=h2.pk), {"actie": "verwerkt"}
            ).status_code,
            404,
        )


class KaartNaVerwerkenTests(VerwerkenBasis):
    def test_verwerkt_zin_zonder_spatie_voor_de_punt(self) -> None:
        from orders.services.herroeping_verwerken import ACTIE_VERWERKT, verwerk_herroeping

        self._deel()
        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        html = self.client.get(reverse("orders:detail", args=[self.order.pk])).content.decode()
        naam = self.user.first_name or self.user.username
        self.assertIn(f"door {naam}.", html)
        self.assertNotIn(f"door {naam} .", " ".join(html.split()))

    def test_detail_toont_geen_ingepakt_bij_open_herroeping(self) -> None:
        from integrations.services.zending_label import zending_blok

        blok = zending_blok(self.tenant, self.order)
        assert blok is not None
        self.assertNotIn("ingepakt", blok["stap"].acties)
        self.assertNotIn("label_maken", blok["stap"].acties)
