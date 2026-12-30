"""IP-adres als telsleutel voor per-IP-grenzen (BakteamROOD okt 2026, koude blik golf B).

Eén IPv6-aansluiting krijgt een heel /64-blok; wie per volledig adres telt, geeft
die aansluiting miljarden "verschillende" bezoekers. Daarom telt een IPv6-adres
per /64, zoals de ratelimit. IPv4 blijft het hele adres.
"""

from __future__ import annotations

import ipaddress


def ip_bucket(client_ip: str) -> str:
    """Telsleutel voor *client_ip*: IPv4 ongewijzigd, IPv6 als zijn /64-netwerk.

    Geen geldig IP-adres: de tekst ongewijzigd terug (de grens werkt dan nog op
    die tekst, er gaat niets stuk).
    """
    try:
        address = ipaddress.ip_address(client_ip.strip())
    except ValueError:
        return client_ip
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)
