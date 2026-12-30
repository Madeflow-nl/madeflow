"""FAQ-tip in klantmails uit de bestaande FAQ-vertalingen (tekstbatch 77T006)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from core.translation_content import object_source_hash
from notifications.context import get_random_faq_tip
from notifications.email_queue._renderers import render_order_confirmation
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, PickupLocation
from shop.models import FaqItem, FaqItemTranslation


def compact(html: str) -> str:
    return re.sub(r"\s*>\s*", ">", re.sub(r"\s*<\s*", "<", " ".join(html.split())))


class FaqTipLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        FaqItem.objects.filter(tenant=self.tenant).delete()
        self.faq = FaqItem.objects.create(
            tenant=self.tenant,
            question="Kan ik afhalen?",
            answer="Ja, op zaterdag.",
            is_active=True,
        )
        for veld, tekst in (("question", "Kann ich abholen?"), ("answer", "Ja, am Samstag.")):
            FaqItemTranslation.objects.create(
                tenant=self.tenant,
                faq_item=self.faq,
                field=veld,
                language="de",
                text=tekst,
                translation_version=1,
                source_hash=object_source_hash(self.faq, "faq", veld),
            )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
            pickup_date=date(2026, 6, 8),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
        )

    def render(self, taal: str) -> str:
        with presentatietaal(taal):
            html = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})[1]
        return compact(str(html))

    def test_vertaalde_tip_en_nl_ongewijzigd(self) -> None:
        duits = self.render("de")
        self.assertIn(">Kann ich abholen?</p>", duits)
        self.assertIn(">Ja, am Samstag.</p>", duits)
        self.assertNotIn("Kan ik afhalen?", duits)
        nl = self.render("nl")
        self.assertIn(">Kan ik afhalen?</p>", nl)
        self.assertNotIn('lang="nl">Kan ik', nl)

    def test_verouderde_of_ontbrekende_vertaling_valt_terug_op_nl_gemarkeerd(self) -> None:
        FaqItem.objects.filter(pk=self.faq.pk).update(answer="Ja, op zaterdag en zondag.")
        duits = self.render("de")
        self.assertIn(">Kann ich abholen?</p>", duits)
        self.assertIn('lang="nl">Ja, op zaterdag en zondag.</p>', duits)
        frans = self.render("fr")
        self.assertIn('lang="nl">Kan ik afhalen?</p>', frans)

    def test_taal_van_request_lekt_niet_en_nl_zonder_extra_query(self) -> None:
        with translation.override("de"):
            tip = get_random_faq_tip(self.tenant, self.order.pk)
        assert tip is not None
        self.assertEqual(tip["question"], "Kan ik afhalen?")
        with self.assertNumQueries(1), presentatietaal("nl"):
            get_random_faq_tip(self.tenant, self.order.pk)
        with self.assertNumQueries(2), presentatietaal("de"):
            tip = get_random_faq_tip(self.tenant, self.order.pk)
        assert tip is not None
        self.assertEqual(tip["answer"], "Ja, am Samstag.")
        self.assertEqual(FaqItem.objects.get(pk=self.faq.pk).question, "Kan ik afhalen?")
