"""Actiecodeveld en cadeaumeldingen bij het plaatsen in vier talen (tekstbatch 49T019).

De browsermeldingen van de actiecode borgt `tests-browser/unit/checkout-promo-talen.spec.js`.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone, translation

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from gifts.services.checkout import (
    GIFT_REPLAY_MISMATCH,
    gift_replay_refusal,
    prepare_webshop_gift,
)
from gifts.services.quote import GiftCredential
from gifts.tests_services_quote import make_gift_setup
from orders.models import Order, PickupLocation
from orders.services.webshop_checkout import CheckoutValidationError
from products.models import Product, ProductPrice

VELD = {
    "nl": (
        'aria-label="Actiecode"',
        ">Toepassen</button>",
        "'Je actiecode wordt gecontroleerd...'",
    ),
    "en": (
        'aria-label="Promo code"',
        '">Promo code</label>',
        ">Apply</button>",
        ">Remove code</button>",
        ", free gift</span>",
        "'Checking your promo code...'",
    ),
    "de": ('">Aktionscode</label>', ">Code entfernen</button>", ", Geschenk</span>"),
    "fr": (
        '">Code promo</label>',
        ">Retirer le code</button>",
        "Vérification de votre code promo...",
    ),
}


class ActiecodeCadeauLanguageTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def veld(self, language: str) -> str:
        with translation.override(language):
            html = render_to_string("webshop/checkout/_promo.html", {"scope": "pay"})
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", " ".join(html.split())))

    def test_actiecodeveld_volgt_de_paginataal(self) -> None:
        for language, regels in VELD.items():
            with self.subTest(language=language):
                html = self.veld(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_cadeaumeldingen_volgen_de_actieve_taal_en_bron_blijft_nl(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        credential = GiftCredential(code=self.grant.code)
        with translation.override("de"):
            self.assertEqual(
                gift_replay_refusal(order, credential, recurring=False),
                (
                    "Diese Bestellung wurde bereits aufgegeben. Lade die Seite neu und versuche "
                    "es erneut.",
                    409,
                ),
            )
        with translation.override("nl"):
            self.assertEqual(
                gift_replay_refusal(order, credential, recurring=False), (GIFT_REPLAY_MISMATCH, 409)
            )
        extra = Product.objects.create(
            tenant=self.tenant, name="Bol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=extra, category=self.price_category, price=Decimal("1.00")
        )
        data = {
            "lines": [{"product_id": extra.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "",
            "pickup_date": timezone.localdate() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
            "gift_code": self.grant.code,
        }
        with (
            translation.override("fr"),
            self.assertRaisesMessage(
                CheckoutValidationError, "Choisissez comment payer le montant restant."
            ),
        ):
            prepare_webshop_gift(tenant=self.tenant, account=None, data=data)
