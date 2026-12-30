"""Tekstversie van mails: entiteiten één keer gedecodeerd, geen kop of CSS (COMMIT_74C002)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications import services
from notifications.services import html_to_plain_text
from orders.models import Order

KOP = (
    "<html><head><title>Votre paiement n&#x27;a pas abouti</title>"
    "<!--[if mso]><style>td{font-family:Arial;}</style><![endif]-->"
    "<style>@media only screen { .x { width: 100% !important; } }</style></head>"
)


class TekstversieEenheidTests(SimpleTestCase):
    def test_entiteiten_worden_gedecodeerd(self) -> None:
        tekst = html_to_plain_text(
            "<p>Bonjour, votre paiement n&#x27;a pas abouti &middot; &quot;Pain&quot;"
            " &#128522; &euro;&nbsp;4,50</p>"
        )
        self.assertEqual(
            tekst, 'Bonjour, votre paiement n\'a pas abouti · "Pain" \U0001f60a € 4,50'
        )

    def test_kop_titel_css_en_commentaar_vallen_weg(self) -> None:
        tekst = html_to_plain_text(KOP + "<body><!-- kaart --><p>Inhoud</p></body></html>")
        self.assertEqual(tekst, "Inhoud")

    def test_onzichtbare_opvultekens_van_de_preheader_vallen_weg(self) -> None:
        tekst = html_to_plain_text(
            '<div style="display:none">Kort &zwnj;&nbsp;&zwnj;&nbsp;</div><p>Zin</p>'
        )
        self.assertNotIn("‌", tekst)
        self.assertNotIn("&zwnj;", tekst)
        self.assertEqual(tekst.split(), ["Kort", "Zin"])

    def test_ge_escapete_html_blijft_tekst_en_wordt_niet_dubbel_gedecodeerd(self) -> None:
        tekst = html_to_plain_text("<p>Anna &lt;b&gt;de Vries&lt;/b&gt; &amp;lt;x&amp;gt;</p>")
        self.assertEqual(tekst, "Anna <b>de Vries</b> &lt;x&gt;")

    def test_knop_houdt_zijn_adres(self) -> None:
        tekst = html_to_plain_text(
            '<a href="https://shop.test/x/" data-plain-link>Payer à nouveau</a>'
        )
        self.assertEqual(tekst, "Payer à nouveau: https://shop.test/x/")

    def test_gewone_link_houdt_zijn_adres(self) -> None:
        tekst = html_to_plain_text(
            '<p>Besteld bij <a href="https://shop.test/" style="color:#333">Bakkerij</a>.</p>'
        )
        self.assertEqual(tekst, "Besteld bij Bakkerij (https://shop.test/).")

    def test_link_met_het_adres_als_tekst_staat_er_een_keer(self) -> None:
        tekst = html_to_plain_text('<a href="https://shop.test/">https://shop.test</a>')
        self.assertEqual(tekst, "https://shop.test/")

    def test_link_zonder_tekst_valt_weg(self) -> None:
        tekst = html_to_plain_text(
            '<a href="https://shop.test/"><img src="logo.png" alt=""></a>Zin'
        )
        self.assertEqual(tekst, "Zin")


@override_settings(MAIL_CONTEXT_EMISSION=True)
class TekstversieVerzondenMailTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "'t Hoekje"
        self.tenant.save(update_fields=["name"])
        self.customer.email = "anna@example.com"
        self.customer.save()

    def tekstversie(self, taal: str) -> tuple[str, str]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="pending",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            language=taal,
        )
        mail.outbox = []
        self.assertTrue(services.send_payment_failed(order, retry_url="https://x.test/betaal"))
        bericht = mail.outbox[0]
        return str(bericht.subject), str(bericht.body)

    def test_franse_mail_en_bakkerijnaam_met_apostrof(self) -> None:
        subject, body = self.tekstversie("fr")
        self.assertIn("n'a pas abouti", subject)
        self.assertIn("'t Hoekje", body)
        for rest in ("&#x27;", "&#39;", "&quot;", "&zwnj;", "@media", "{", subject):
            self.assertNotIn(rest, body)

    def test_nederlandse_tekstversie_houdt_haar_zinnen(self) -> None:
        _subject, body = self.tekstversie("nl")
        self.assertIn("De betaling voor je bestelling bij 't Hoekje is helaas niet gelukt.", body)
        self.assertIn("Opnieuw betalen: https://x.test/betaal", body)
        self.assertNotIn("&#x27;", body)
