"""Getoonde producttekst controleren vóór de webshoporder ontstaat (COMMIT_49C001/49C002)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from core.translation_content import object_source_hash
from orders.models import Order, PickupLocation
from orders.services.checkout_content_version import ShownTextChanged, controleer_getoonde_tekst
from orders.services.line_text_snapshot import ShownVersion
from orders.services.order_create import OrderLineInput
from products.models import Product, ProductOption, ProductOptionTranslation, ProductPrice

HOST = "taalbakker.nl"


@override_settings(TURNSTILE_ENABLED=False, ALLOWED_HOSTS=["*"])
class CheckoutContentVersionTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.domain = HOST
        self.tenant.save(update_fields=["language_pack", "domain"])
        cache.clear()
        self.price_category.allowed_payment_methods = ["cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        self.option = ProductOption.objects.create(product=self.product, name="Gesneden")
        ProductOptionTranslation.objects.create(
            tenant=self.tenant,
            option=self.option,
            field="name",
            language="fr",
            text="Tranché",
            translation_version=2,
            source_hash=object_source_hash(self.option, "option", "name"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def pickup_date(self) -> date:
        return timezone.localdate() + timedelta(days=2)

    def post(self, shown: Any, key: str = "", option_id: int | None = None) -> Any:
        client = APIClient()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        line: dict[str, Any] = {
            "product_id": self.product.pk,
            "quantity": 1,
            "selected_option_ids": [option_id or self.option.pk],
        }
        if shown is not None:
            line["shown_options"] = shown
        payload = {
            "customer_name": "Gast Klant",
            "customer_email": "gast@example.com",
            "customer_phone": "0612345678",
            "lines": [line],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": self.pickup_date().isoformat(),
            "pickup_location_id": self.location.pk,
            "idempotency_key": key or str(uuid.uuid4()),
        }
        return client.post("/api/orders/", payload, format="json", HTTP_HOST=HOST)

    def shown(self, language: str = "fr", version: int | None = 2) -> list[dict[str, Any]]:
        return [{"option_id": self.option.pk, "language": language, "version": version}]

    def test_catalog_names_the_shown_language_and_version_per_option(self) -> None:
        client = APIClient()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        rows = client.get("/api/products/", HTTP_HOST=HOST).json()
        option = next(row for row in rows if row["id"] == self.product.pk)["options"][0]
        self.assertEqual(
            (option["name"], option["text_language"], option["text_version"]), ("Tranché", "fr", 2)
        )

    def test_matching_version_places_the_order(self) -> None:
        self.assertEqual(self.post(self.shown()).status_code, 201)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)

    def test_after_release_a_legacy_payload_with_options_asks_to_confirm_again(self) -> None:
        # COMMIT_49C002: na vrijgave geen onbewezen oud protocol meer.
        mail.outbox.clear()
        response = self.post(None)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"code": "shown_text_changed", "lines": [0]})
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
        self.assertEqual(mail.outbox, [])

    def test_nl_only_bakery_keeps_the_legacy_payload(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.assertEqual(self.post(None).status_code, 201)
        zonder_opties = OrderLineInput(product_id=self.product.pk)
        self.tenant.language_pack = "nl_en_de_fr"
        controleer_getoonde_tekst(tenant=self.tenant, language="fr", lines=[zonder_opties])

    def test_changed_source_refuses_without_order_payment_or_mail(self) -> None:
        ProductOption.objects.filter(pk=self.option.pk).update(name="Gesneden en verpakt")
        mail.outbox.clear()
        response = self.post(self.shown())
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {"code": "shown_text_changed", "lines": [0]})
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
        self.assertEqual(mail.outbox, [])
        # Na opnieuw tonen: NL-terugval zonder versie wordt wel geaccepteerd.
        self.assertEqual(self.post(self.shown("nl", None)).status_code, 201)

    def test_manipulated_version_language_or_foreign_option_is_refused(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Spelt", is_active=True)
        vreemd = ProductOption.objects.create(product=other, name="Heel")
        for shown, option_id in (
            (self.shown(version=99), None),
            (self.shown(language="en", version=2), None),
            ([{"option_id": vreemd.pk, "language": "nl", "version": None}], vreemd.pk),
        ):
            with self.subTest(shown=shown):
                response = self.post(shown, option_id=option_id)
                self.assertEqual(response.status_code, 409, response.content)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_shape_must_match_the_selected_options(self) -> None:
        dubbel = self.shown() + self.shown()
        for shown in (dubbel, [{"option_id": 999999, "language": "fr", "version": 2}]):
            with self.subTest(shown=shown):
                self.assertEqual(self.post(shown).status_code, 400)

    def test_replay_of_a_placed_order_returns_it_unchanged(self) -> None:
        key = str(uuid.uuid4())
        self.assertEqual(self.post(self.shown(), key=key).status_code, 201)
        ProductOption.objects.filter(pk=self.option.pk).update(name="Anders")
        replay = self.post(self.shown(), key=key)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)

    def test_service_names_every_changed_line_including_legacy_after_release(self) -> None:
        line = OrderLineInput(
            product_id=self.product.pk,
            selected_option_ids=[self.option.pk],
            shown_options={self.option.pk: ShownVersion("fr", 1)},
        )
        legacy = OrderLineInput(product_id=self.product.pk, selected_option_ids=[self.option.pk])
        with self.assertRaises(ShownTextChanged) as caught:
            controleer_getoonde_tekst(tenant=self.tenant, language="fr", lines=[legacy, line, line])
        self.assertEqual(caught.exception.lines, [0, 1, 2])
        ok = OrderLineInput(
            product_id=self.product.pk,
            selected_option_ids=[self.option.pk],
            shown_options={self.option.pk: ShownVersion("fr", 2)},
        )
        controleer_getoonde_tekst(tenant=self.tenant, language="fr", lines=[ok])
