from __future__ import annotations

from django.apps import AppConfig


class OrdersConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "orders"

    def ready(self) -> None:
        _lock_down_reportlab_remote_fetch()


def _lock_down_reportlab_remote_fetch() -> None:
    """Vangnet tegen ReportLab-markup-injectie (R4, REDTEAM_2026-08-19.md).

    ``Paragraph()`` interpreteert `<img src=...>`/`<a href=...>`; ReportLab
    doet daadwerkelijk een fetch van het `src`-schema als dat in
    ``trustedSchemes`` staat (default incl. ``http``/``https``/``file``,
    ``trustedHosts=None`` = alle hosts). Klantvelden worden vlak vóór
    ``Paragraph`` geescaped (``orders/pdf/_escape.py``), maar dit is de
    tweede laag: zelfs een gemiste plek kan dan geen SSRF of lokale
    bestandslezing meer doen. Onze eigen logo's gaan via `Image(pad)` met
    een kaal bestandspad (geen schema), dat blijft hierdoor werken - alleen
    URL-achtige `schema://`-bronnen worden geblokkeerd.
    """
    from reportlab import rl_config

    rl_config.trustedSchemes = ["data"]
    rl_config.trustedHosts = []
