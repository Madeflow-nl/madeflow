"""Herkenning van scripts en crawlers aan de user-agent.

Gedeeld door het botfilter van mislukte bestelpogingen
(``orders/services/bestelpoging_log.py``) en het vastleggen van een login via een
mail-link (``accounts/views/tokens.py``), zodat een link-scanner of script niet als
klant in de tijdlijn belandt. Bewust een specifieke lijst: een kaal "bot" raakt ook
telefoonmerken als Cubot.
"""

from __future__ import annotations

BOT_USER_AGENTS = (
    "python-requests",
    "python-urllib",
    "aiohttp",
    "curl/",
    "wget/",
    "go-http-client",
    "okhttp",
    "java/",
    "libwww-perl",
    "scrapy",
    "headlesschrome",
    "phantomjs",
    "googlebot",
    "bingbot",
    "ahrefsbot",
    "semrushbot",
    "petalbot",
    "yandexbot",
    "gptbot",
    "barracuda",
    "proofpoint",
    "mimecast",
)


def is_script_of_crawler(user_agent: str) -> bool:
    """True bij een lege user-agent of een bekend script, crawler of mail-scanner."""
    ua = (user_agent or "").lower()
    return not ua or any(patroon in ua for patroon in BOT_USER_AGENTS)
