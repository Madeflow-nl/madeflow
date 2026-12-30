"""Klanttaken in vier talen als één keten per taal (COMMIT_90).

Bouwt voort op de bestelproef van C89 (`JourneyBase`): per taal loopt een gast door
catalogus, actiecode, een geweigerde en een geslaagde checkout, een herhaalde poging, de
bevestigingspagina, de bevestigingsmail (html en tekst), de factuur-pdf, betalen na een
mislukte betaling en een onbekende pagina. Dezelfde klant logt in en ziet Mijn bestellingen
en de wijzigpagina in zijn eigen taal (een order van een andere tenant geeft 404), en
herroept de order als postpakket (eerst met een verkeerd adres). Verwachte teksten komen uit
de catalogus van die taal (`gettext`), zodat de test de keten toetst en niet de woordkeus.
Op PostgreSQL: twee gelijktijdige checkouts met één sleutel in NL en FR geven één order.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection, connections
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone, translation
from django.utils.translation import gettext
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.middleware import TenantRoutingMiddleware
from core.models import Tenant
from core.translation_content import object_source_hash
from orders.models import Order, PickupLocation
from orders.services.herroeping import NIET_GEVONDEN
from products.models import PriceCategory, Product, ProductPrice, ProductTranslation, VatCategory
from promotions.services.quote import PROMO_UNKNOWN
from shop.tests_language_journey import HOST, JourneyBase

TALEN = ("nl", "en", "de", "fr")
UITLEG = {
    "nl": "Speltbrood met desem.",
    "en": "Spelt bread made with sourdough.",
    "de": "Dinkelbrot mit Sauerteig.",
    "fr": "Pain d'épeautre au levain.",
}
FACTUUR = {"nl": "Factuur", "en": "Invoice", "de": "Rechnung", "fr": "Facture"}
TOTAAL = {"nl": "9,00", "en": "9.00", "de": "9,00", "fr": "9,00"}


def _plat(html: str) -> str:
    return " ".join(html.split())


def vertaal(taal: str, msgid: str, **waarden: str) -> str:
    with translation.override(taal):
        tekst = gettext(msgid)
    return tekst % waarden if waarden else tekst


class LanguageJourneysTests(JourneyBase):
    def setUp(self) -> None:
        super().setUp()
        bron = object_source_hash(self.product, "product", "short_description")
        for taal in ("de", "fr"):
            ProductTranslation.objects.create(
                tenant=self.tenant,
                product=self.product,
                field="short_description",
                language=taal,
                text=UITLEG[taal],
                translation_version=1,
                source_hash=bron,
            )

    def page(self, client: Client, path: str, status: int = 200) -> str:
        response = client.get(path, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, status, path)
        return _plat(response.content.decode())

    def browser(self, taal: str) -> Client:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return client

    def guest(self, taal: str) -> dict[str, Any]:
        """Gastketen in `taal`: van actiecode tot herstelpagina, op één order."""
        api = self.client_in(taal)
        promo = api.post(
            "/api/promo/quote/", {"code": "BESTAATNIET", "lines": []}, format="json", HTTP_HOST=HOST
        )
        seen = self.walk(taal)
        order: Order = seen["order"]
        browser = self.browser(taal)
        bevestiging = self.page(browser, f"/bevestiging/{order.tracking_token}/")
        # Herstel: dezelfde order als onbetaald, zoals na een afgebroken betaling.
        Order.objects.filter(pk=order.pk).update(status="failed")
        herstel = self.page(browser, f"/betaling/mislukt/{order.tracking_token}/")
        Order.objects.filter(pk=order.pk).update(status=order.status)
        account = self.account(order, taal)
        mail = seen["mail"]
        return {
            **seen,
            **account,
            **self.withdraw(order, taal),
            "promo": promo.json()["message"],
            "bevestiging": bevestiging,
            "herstel": herstel,
            "onbekend_token": self.page(browser, "/bevestiging/onbekend/", status=404),
            "onbekende_pagina": self.page(browser, "/bestaat-echt-niet/", status=404),
            "mail_html": next(body for body, soort in mail.alternatives if soort == "text/html"),
            "mail_tekst": mail.body,
        }

    def withdraw(self, order: Order, taal: str) -> dict[str, Any]:
        """Retour: dezelfde order als postpakket herroepen; eerst een verkeerd adres."""
        Order.objects.filter(pk=order.pk).update(
            fulfilment_type="delivery", shipping_method="pakket", status="processing"
        )
        api = self.client_in(taal)

        def zoek(email: str) -> Any:
            gegevens = {"naam": "Gast Klant", "email": email, "bestelnummer": order.order_number}
            return api.post(
                "/api/herroepen/opzoeken/",
                {**gegevens, "turnstile_token": "test"},
                format="json",
                HTTP_HOST=HOST,
            )

        fout = zoek("ander@example.com")
        gevonden = zoek("gast@example.com")
        self.assertEqual(gevonden.status_code, 200, gevonden.content)
        with patch("notifications.email_queue.enqueue.send_email_task"):
            klaar = api.post(
                "/api/herroepen/bevestigen/",
                {"sleutel": gevonden.json()["sleutel"], "hele_bestelling": True},
                format="json",
                HTTP_HOST=HOST,
            )
        self.assertEqual(klaar.status_code, 201, klaar.content)
        return {"herroep_fout": (fout.status_code, fout.json()["error"]), "herroep": klaar.json()}

    def account(self, order: Order, taal: str) -> dict[str, str]:
        """Dezelfde klant met een account: Mijn bestellingen en de wijzigpagina."""
        customer = order.customer
        customer.language_preference = taal
        customer.save(update_fields=["language_preference"])
        account = CustomerAccount.objects.filter(customer=customer).first()
        if account is None:
            user = User.objects.create_user(username=customer.email, password="Zeer-Geheim-2026")
            account = CustomerAccount.objects.create(
                user=user, customer=customer, tenant=self.tenant
            )
        client = Client()
        client.force_login(account.user)
        return {
            "bestellingen": self.page(client, "/account/bestellingen/"),
            "wijzig": self.page(client, f"/account/bestellingen/{order.pk}/wijzig/"),
            "elders": self.page(client, f"/account/bestellingen/{self.elders.pk}/wijzig/", 404),
        }

    def test_every_customer_task_follows_the_language_of_the_customer(self) -> None:
        self.elders = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="pending",
            order_date=timezone.now(),
            total=0,
        )
        gezien = {taal: self.guest(taal) for taal in TALEN}
        for taal, seen in gezien.items():
            order: Order = seen["order"]
            with self.subTest(taal=taal, taak="gast, bestellen en betalen"):
                self.assertEqual(seen["uitleg"], UITLEG[taal])
                self.assertEqual(seen["promo"], vertaal(taal, PROMO_UNKNOWN))
                self.assertEqual(order.language, taal)
                self.assertEqual(seen["orders_met_sleutel"], 1)
                self.assertIn(f'<html lang="{taal}"', seen["bevestiging"])
                kop = vertaal(taal, "Bestelling bevestigd - %(winkel)s", winkel=self.tenant.name)
                self.assertIn(kop, seen["bevestiging"])
            with self.subTest(taal=taal, taak="mail en factuur"):
                self.assertEqual(seen["mail"].to, ["gast@example.com"])
                for body in (seen["mail_tekst"], seen["mail_html"]):
                    self.assertIn(vertaal(taal, "Je bestelling is gelukt!"), body)
                    self.assertIn(order.order_number, body)
                self.assertEqual(seen["factuur"].language, taal)
                self.assertIn(FACTUUR[taal], seen["pdf"])
                self.assertIn(TOTAAL[taal], seen["pdf"])
            with self.subTest(taal=taal, taak="retour en herstel"):
                self.assertEqual(seen["herroep_fout"], (400, vertaal(taal, NIET_GEVONDEN)))
                self.assertIn(
                    vertaal(taal, "Bestelling herroepen"),
                    self.page(self.browser(taal), "/herroepen/"),
                )
                self.assertIn(vertaal(taal, "Bestelling afronden"), seen["herstel"])
                niet_gevonden = vertaal(
                    taal, "Bestelling niet gevonden | %(bakkerij)s", bakkerij=self.tenant.name
                )
                self.assertIn(niet_gevonden, seen["onbekend_token"])
                self.assertIn(
                    vertaal(taal, "Oeps, deze pagina bestaat niet"), seen["onbekende_pagina"]
                )
            with self.subTest(taal=taal, taak="account en wijziging"):
                self.assertIn(f'<html lang="{taal}"', seen["bestellingen"])
                self.assertIn(vertaal(taal, "Mijn bestellingen"), seen["bestellingen"])
                wijzig = vertaal(
                    taal, "Bestelling wijzigen - %(bakkerij)s", bakkerij=self.tenant.name
                )
                self.assertIn(wijzig, seen["wijzig"])
        # Elke vreemde taal toont echt iets anders dan NL, en bedragen blijven gelijk.
        for taal in TALEN[1:]:
            with self.subTest(taal=taal, taak="niet stil NL"):
                seen, nl = gezien[taal], gezien["nl"]
                self.assertNotEqual(seen["promo"], nl["promo"])
                self.assertNotEqual(seen["mail"].subject, nl["mail"].subject)
                self.assertNotEqual(seen["herroep_fout"], nl["herroep_fout"])
                self.assertNotEqual(seen["herroep"]["ontvangen_op"], nl["herroep"]["ontvangen_op"])
                self.assertNotEqual(seen["fout"], nl["fout"])
                self.assertEqual(seen["regel"], nl["regel"])
                self.assertEqual(seen["factuur"].total_incl_vat, nl["factuur"].total_incl_vat)


@skipUnless(connection.vendor == "postgresql", "Echte PostgreSQL-transacties vereist")
@override_settings(TURNSTILE_ENABLED=False, ALLOWED_HOSTS=["*"])
class LanguageCheckoutRaceTests(TransactionTestCase):
    """Twee gelijktijdige checkouts met één sleutel in NL en FR: één order, één taal."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantRoutingMiddleware.invalidate_cache()
        tenant = Tenant.objects.create(
            name="Raceproef",
            slug="raceproef",
            domain=HOST,
            domain_verified=True,
            language_pack="nl_en_de_fr",
        )
        PriceCategory.objects.create(
            tenant=tenant,
            name="Retail",
            slug="retail",
            is_default=True,
            display_incl_vat=True,
            allowed_payment_methods=["cod"],
        )
        self.product = Product.objects.create(
            tenant=tenant,
            name="Speltbrood",
            is_active=True,
            vat_category=VatCategory.objects.create(
                tenant=tenant, name="Laag", slug="laag", rate=Decimal("0.09")
            ),
        )
        ProductPrice.objects.create(
            product=self.product,
            category=PriceCategory.objects.get(tenant=tenant),
            price=Decimal("4.13"),
        )
        self.location = PickupLocation.objects.create(
            tenant=tenant, name="Winkel", address="Dorpsstraat 1", is_active=True
        )

    def test_simultaneous_retry_in_another_language_makes_one_order(self) -> None:
        key = str(uuid.uuid4())
        start = Barrier(2)
        data = {
            "customer_name": "Gast Klant",
            "customer_email": "gast@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "pickup_location_id": self.location.pk,
            "idempotency_key": key,
        }

        def post(taal: str) -> tuple[int, str]:
            try:
                client = APIClient()
                client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
                start.wait(timeout=5)
                response = client.post("/api/orders/", data, format="json", HTTP_HOST=HOST)
                return response.status_code, response.json().get("order_number", "")
            finally:
                connections.close_all()

        with (
            patch("notifications.email_queue.enqueue.send_email_task"),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            uitkomst = list(workers.map(post, ("nl", "fr")))
        order = Order.objects.get(idempotency_key=key)
        self.assertEqual(sorted(code for code, _ in uitkomst), [200, 201], uitkomst)
        self.assertEqual({nummer for _, nummer in uitkomst}, {order.order_number})
        self.assertIn(order.language, ("nl", "fr"))
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)
