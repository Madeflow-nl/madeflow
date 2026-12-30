"""Kolom ``key`` breder: een versleutelde TOTP-sleutel is ~210 tekens (``enc::`` + Fernet-token)."""

import django_otp.plugins.otp_totp.models as otp_models
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("otp_totp", "0003_add_timestamps"),
    ]

    operations = [
        migrations.AlterField(
            model_name="totpdevice",
            name="key",
            field=models.CharField(
                default=otp_models.default_key,
                help_text="A hex-encoded secret key of up to 40 bytes.",
                max_length=255,
                validators=[otp_models.key_validator],
            ),
        ),
    ]
