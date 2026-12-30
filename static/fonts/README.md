# PDF-fonts: Plus Jakarta Sans

Vier gewichten, versie 2.071 van Tokotype, geleverd als Google Fonts latin subset.
Licentie: [SIL Open Font License 1.1](PlusJakartaSans-OFL.txt).
De TTF-bestanden zijn deterministisch uitgepakt uit onderstaande WOFF2-bronnen.
Er zijn geen glyphs, namen of tekenbreedtes bewust aangepast. Dit is een formaatconversie;
de door upstream aangeleverde subset wordt behouden. Gebruik de bijgeleverde OFL-tekst.

| Bestand | Google Fonts v12 WOFF2 |
|---|---|
| PlusJakartaSans-Regular.ttf | https://fonts.gstatic.com/s/plusjakartasans/v12/LDIbaomQNQcsA88c7O9yZ4KMCoOg4IA6-91aHEjcWuA_qU79TR_V.woff2 |
| PlusJakartaSans-Medium.ttf | https://fonts.gstatic.com/s/plusjakartasans/v12/LDIbaomQNQcsA88c7O9yZ4KMCoOg4IA6-91aHEjcWuA_m079TR_V.woff2 |
| PlusJakartaSans-SemiBold.ttf | https://fonts.gstatic.com/s/plusjakartasans/v12/LDIbaomQNQcsA88c7O9yZ4KMCoOg4IA6-91aHEjcWuA_d0n9TR_V.woff2 |
| PlusJakartaSans-Bold.ttf | https://fonts.gstatic.com/s/plusjakartasans/v12/LDIbaomQNQcsA88c7O9yZ4KMCoOg4IA6-91aHEjcWuA_Tkn9TR_V.woff2 |

`plus-jakarta-sources.json` legt SHA-256 van bron en uitvoer vast.
Reproductie met `fonttools[woff]==4.63.0`, overeenkomstig requirements.lock.
Dit commando schrijft alleen in een nieuw aangemaakte tijdelijke map en stopt bij drift:

```python
import hashlib
import io
import json
import tempfile
import urllib.request
from pathlib import Path
import fontTools
from fontTools.ttLib import TTFont

if fontTools.__version__ != "4.63.0":
    raise RuntimeError("Gebruik fontTools 4.63.0")
output = Path(tempfile.mkdtemp(prefix="madeflow-fonts-"))
for entry in json.loads(Path("static/fonts/plus-jakarta-sources.json").read_text()):
    data = urllib.request.urlopen(entry["source"], timeout=30).read()
    if hashlib.sha256(data).hexdigest() != entry["upstream_sha256"]:
        raise RuntimeError("Bronbestand wijkt af")
    font = TTFont(io.BytesIO(data), recalcTimestamp=False)
    font.flavor = None
    buffer = io.BytesIO()
    font.save(buffer)
    result = buffer.getvalue()
    if hashlib.sha256(result).hexdigest() != entry["ttf_sha256"]:
        raise RuntimeError("Conversie wijkt af")
    (output / entry["file"]).write_bytes(result)
print(output)
```

De applicatie gebruikt lokale TTF-bestanden; deze downloadroute draait uitsluitend bij
onderhoud. Alle vier gewichten behouden 285 glyphs en dezelfde 229 cmap-koppelingen.
