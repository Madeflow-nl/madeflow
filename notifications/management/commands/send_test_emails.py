"""Management command to send all email templates to a test address."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.utils import timezone

from core.logging import get_logger

logger = get_logger(__name__)

TEST_LOGO_URL = ""

TEMPLATES = [
    "order_confirmation",
    "baker_notification",
    "payment_failed",
    "checkout_reminder",
    "payment_reminder",
    "order_cancelled",
    "baking_reminder",
    "ready_for_pickup",
    "review_google",
    "review_rating",
    "consumer_welcome",
    "order_reminder",
]


class Command(BaseCommand):
    help = "Send all email templates to a test address for visual validation."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("recipient", nargs="?", type=str, help="Email address to send tests to")
        parser.add_argument(
            "--only",
            type=str,
            help=f"Send only one template. Choices: {', '.join(TEMPLATES)}",
        )
        parser.add_argument(
            "--list",
            action="store_true",
            help="List available template names and exit.",
        )
        parser.add_argument(
            "--tenant-id",
            type=int,
            default=1,
            help="Tenant primary key (default: 1).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if options["list"]:
            self.stdout.write("Available templates:")
            for i, name in enumerate(TEMPLATES, 1):
                self.stdout.write(f"  {i:2d}. {name}")
            return

        self._tenant_id: int = options["tenant_id"]

        recipient: str | None = options["recipient"]
        if not recipient or "@" not in recipient:
            raise CommandError("Please provide a valid email address.")

        order = self._create_test_order()
        self._ensure_tenant_domain()

        only = options.get("only")
        if only:
            if only not in TEMPLATES:
                raise CommandError(f"Unknown template '{only}'. Use --list to see options.")
            templates = [only]
        else:
            templates = list(TEMPLATES)

        sent = 0
        for name in templates:
            method = getattr(self, f"_send_{name}", None)
            if not method:
                self.stdout.write(self.style.WARNING(f"  Skipped {name}: no handler"))
                continue
            ok = method(order, recipient, logo_url=TEST_LOGO_URL)
            if ok:
                sent += 1
                self.stdout.write(self.style.SUCCESS(f"  Sent {name}"))
            else:
                self.stdout.write(self.style.ERROR(f"  Failed {name}"))

        self.stdout.write(f"\nDone: {sent}/{len(templates)} emails sent to {recipient}")

    # ------------------------------------------------------------------
    # Test data
    # ------------------------------------------------------------------

    def _create_test_order(self) -> Any:
        """Create a real order with test data so templates can query relations."""
        from core.models import Tenant
        from customers.models import Customer
        from orders.models import Order, OrderLine, PickupLocation
        from products.models import Product

        tenant = Tenant.objects.get(pk=self._tenant_id)

        with transaction.atomic():
            # Use existing objects if available, otherwise create unsaved ones
            customer = Customer.objects.for_tenant(tenant).first()
            if not customer:
                customer = Customer(name="Test Klant", email="test@example.com")

            location = PickupLocation.objects.for_tenant(tenant).filter(is_active=True).first()
            if not location:
                location = PickupLocation(name="Testwinkel", type="shop")
            # Ensure address for pickup block
            if location.pk and not location.address:
                location.address = "Grotestraat 12, 6711 AW Ede"
                location.save(update_fields=["address"])

            # Create a real order so templates can query relations
            order = Order.objects.create(
                tenant=tenant,
                customer=customer if customer.pk else self._ensure_customer(tenant),
                pickup_location=location if location.pk else self._ensure_location(tenant),
                pickup_date=timezone.now().date(),
                status="completed",
                order_date=timezone.now(),
                total=Decimal("12.50"),
                fulfilment_type="pickup",
                payment_method="mollie",
                cancellation_reason="Helaas zijn we door onze voorraad heen.",
            )
            plain_token = order.set_tracking_token()
            order.save()

            # Store plain token for URL generation in templates
            order._test_plain_token = plain_token  # type: ignore[attr-defined]

            # Add order lines
            products = list(Product.objects.for_tenant(tenant).filter(is_active=True)[:3])
            if not products:
                products = [self._ensure_product(tenant)]

            for i, product in enumerate(products):
                OrderLine.objects.create(
                    order=order,
                    product=product,
                    quantity=i + 1,
                    unit_price=Decimal("2.50"),
                    total_price=Decimal("2.50") * (i + 1),
                    tax_rate=Decimal("0.0900"),
                )

        return order

    def _ensure_tenant_domain(self) -> None:
        """Ensure tenant has domain and contact info for email testing."""
        from core.models import Tenant

        tenant = Tenant.objects.first()
        if not tenant:
            return
        changed = []
        if not tenant.domain:
            tenant.domain = "koekenhuis.example"
            changed.append("domain")
        if not tenant.company_phone:
            tenant.company_phone = "020-1234567"
            changed.append("company_phone")
        if not tenant.notification_email:
            tenant.notification_email = "info@koekenhuis.example"
            changed.append("notification_email")
        if changed:
            tenant.save(update_fields=changed)
            self.stdout.write(self.style.WARNING(f"  Set tenant fields: {', '.join(changed)}"))

    def _ensure_customer(self, tenant: Any) -> Any:
        from customers.models import Customer

        return Customer.objects.create(tenant=tenant, name="Test Klant", email="test@example.com")

    def _ensure_location(self, tenant: Any) -> Any:
        from orders.models import PickupLocation

        return PickupLocation.objects.create(
            tenant=tenant, name="Testwinkel", type="shop", is_active=True
        )

    def _ensure_product(self, tenant: Any) -> Any:
        from products.models import Product

        return Product.objects.create(
            tenant=tenant, name="Testbrood", sku="TEST-001", is_active=True
        )

    # ------------------------------------------------------------------
    # Template senders
    # ------------------------------------------------------------------

    def _send_order_confirmation(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_order_confirmation_context
        from notifications.services import send_email

        ctx = build_order_confirmation_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/order_confirmed_pickup.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="order_confirmation",
            order_id=order.pk,
        )

    def _send_baker_notification(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_new_order_bakery_context
        from notifications.services import send_email

        # Baker email uses MadeFlow branding, no bakery logo override
        ctx = build_new_order_bakery_context(order)
        return send_email(
            "emails/baker_new_order.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="bakery_new_order",
            order_id=order.pk,
        )

    def _send_payment_failed(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_payment_failed_context
        from notifications.services import send_email

        ctx = build_payment_failed_context(order, retry_url="https://example.com/retry/")
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/payment_failed.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="payment_failed",
            order_id=order.pk,
        )

    def _send_checkout_reminder(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_checkout_reminder_context
        from notifications.services import send_email

        ctx = build_checkout_reminder_context(order, retry_url="https://example.com/retry/")
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/checkout_reminder.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="checkout_reminder",
            order_id=order.pk,
        )

    def _send_payment_reminder(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_payment_reminder_context
        from notifications.services import send_email

        ctx = build_payment_reminder_context(order, retry_url="https://example.com/retry/")
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/payment_reminder.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="payment_reminder",
            order_id=order.pk,
        )

    def _send_order_cancelled(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_order_cancelled_context
        from notifications.services import send_email

        ctx = build_order_cancelled_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/order_cancelled.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="order_cancelled",
            order_id=order.pk,
        )

    def _send_baking_reminder(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_baking_reminder_context
        from notifications.services import send_email

        ctx = build_baking_reminder_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/baking_reminder.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="baking_reminder",
            order_id=order.pk,
        )

    def _send_ready_for_pickup(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_ready_for_pickup_context
        from notifications.services import send_email

        ctx = build_ready_for_pickup_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/ready_for_pickup.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="order_ready_pickup",
            order_id=order.pk,
        )

    def _send_review_google(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_review_google_context
        from notifications.services import send_email

        ctx = build_review_google_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/review_request_google.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="review_google",
            order_id=order.pk,
        )

    def _send_consumer_welcome(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount
        from notifications.context import build_consumer_welcome_context
        from notifications.services import send_email

        tenant = order.tenant
        customer = order.customer

        # Find or create a temporary account for context building
        account = CustomerAccount.objects.filter(customer=customer, tenant=tenant).first()
        if not account:
            user, _ = User.objects.get_or_create(
                username=f"test-{customer.pk}@example.com",
                defaults={"email": customer.email or "test@example.com"},
            )
            account = CustomerAccount.objects.create(user=user, customer=customer, tenant=tenant)

        shop_url = tenant.get_shop_url()
        token = account.reminder_unsubscribe_token
        day_labels = ["Ma", "Di", "Wo", "Do", "Vr", "Za", "Zo"]
        reminder_days = [
            {
                "label": day_labels[i],
                "url": f"{shop_url}/account/herinnering/activeer/{token}/?dag={i}",
            }
            for i in range(7)
        ]

        ctx = build_consumer_welcome_context(
            account=account,
            reminder_days=reminder_days,
            orders_url=f"{shop_url}/account/bestellingen/",
            forgot_pw_url=f"{shop_url}/account/wachtwoord-vergeten/",
        )
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "notifications/account_welcome_consumer.html",
            ctx,
            recipient,
            tenant=tenant,
            email_type="consumer_welcome",
        )

    def _send_order_reminder(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount
        from accounts.services import _get_featured_products, _get_next_available_date
        from accounts.views import make_shop_auto_login_token
        from notifications.context import build_order_reminder_context
        from notifications.services import send_email

        tenant = order.tenant
        customer = order.customer

        account = CustomerAccount.objects.filter(customer=customer, tenant=tenant).first()
        if not account:
            user, _ = User.objects.get_or_create(
                username=f"test-{customer.pk}@example.com",
                defaults={"email": customer.email or "test@example.com"},
            )
            account = CustomerAccount.objects.create(user=user, customer=customer, tenant=tenant)

        featured = _get_featured_products(tenant)
        next_date = _get_next_available_date(tenant)
        token = make_shop_auto_login_token(account.user_id)
        shop_url = f"{tenant.get_shop_url()}/account/auto-login/{token}/"

        ctx = build_order_reminder_context(
            account, featured_products=featured, next_date=next_date, shop_url=shop_url
        )
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "notifications/order_reminder.html",
            ctx,
            recipient,
            tenant=tenant,
            email_type="order_reminder",
        )

    def _send_review_rating(self, order: Any, recipient: str, logo_url: str = "") -> bool:
        from notifications.context import build_review_rating_context
        from notifications.services import send_email

        ctx = build_review_rating_context(order)
        if logo_url:
            ctx["logo_url"] = logo_url
        return send_email(
            "emails/review_request_rating.html",
            ctx,
            recipient,
            tenant=order.tenant,
            email_type="review_rating",
            order_id=order.pk,
        )
