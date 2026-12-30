"""Centrale escape-laag voor tekst die in een ReportLab ``Paragraph`` landt.

``Paragraph()`` interpreteert een mini para-XML-dialect (``<b>``, ``<font>``,
``<img src=...>``, ``<a href=...>``, ...). Elke waarde die van een klant, een
order of tenant-eigenaar komt (naam, telefoon, adres, opmerkingen, bedrijfs-
en footer-tekst) moet hier eerst doorheen voordat we onze eigen, vertrouwde
markup (``<br/>``, ``<b>``-labels) toevoegen.

Zonder deze stap breekt een klantnaam als ``Jan <b>Bakker`` de PDF-generatie
(``ValueError: Parse error``, crasht een hele batch pakbonnen) en kan een
``<img src="http://interne-host/...">`` in een opmerkingenveld ReportLab een
echte HTTP-GET laten doen (SSRF) of een lokaal bestand laten inlezen
(``trustedSchemes`` staat standaard ``file``/``http``/``https``/``ftp`` toe).
Zie R4, ``docs/audit/REDTEAM_2026-08-19.md``.

Volgorde is belangrijk: eerst afkappen/wrappen op de RUWE waarde, dan pas
escapen, en pas daarna onze eigen markup (``<b>``, ``<br/>``) toevoegen. Een
al-geescapete string afkappen op ruwe tekenlengte kan een entity als
``&amp;`` middendoor knippen (``&am``), wat opnieuw een parse-fout geeft.
"""

from __future__ import annotations

from xml.sax.saxutils import escape as _xml_escape


def para_text(value: object) -> str:
    """Escape één waarde voor gebruik in ``Paragraph``-markup.

    ``None`` en lege waarden worden een lege string. Alles anders wordt eerst
    naar ``str`` omgezet, dan XML-geescaped (``&amp;``, ``&lt;``, ``&gt;``).
    """
    if value is None:
        return ""
    return _xml_escape(str(value))


def para_lines(lines: list[str], sep: str = "<br/>") -> str:
    """Escape een lijst vrije-tekstregels en voeg samen met ``sep``.

    Lege regels worden overgeslagen. Gebruik ``para_text`` en join handmatig
    als lege regels (bv. spatie-placeholders voor een vaste rij-hoogte) juist
    behouden moeten blijven.
    """
    return sep.join(para_text(line) for line in lines if line)
