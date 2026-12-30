"""QR-codes voor de factuur-PDF.

Eigen module omdat ``invoice_reportlab.py`` al tegen zijn grootte-budget zit.
Levert PNG-bytes (ReportLab kan geen SVG zonder extra dependency, terwijl de
rest van de app juist SVG-data-URI's gebruikt voor HTML).
"""

from __future__ import annotations

import io

#: Foutcorrectie "M": ~15% van de code mag beschadigd zijn. Genoeg voor een
#: geprinte factuur die gevouwen in een envelop gaat, zonder de code onnodig
#: dicht te maken.
_ERROR_CORRECTION = "m"


def qr_png_bytes(data: str, *, scale: int = 4, border: int = 1) -> bytes:
    """Render ``data`` als QR-code en geef de PNG-bytes terug.

    Waarheids-contract: de teruggegeven bytes zijn een volledige PNG (inclusief
    header), zodat een ReportLab ``Image`` ze rechtstreeks uit een buffer kan
    lezen. Deterministisch: dezelfde invoer geeft dezelfde bytes, zodat de
    golden-sample-vergelijking van de factuur-PDF stabiel blijft.
    """
    import segno

    buffer = io.BytesIO()
    segno.make(data, error=_ERROR_CORRECTION).save(buffer, kind="png", scale=scale, border=border)
    return buffer.getvalue()


#: Foutcorrectie "H": ~30% mag ontbreken. Nodig zodra er een logo in het
#: midden staat; dat logo beslaat ``_LOGO_FRACTIE`` van de breedte (~9% van het
#: oppervlak), ruim binnen wat "H" kan herstellen.
_ERROR_CORRECTION_LOGO = "h"
_LOGO_FRACTIE = 0.30


def qr_png_bytes_met_logo(data: str, logo_path: str, *, scale: int = 12) -> bytes:
    """QR-code met een logo op een wit, afgerond vlak in het midden.

    Waarheids-contract: de code blijft scanbaar omdat hij met foutcorrectie "H"
    wordt gemaakt en het logo-vlak maar ``_LOGO_FRACTIE`` van de breedte is.
    Deterministisch, net als ``qr_png_bytes``. Hogere ``scale`` dan de gewone QR
    omdat het logo anders korrelig op papier komt.
    """
    import segno
    from PIL import Image, ImageDraw

    buffer = io.BytesIO()
    segno.make(data, error=_ERROR_CORRECTION_LOGO).save(buffer, kind="png", scale=scale, border=1)
    qr = Image.open(io.BytesIO(buffer.getvalue())).convert("RGBA")
    breedte = qr.size[0]
    vlak = int(breedte * _LOGO_FRACTIE)

    logo = Image.open(logo_path).convert("RGBA")
    logo.thumbnail((int(vlak * 0.82), int(vlak * 0.82)), Image.Resampling.LANCZOS)

    tegel = Image.new("RGBA", (vlak, vlak), (0, 0, 0, 0))
    ImageDraw.Draw(tegel).rounded_rectangle(
        [0, 0, vlak - 1, vlak - 1], radius=vlak // 5, fill="white"
    )
    tegel.alpha_composite(logo, ((vlak - logo.size[0]) // 2, (vlak - logo.size[1]) // 2))
    qr.alpha_composite(tegel, ((breedte - vlak) // 2, (breedte - vlak) // 2))

    uit = io.BytesIO()
    qr.save(uit, format="PNG")
    return uit.getvalue()
