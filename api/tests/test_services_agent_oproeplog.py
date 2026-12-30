"""Het oproeplog leesbaar voor de eigenaar: filters, bestelnummers, tenant en querybudget."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from api.forms import AgentLogFilterForm
from api.models import AgentCallLog, AgentScope, AgentVoorstel
from api.services import agent_oproeplog
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory

URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})


class AgentOproeplogLezenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.token = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude op Mac",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value, AgentScope.BESTELLINGEN_REGELS.value],
            dagen=30,
        ).token
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0"),
        )

    def _log(
        self,
        tool: str,
        status: int = 200,
        ids: list[int] | None = None,
        *,
        tenant: Tenant | None = None,
        zonder_sleutel: bool = False,
        tijd: datetime | None = None,
    ) -> None:
        AgentCallLog.objects.create(
            tenant=tenant or self.tenant,
            token=None if zonder_sleutel else self.token,
            tool=tool,
            status_code=status,
            duur_ms=12,
            ids=ids or [],
            ip="203.0.113.5",
            tijd=tijd or timezone.now(),
        )

    def _filters(self, **params: str) -> agent_oproeplog.Filters:
        q = QueryDict(mutable=True)
        q.update(params)
        return agent_oproeplog.lees_filters(AgentLogFilterForm(q).bruikbaar(), self.tenant)

    def test_bestelling_lezen_toont_het_bestelnummer(self) -> None:
        self._log("bestelling_lezen", ids=[self.order.pk])
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters())
        self.assertEqual(regels[0].actie, "Bestelling bekeken")
        self.assertEqual(
            regels[0].bestellingen, [{"id": self.order.pk, "nummer": self.order.order_number}]
        )
        self.assertEqual(regels[0].sleutel, "Claude op Mac")

    def test_voorstel_id_wordt_vertaald_naar_de_bestelling(self) -> None:
        voorstel = AgentVoorstel.objects.create(
            tenant=self.tenant,
            token=self.token,
            order=self.order,
            soort=AgentVoorstel.Soort.REGEL_TOEVOEGEN,
            wijziging={"product_id": 1, "aantal": 1},
            versie="x",
            verloopt_op=timezone.now() + timedelta(minutes=10),
        )
        self._log("voorstel_uitvoeren", ids=[voorstel.pk])
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters())
        self.assertEqual(regels[0].bestellingen[0]["nummer"], self.order.order_number)

    def test_foute_sleutel_heet_onbekende_sleutel_en_sleutel_geweigerd(self) -> None:
        self._log("ping", status=401, zonder_sleutel=True)
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters())
        self.assertEqual(regels[0].sleutel, "Onbekende sleutel")
        self.assertEqual(regels[0].uitkomst_label, "Sleutel geweigerd")

    def test_filters_op_actie_uitkomst_en_datum(self) -> None:
        self._log("ping")
        self._log("bestellingen_zoeken", status=400)
        self._log("ping", tijd=timezone.now() - timedelta(days=3))
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters(actie="ping"))
        self.assertEqual(len(regels), 2)
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters(uitkomst="geweigerd"))
        self.assertEqual([r.actie for r in regels], ["Bestellingen gezocht"])
        vandaag = timezone.localdate().isoformat()
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters(van=vandaag))
        self.assertEqual(len(regels), 2)

    def test_uitkomst_in_bakkerstaal(self) -> None:
        self.assertEqual(agent_oproeplog.uitkomst_van(200), "gelukt")
        self.assertEqual(agent_oproeplog.uitkomst_van(201), "gelukt")
        self.assertEqual(agent_oproeplog.uitkomst_van(401), "sleutel")
        self.assertEqual(agent_oproeplog.uitkomst_van(409), "geweigerd")
        self.assertEqual(agent_oproeplog.uitkomst_van(500), "fout")

    def test_onzin_in_de_filters_wordt_genegeerd(self) -> None:
        f = self._filters(sleutel="999999", actie="rm -rf", uitkomst="x", van="gisteren")
        self.assertEqual(f, agent_oproeplog.Filters())

    def test_ander_tenant_ziet_niets_en_vreemde_bestelling_wordt_geen_link(self) -> None:
        ander = Tenant.objects.create(
            name="Andere bakker", slug="andere-bakker", domain="ander.test"
        )
        categorie = PriceCategory.objects.create(tenant=ander, name="Retail", slug="retail")
        klant = Customer.objects.create(
            tenant=ander, name="Vreemde klant", email="v@ander.test", price_category=categorie
        )
        vreemd = Order.objects.create(
            tenant=ander,
            customer=klant,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        self._log("bestelling_lezen", ids=[vreemd.pk])
        self._log("ping", tenant=ander, zonder_sleutel=True)
        _, regels = agent_oproeplog.pagina(self.tenant, self._filters())
        self.assertEqual(len(regels), 1)
        self.assertEqual(regels[0].bestellingen, [])
        _, anders = agent_oproeplog.pagina(ander, agent_oproeplog.Filters())
        self.assertEqual(len(anders), 1)

    def test_vast_aantal_queries_per_pagina(self) -> None:
        for _ in range(30):
            self._log("bestelling_lezen", ids=[self.order.pk])
        with self.assertNumQueries(3):  # telling, pagina, bestelnummers (geen voorstellen)
            agent_oproeplog.pagina(self.tenant, agent_oproeplog.Filters())

    def test_samenvatting_telt_de_laatste_week(self) -> None:
        self._log("ping")
        self._log("ping", status=403)
        self._log("ping", tijd=timezone.now() - timedelta(days=8))
        week = agent_oproeplog.samenvatting_per_sleutel(self.tenant, [self.token.pk])
        self.assertEqual(week[self.token.pk], {"aanroepen": 2, "geweigerd": 1})

    def test_logpagina_in_de_backoffice(self) -> None:
        self._log("bestelling_lezen", ids=[self.order.pk])
        resp = self.client.get(URL + "?agent_log=1")
        self.assertContains(resp, "Wat deden de AI-assistenten")
        self.assertContains(resp, str(self.order.order_number))
        self.assertContains(resp, reverse("orders:detail", args=[self.order.pk]))

    def test_kaart_toont_weektelling_en_link(self) -> None:
        self._log("ping")
        resp = self.client.get(URL)
        self.assertContains(resp, "Afgelopen 7 dagen: 1 aanroep")
        self.assertContains(resp, f"?agent_log=1&amp;sleutel={self.token.pk}")

    def test_medewerker_zonder_ownerrol_ziet_de_logpagina_niet(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_BAKER
        )
        resp = self.client.get(URL + "?agent_log=1")
        self.assertNotContains(resp, "Wat deden de AI-assistenten", status_code=resp.status_code)
