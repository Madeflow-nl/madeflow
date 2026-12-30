"""Keuze vaste bestelling in de checkout in de taal van de klant (tekstbatch 61T003)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import translation
from django.utils.safestring import SafeString

from accounts.models import CustomerAccount
from core.templatetags.core_tags import strong_delen
from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from recurring_orders.services.explain import RecurringExplain

LOGIN = "CheckoutRecurring.loginUrl(selectedDate, selectedLocationId, recurring.frequency)"
VERWACHT = {
    "nl": (
        'id="checkout-recurring-question"> Eenmalig of vaste bestelling? </p>',
        f'Heb je al een account? <a :href="{LOGIN}">Log in</a>, dan staat alles meteen goed.',
        'option-title">Eenmalig</span>',
        'option-sub">Je vergeet nooit meer te bestellen met een vaste bestelling.</span>',
        '<label class="field-label">Ritme</label>',
        '<option value="biweekly">Om de week</option>',
        '<label class="field-label">Betalen</label>',
        "Dat is <strong x-text=\"'__BEDRAG__ per keer'.split('__BEDRAG__')",
    ),
    "en": (
        'id="checkout-recurring-question"> One-off or recurring order? </p>',
        f'Already have an account? <a :href="{LOGIN}">Log in</a> and everything is filled in',
        'option-sub">With a recurring order, you’ll never forget to order again.</span>',
        '<label class="field-label">Frequency</label>',
        '<label class="field-label">Payment</label>',
        "That’s <strong x-text=\"'__BEDRAG__ per order'.split('__BEDRAG__')",
    ),
    "de": (
        "Einmalig oder wiederkehrende Bestellung? </p>",
        f'Schon ein Konto? <a :href="{LOGIN}">Melde dich an</a>, dann ist gleich alles',
        '<label class="field-label">Häufigkeit</label>',
        '<option value="custom_interval">Alle X Tage</option>',
        "Das sind <strong x-text=\"'__BEDRAG__ pro Bestellung'.split('__BEDRAG__')",
    ),
    "fr": (
        "Commande unique ou récurrente ? </p>",
        'option-title">Une seule fois</span>',
        '<label class="field-label">Fréquence</label>',
        '<option value="monthly">Chaque mois</option>',
        "Cela fait <strong x-text=\"'__BEDRAG__ par commande'.split('__BEDRAG__')",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutVasteBestellingTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["language_pack", "fulfilment_mode"])
        self.klant = User.objects.create_user(
            username="vast@example.com", password="pw-Geheim-2026"
        )
        CustomerAccount.objects.create(
            user=self.klant,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", address="Straat 1")

    def html(self, language: str) -> str:
        self.customer.language_preference = language
        self.customer.save(update_fields=["language_preference"])
        client = Client()
        client.force_login(self.klant)
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_keuze_vaste_bestelling_in_vier_talen(self) -> None:
        for taal, teksten in VERWACHT.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertIn(".join(formatPrice(totalAmount))", html)

    def test_dynamisch_bedrag_excl_btw_als_hele_zin(self) -> None:
        explain = RecurringExplain(
            lines=[],
            ritme_label="",
            eerste_datum_tekst="",
            bedrag_tekst="",
            incl_vat=True,
            totaal=Decimal("0"),
        )
        verwacht = {
            "nl": "Dat is <strong x-text=\"'__BEDRAG__ per keer'",
            "en": "That’s <strong x-text=\"'__BEDRAG__ per order'",
            "de": "Das sind <strong x-text=\"'__BEDRAG__ pro Bestellung'",
            "fr": "Cela fait <strong x-text=\"'__BEDRAG__ par commande'",
        }
        achter = {"nl": "excl. btw.", "en": "excl. VAT.", "de": "zzgl. MwSt.", "fr": "HT."}
        for taal, begin in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string(
                    "shop/account/_recurring_explain.html",
                    {
                        "explain": explain,
                        "items_x_text": "x",
                        "amount_x_text": "prijs",
                        "amount_excl_vat": " excl. btw",
                    },
                )
                platte = " ".join(html.split())
                self.assertIn(begin, platte)
                self.assertIn(f'.join(prijs)"></strong> {achter[taal]}', platte)

    def test_strong_delen_splitst_alleen_een_heel_vet_deel(self) -> None:
        self.assertEqual(strong_delen("Dat is <strong>X</strong>."), ("Dat is ", "X", "."))
        self.assertEqual(strong_delen("Geen vet."), ("", "Geen vet.", ""))

    def test_kwaadaardige_vertaling_breekt_niet_uit_html_of_attribuut(self) -> None:
        zin = SafeString("<img src=x onerror=alert(1)> <strong>'); x('</strong><script>")
        html = Template(
            "{% load core_tags %}{% with d=zin|strong_delen %}{{ d.0 }}"
            "<strong x-text=\"'{{ d.1|escapejs }}'\"></strong>{{ d.2 }}{% endwith %}"
        ).render(Context({"zin": zin}))
        self.assertNotIn("<img", html)
        self.assertNotIn("<script>", html)
        self.assertIn("\\u0027)", html)

    def test_weekdagen_in_vier_talen_61t004(self) -> None:
        verwacht = {
            "nl": (
                "Vaste weekdagen</option>",
                "Weekdagen</label>",
                "['Ma','Di','Wo','Do','Vr','Za','Zo']",
            ),
            "en": ("Set days of the week</option>", "Days of the week</label>", "['Mo','Tu',"),
            "de": ("Feste Wochentage</option>", "Wochentage</label>", "['Mo','Di','Mi',"),
            "fr": (
                "Jours fixes de la semaine</option>",
                "Jours de la semaine</label>",
                "['Lu','Ma','Me','Je','Ve','Sa','Di']",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)
