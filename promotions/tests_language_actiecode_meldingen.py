"""Servermeldingen van de actiecode in de taal van het request (COMMIT_49T020)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.test import override_settings
from django.utils import timezone, translation
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product, ProductPrice
from promotions.models import PromoCode
from promotions.services.checkout import PROMO_NO_RECURRING, promo_input_errors
from promotions.services.quote import PROMO_UNKNOWN, build_promo_quote
from promotions.services.redemption import PROMO_PICKUP_ONLY, PromoError


@override_settings(ALLOWED_HOSTS=["*"])
class ActiecodeMeldingenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["language_pack", "promo_codes_enabled"])
        self.reward = Product.objects.create(
            tenant=self.tenant,
            name="Tarwebloem",
            variant_name="5 kg",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.reward, category=self.price_category, price=Decimal("12.16")
        )
        PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAAN5",
            reward_product=self.reward,
            min_amount_incl=Decimal("1050.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def boodschap(self, taal: str, subtotaal: str) -> str:
        with translation.override(taal):
            return build_promo_quote(
                tenant=self.tenant,
                code="GRAAN5",
                subtotal_incl=Decimal(subtotaal),
                price_category=self.price_category,
            ).message

    def test_threshold_sentence_and_amounts_follow_the_language(self) -> None:
        verwacht = {
            "nl": "Nog € 11,60 tot je gratis Tarwebloem (5 kg). Vanaf € 1050 krijg je hem cadeau.",
            "en": "€11.60 more for your free Tarwebloem (5 kg). "
            "Spend €1,050 or more and it’s yours as a gift.",
            "de": "Noch 11,60\u00a0€, dann bekommst du Tarwebloem (5 kg) gratis. "
            "Ab 1.050\u00a0€ gibt es das Geschenk dazu.",
            "fr": "Encore 11,60\u00a0€ pour recevoir Tarwebloem (5 kg) en cadeau. "
            "Le cadeau est offert dès 1\u00a0050\u00a0€ d’achat.",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                self.assertEqual(self.boodschap(taal, "1038.40"), tekst)
        self.assertEqual(self.boodschap("en", "1050.00"), "GRAAN5 applied: Tarwebloem (5 kg) free")
        self.assertEqual(
            self.boodschap("nl", "1050.00"), "GRAAN5 toegepast: Tarwebloem (5 kg) cadeau"
        )

    def test_refusals_translate_at_the_moment_of_refusing(self) -> None:
        with translation.override("de"):
            self.assertEqual(
                PromoError(PROMO_PICKUP_ONLY).message, "Diese Aktion gilt nur bei Abholung."
            )
            self.assertEqual(
                promo_input_errors("GRAAN5", has_gift=False, recurring=True),
                {"promo_code": "Ein Aktionscode gilt nicht für eine wiederkehrende Bestellung."},
            )
        with translation.override("nl"):
            self.assertEqual(PromoError(PROMO_PICKUP_ONLY).message, PROMO_PICKUP_ONLY)
            self.assertEqual(
                promo_input_errors("GRAAN5", has_gift=False, recurring=True),
                {"promo_code": PROMO_NO_RECURRING},
            )

    def test_quote_api_answers_in_the_visitor_language(self) -> None:
        api = APIClient(HTTP_HOST=self.TENANT_DOMAIN)
        api.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        body = api.post("/api/promo/quote/", {"code": "ONBEKEND", "lines": []}, format="json")
        self.assertEqual(
            body.json()["message"], "Nous ne reconnaissons pas ce code ou il a expiré."
        )
        api.cookies[settings.LANGUAGE_COOKIE_NAME] = "nl"
        body = api.post("/api/promo/quote/", {"code": "ONBEKEND", "lines": []}, format="json")
        self.assertEqual(body.json()["message"], PROMO_UNKNOWN)
