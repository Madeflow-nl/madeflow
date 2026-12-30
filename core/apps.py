from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self) -> None:
        import core.signals  # noqa: F401

        _limit_image_pixels()


# Pixelgrens tegen decompressiebommen (BakteamROOD okt 2026, B10): een klein bestand
# met gigantische afmetingen vult bij het openen het geheugen van de webcontainer.
# 120 megapixel laat elke gewone telefoonfoto door, ook de 48/50 MP- en 108 MP-standen
# (108 MP = 12000x9000); alleen een 200 MP-stand valt af. Boven de grens geeft Pillow
# een waarschuwing, boven het dubbele een fout; de waarschuwing maken we ook een fout,
# zodat er niets doorglipt. Nog steeds strenger dan Pillows eigen fout (~179 MP).
MAX_IMAGE_PIXELS = 120_000_000


def _limit_image_pixels() -> None:
    import warnings

    from PIL import Image

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    warnings.simplefilter("error", Image.DecompressionBombWarning)
