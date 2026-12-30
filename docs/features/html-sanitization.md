# HTML-sanitization

## Doel en grens

`core.sanitize.sanitize_html()` maakt onbetrouwbare rich-text geschikt voor de plekken waar een
template de opgeslagen HTML bewust met `|safe` rendert. De functie is geen algemene browserpolicy
en vervangt template-escaping niet voor gewone tekstvelden.

De toegestane tags, attributen, URL-protocols, CSS-properties en `page-`-classprefixen staan in
`core/sanitize.py`. Een wijziging aan die lijsten is een afzonderlijke securitybeslissing.

## Tweefasencontract

Sanitization bestaat uit twee fasen:

1. Bleach verwijdert verboden tags, event-attributen, URL-protocols en CSS.
2. `_AttrPostProcessor` beperkt classes tot het `page-`-prefix en verwijdert lege styles.

`HTMLParser` decodeert character references in attribuutwaarden, ook wanneer
`convert_charrefs=False` is ingesteld. Daarom moet de tweede fase iedere attribuutwaarde na alle
filters opnieuw serialiseren met HTML-escaping en `quote=True`. Zonder die stap kan een invoer met
`&quot;`, `&#34;` of `&#x22;` uit de bestaande attribuutwaarde breken en een event-attribuut vormen.

De postprocessor behandelt het hele document zodra één toegestane class of lege style aanwezig is.
Regressietests combineren daarom ook een attribuutpayload op één element met een veilige class op
een ander element.

## Belangrijkste invoer- en renderpaden

- Juridische webshopinhoud wordt in `core.forms.SanitizedCharField` opgeschoond en in de
  juridische pagina met `|safe` getoond.
- Vrije pagina-inhoud en paginablokken lopen via de formulieren en services onder `pages/` en
  worden in de klassieke en thema-templates met `|safe` getoond.
- Over-ons-tekst loopt via het brandingformulier naar de webshoptemplate.
- FAQ-antwoorden worden bij model-save gesanitized en daarna met `|safe` gerenderd.
- Blog-Markdown wordt eerst naar HTML omgezet en daarna door `sanitize_html()` gehaald.

Niet iedere `|safe` in de repository gebruikt dit contract. JSON-, CSS- en vaste-contentpaden
hebben hun eigen bronvalidatie en vallen buiten deze functie.

## Behouden gedrag

- HTTPS-, `mailto:`- en `tel:`-links blijven toegestaan.
- `javascript:`, data-URI's en andere niet-toegestane protocols worden verwijderd.
- Alleen whitelisted CSS-properties met veilige waarden blijven staan.
- Alleen classes met het prefix `page-` blijven staan.
- Legitieme quotes, ampersands en andere tekens in attribuutwaarden blijven zichtbaar via veilige
  entities.

De regressiesuite staat in `core/tests_sanitize.py` en controleert zowel aanvalsvectoren als deze
toegestane output.
