from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self) -> None:
        import accounts.security_signals  # noqa: F401
        from accounts.otp_sleutel import versleutel_totp_sleutel

        versleutel_totp_sleutel()
