# PDF panel-doorloop

**Status**: flow-mode is default sinds 2026-04-16 (COMMIT_4). Classic-code is **legacy** - wordt niet meer actief gebruikt maar staat er nog als rollback-vangnet. Bij een volgende review-sessie beoordelen of classic verwijderd kan worden (COMMIT_5 in PLAN_PDF_PANEL_DOORLOOP.md).

**Rollback**: verander `layout: Layout = "flow"` naar `layout: Layout = "classic"` op beide functies in `orders/pdf/dispatcher.py`, commit, deploy.

## Wat het doet
Panel-blokken (producttabel, adresblok, betaalblok) in factuur- en pakbon-PDFs mogen over pagina-einden doorlopen. Voorheen schoof een blok dat net niet meer paste in zijn geheel naar de volgende pagina, waardoor grote witruimte onderaan ontstond. Nu splitst het blok: eerste helft krijgt een rechte onderkant, tweede helft een rechte bovenkant, beide met dezelfde gouden band en achtergrondkleur. De visuele stijl (afgeronde hoeken, goud, kleur) blijft behouden.

## Waarom het bestaat
Verzamelfacturen met 25+ regels leveren nu 3 pagina's met ~70% witruimte op pagina 1 en ~75% witruimte op pagina 3. Dat ziet er slordig uit naar de klant toe en kost papier bij afdrukken. Met doorloop-splitsing leveren diezelfde facturen 2 volle pagina's.

## Waar de code leeft
- `orders/pdf/shared.py` → `build_panel()` wrapt content in een tabel met `ROUNDEDCORNERS`; ReportLab markeert zulke tabellen als "atomic" (mag niet splitsen). Dit is de directe oorzaak van de witruimte. Verdwijnt in COMMIT_5.
- `orders/pdf/flowables.py` → `SplittableBandedPanel` custom Flowable die panel-decoratie zelf tekent en de inner-flowable laat splitsen.
- `orders/pdf/dispatcher.py` → `generate_invoice_pdf(context, layout=...)` en `generate_packing_slip_pdf(context, layout=..., paper_size=...)` kiezen tussen classic en flow tijdens de transitie. Verdwijnt in COMMIT_5.
- `orders/pdf/invoice_reportlab.py` → classic factuur-renderer. Publieke functie heet nu `generate_invoice_pdf_classic`; de oude naam `generate_invoice_pdf` blijft als 1-regel re-export voor bestaande callers. Blijft ongewijzigd tot COMMIT_5.
- `orders/pdf/invoice_reportlab_v2.py` → flow-implementatie voor factuur. Hergebruikt classic-helpers (header, adres, prijsopbouw, betaalinstructie, legal-footer) en vervangt alleen producttabel + betaalblok door `SplittableBandedPanel`.
- `orders/pdf/packing_slip_reportlab.py` → classic pakbon-renderer. Publieke functie heet nu `generate_packing_slip_pdf_classic`; de oude naam `generate_packing_slip_pdf_reportlab` blijft als alias voor bestaande `pdf_service.py`-callers.
- `orders/pdf/packing_slip_reportlab_v2.py` → flow-implementatie voor pakbon. Wrapt adres/pickup/notes in `SplittableBandedPanel`; producttabel blijft een plain Table met `repeatRows=1` (ReportLab regelt paginering, handmatige PageBreak niet nodig).
- `orders/management/commands/generate_invoice_comparison.py` → transitie-diagnose-tool; schrijft classic- en flow-PDF naast elkaar naar `/tmp/` (verdwijnt in COMMIT_5).
- `orders/management/commands/generate_packing_slip_comparison.py` → idem voor pakbon.
- `orders/tests_pdf_splittable_panel.py` → unit-tests op de SplittableBandedPanel wrap/split/draw.
- `orders/tests_invoice_pdf_flow.py` → integratie-tests factuur flow + dispatcher-contract.
- `orders/tests_packing_slip_pdf_flow.py` → integratie-tests pakbon flow + dispatcher + pickup/notes rendering.

## Hoe je het test
Handmatig tijdens de transitie:

```
python manage.py generate_invoice_comparison --invoice-number KRS-2026-0011
python manage.py generate_packing_slip_comparison --order-id 1234
```

Output: `/tmp/compare_<id>_classic.pdf` (en vanaf COMMIT_2/COMMIT_3 ook `_flow.pdf`). Visueel side-by-side vergelijken.

Geautomatiseerd:

```
python manage.py test orders.tests_invoice_golden
python manage.py test orders.tests_pdf_splittable_panel
python manage.py test orders.tests_invoice_pdf_flow
python manage.py test orders.tests_packing_slip_pdf_flow
```

Golden-hash-tests bewaken dat classic byte-identiek blijft tijdens COMMIT_2 en COMMIT_3. In COMMIT_4 worden golden samples vernieuwd naar flow-output.

## Wat je hier niet moet doen
- **Niet** de classic-renderer (`invoice_reportlab.py`, `packing_slip_reportlab.py`) wijzigen tijdens de transitie-fase (COMMIT_1 t/m COMMIT_4). Classic moet byte-identiek blijven zodat golden-hash-tests de regressie-check kunnen doen. Pas in COMMIT_5 verdwijnt classic.
- **Niet** `SplittableBandedPanel` naar `core/pdf/` verplaatsen voor platform-brede herbruikbaarheid. Lokaal houden in `orders/pdf/` tot er een tweede concrete caller bestaat buiten orders.
- **Niet** de comparison-commands in productie gebruiken of ermee stylen. Het zijn transitie-diagnose-tools die bewust tenant-scoping overslaan voor dev-gemak. Ze worden in COMMIT_5 verwijderd.
- **Niet** het `layout=`-argument van de dispatcher exposen via een query-param op `InvoiceDownloadView` of de pakbon-views. Intern-only.
- Let op: de pakbon-classic heeft handmatige paginering via `PageBreak` (regels 621-631 van `packing_slip_reportlab.py`). Die logica moet ongewijzigd blijven in classic; de flow-variant lost paginering op via `SplittableBandedPanel` en heeft die `PageBreak` juist niet nodig.
