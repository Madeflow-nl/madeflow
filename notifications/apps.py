from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "notifications"

    def ready(self) -> None:
        # Verbind de Anymail tracking-listener (Postmark-pad).
        from . import webhook_tracking  # noqa: F401
