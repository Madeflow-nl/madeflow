from django.db import migrations, models

import core.storage
import core.validators


class Migration(migrations.Migration):
    dependencies = [("branding", "0039_brandkit_packbon_logo_groot")]

    operations = [
        migrations.AlterField(
            model_name="brandkit",
            name="thanks_video",
            field=models.FileField(
                blank=True,
                null=True,
                help_text="Kort bedank-filmpje of gifje op de QR-bedankpagina. Leeg = welkom-foto, anders logo.",
                upload_to=core.storage.tenant_upload_path("branding/thanks/"),
                validators=[core.validators.validate_uploaded_thanks_video],
            ),
        ),
    ]
