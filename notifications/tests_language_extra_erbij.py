"""Mail "eenmalig iets extra's bij je vaste bestelling" in de mailtaal (78T010)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.utils import translation

from core.models.audit_log import ActorType
from notifications.email_queue._renderers_recurring import render_recurring_extra_added
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture
from products.models import Product, ProductPrice
from recurring_orders.services.extra_lines import add_extra_line


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class ExtraErbijLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        schedule.is_active = True
        schedule.awaiting_confirmation = False
        schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        product = Product.objects.create(
            tenant=self.tenant,
            name="Krenten <b>bol</b>",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("2.50")
        )
        self.extra = add_extra_line(
            schedule, product, 2, actor_user=None, actor_type=ActorType.CUSTOMER
        )

    def mail(self, taal: str | None) -> tuple[str, str]:
        ids = {"extra_id": self.extra.pk}
        if taal is None:
            subject, html, _plain, _van = render_recurring_extra_added(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_extra_added(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling: één keer iets extra's")
        for zin in (
            "2x Krenten &lt;b&gt;bol&lt;/b&gt; gaat mee op zondag 17 mei 2026",
            "Eenmalig toegevoegd",
            "Dit verandert er, en alleen voor zondag 17 mei 2026: 2x Krenten &lt;b&gt;bol&lt;/b&gt;"
            " erbij, &euro; 5,46 extra.",
            "Verder blijft je vaste bestelling precies zoals hij was: Elke zondag bij Winkel.",
            "Weghalen kan tot de bestelling gemaakt wordt, via je account.",
            "Bekijk je vaste bestelling",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en")
        self.assertEqual(subject, "Your recurring order: something extra, just once")
        for zin in (
            "This is what changes, only for Sunday 17 May 2026: 2x Krenten &lt;b&gt;bol&lt;/b&gt;"
            " added, €5.46 extra.",
            "Otherwise your recurring order stays exactly as it was: every Sunday at Winkel.",
            "View your recurring order",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        _subject, tekst = self.mail("de")
        self.assertIn("Das ändert sich, nur für Sonntag, 17. Mai 2026:", tekst)
        self.assertIn("dazu, 5,46 € extra.", tekst)
        _subject, tekst = self.mail("fr")
        self.assertIn("reste exactement la même : chaque dimanche à Winkel.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling: één keer iets extra's")
        self.assertIn("zondag 17 mei 2026", tekst)
        self.assertNotIn("Sonntag", tekst)
