from django.apps import AppConfig


class PaymentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "payments"

    def ready(self) -> None:
        # Import bij app-startup zodat post_save op Tenant -> TenantPaymentSettings werkt.
        from payments import signals  # noqa: F401
