# Afmelden voor de nieuwsbrief met één klik

Plan: `docs/plans/PLAN_AFMELDEN_EEN_KLIK.md`. Sinds 20 nov 2026.

## Wat het doet

Iedere ontvanger van een nieuwsbrief krijgt een eigen afmeldlink. Die opent een Nederlandse pagina in de webshopstijl die meteen afmeldt en "Je bent afgemeld" toont, met een knop "Toch weer aanmelden". Afmelden werkt voor iedereen op de lijst, ook voor een adres zonder `NewsletterConsent` (oude klantenlijst). Mailprogramma's met een afmeldknop (Gmail, Apple Mail) melden af via RFC 8058 one-click, zonder de pagina.

Afmelden is overal hetzelfde: de `NewsletterConsent` gaat op `unsubscribed` (aangemaakt als hij er nog niet was, met event en audit) en daarna zet een Celery-taak een ManualSuppression op de broadcast-stream van de bakkerij bij Postmark. Zo mailt ook een los script zo iemand niet meer. Herinschrijven (alleen via de knop, expliciete POST) zet de consent op `confirmed` en haalt de suppressie weg.

## Waar de code zit

- Token en afmelden/herinschrijven: `customers/services/newsletter_links.py` (`make_mailbox_unsubscribe_url`, `load_unsubscribe_email`, `unsubscribe_from_token`, `resubscribe_from_token`). Salt `newsletter-unsubscribe-v1`, scope `newsletter-mailbox-unsubscribe`, tenant + genormaliseerd adres, `max_age` een jaar. Oude consent- en cadeautokens blijven geldig.
- Postmark-suppressie: `notifications/services/broadcast_suppression.py` (zetten/weghalen na commit, `fetch_broadcast_suppressions`, `stream_unsubscribe_handling`), taak `notifications.sync_broadcast_suppression` in `notifications/tasks.py` (retry bij netwerk, 429 en 5xx; permanente fout wordt gelogd als `newsletter_suppression_failed`).
- Pagina: `customers/views_newsletter.py`, `customers/serializers_newsletter.py`, `templates/webshop/gifts/newsletter_unsubscribe.html`, `static/js/webshop/newsletter-unsubscribe-page.js`. Route `account/mail/afmelden/nieuwsbrief/<token>/` in `shop/urls.py`.
- Verzenden: `notifications/management/commands/send_newsletter.py` (dun), logica in `notifications/services/newsletter_send.py`, verzendlog `notifications.NewsletterSend` (migratie `0016_newsletter_send`). Headers in `notifications/services/broadcast.py`: `prepare_list_broadcast` (klantenlijst, ontvanger zonder consent mag, afgemelde consent nooit) en `prepare_broadcast` (consent en cadeau) zetten allebei `List-Unsubscribe` en `List-Unsubscribe-Post`; een adrestoken telt daar ook als werkende afmeldlink.

## Regels

- GET muteert nooit (linkscanners). De pagina-JS doet één POST; bij `navigator.webdriver` eerst een knop, een verborgen tab wacht tot hij zichtbaar is (zelfde regel als `gift-confirm-page.js`, besluit 30 sep 2026). Zonder JS één knop "Meld mij af", geen vinkje.
- Een POST uit de pagina gaat door de CSRF-gate van de shop-host. Alleen de exacte RFC 8058-body `List-Unsubscribe=One-Click` mag zonder cookie en Origin: het token is het bewijs, de actie is idempotent en kan alleen afmelden.
- Herinschrijven alleen na een eerdere afmelding en alleen via `action=resubscribe` met hetzelfde token.
- Lokaal opslaan gaat altijd voor; de providercall komt na de commit en mag mislukken zonder dat de afmelding verloren gaat.

## Verzendcommando

```
python manage.py send_newsletter --tenant-slug korenschoof \
    --html mail.html --text mail.txt --subject "Nieuws uit de bakkerij" \
    --recipients ontvangers.txt --tag nieuwsbrief-2026-12 \
    [--inline logo.png:logo] [--from "De Korenschoof <bakker@korenschoof.example>"] \
    [--limit 5] [--pause 0.5] [--send]
```

- Zonder `--send` is het een dry-run: per adres wat er zou gebeuren, niets verstuurd, niets opgeslagen. `--audience bevestigd` in plaats van `--recipients` neemt alle bevestigde consents van deze bakkerij (`audience_recipients`).
- HTML en tekst moeten elk `{{{ pm:unsubscribe }}}` of `{{ afmeldlink }}` bevatten, anders stopt het (fail-closed). Het commando vult per ontvanger de eigen link in en controleert dat er geen `pm:unsubscribe` overblijft.
- Overgeslagen: ongeldig adres, afgemelde consent, suppressie bij Postmark (lijst vooraf opgehaald; lukt dat niet bij `--send`, dan stopt het).
- De afzender (`--from`, standaard het From-adres van de bakkerij) moet op het verzenddomein van de bakkerij staan (`sender_domain` zonder `mg.`); anders stopt het, ook in dry-run.
- Drie mislukte verzendingen achter elkaar: stoppen. Mislukt en overgeslagen worden bij een herstart opnieuw bekeken.
- Elke mail gaat via de broadcast-route uit `NEWSLETTER_BROADCAST_ROUTES` met `List-Unsubscribe: <https-link>` en `List-Unsubscribe-Post: List-Unsubscribe=One-Click`, en krijgt een `BroadcastDelivery`.
- Idempotent per ontvanger + `--tag`: een herstart slaat `verstuurd` over. Een rij die op `bezig` bleef staan (crash tijdens versturen) wordt nooit automatisch opnieuw verstuurd; het commando meldt hem als "onzeker".
- `--send` weigert zolang de stream bij Postmark niet op `Custom` staat (zie hieronder).

## Postmark: stand van de stream

Bron: https://postmarkapp.com/support/article/1299-how-to-include-a-list-unsubscribe-header, https://postmarkapp.com/support/article/1208-how-to-add-an-unsubscribe-link, https://postmarkapp.com/support/article/managing-your-own-unsubscribe-process (gelezen 20 nov 2026).

- `Postmark` (huidig voor `bakkerij-berichten`): Postmark zet zelf beide headers en eigen headers zijn niet aan te passen. Zonder plaatshouder plakt Postmark onderaan een Engelse "Unsubscribe"-link. Onze eigen link zou dus naast de Engelse komen; daarom weigert `--send`.
- `Custom`: Postmark voegt niets toe; wij sturen beide headers en de link zelf. Vereist goedkeuring van Postmark-support.
- Onbekend uit de documentatie: of oude `pm:unsubscribe`-links na de omzetting blijven werken. De SubscriptionChange-webhook blijft zulke afmeldingen verwerken; na de omzetting een oude mail testen.

## Testen

- `python manage.py test customers.tests_newsletter_unsubscribe_http customers.tests_services_newsletter_links customers.tests_serializers_newsletter_unsubscribe notifications.tests_services_broadcast notifications.tests_services_broadcast_suppression notifications.tests_services_newsletter_send`
- Handmatig lokaal: `make_mailbox_unsubscribe_url(tenant, "a@example.com")` openen op de shop-host; de pagina meldt meteen af. Met `--dry-run` het commando op een testlijst.
- Feature-server-E2E (ADR-0005): testmail via `send_newsletter --send --limit 1` naar een eigen adres op een stream die op `Custom` staat; afmelden via de link, via Gmail-knop, herinschrijven; suppressie zichtbaar in Postmark.

## De laatste nieuwsbrief voor nieuwe lezers (15 dec 2026)

Wie zijn aanmelding bevestigt (de klik in de bevestigmail, `confirm_gift_signup`) krijgt na de
broodjesmail, als losse mail ±2 minuten later, de laatst verstuurde nieuwsbrief. Keuze de productowner 1a.

- **Opslag:** `notifications.LatestNewsletter`, één rij per bakkerij (onderwerp, HTML, tekst, tag).
  Afbeeldingen zijn https-links, geen bijlagen; de afmeld-plaatshouder blijft erin.
- **Vullen:** `send_newsletter --send --als-laatste` bewaart de editie na verzending (niet met
  `--inline` of `--limit`). Een editie die langs een andere weg ging: `bewaar_laatste_nieuwsbrief
  --tenant-slug … --html … --text … --subject … --tag … [--beeld-basis https://…/] [--bewaar]`
  (dry-run zonder `--bewaar`; `cid:`-afbeeldingen worden links onder `--beeld-basis`).
  December 2026 is zo eenmalig ingeladen; oktober en november niet.
- **Versturen:** queue-mailtype `newsletter_latest`, broadcast-route en stream van de bakkerij, eigen
  afmeldlink per lezer. Alleen bij de overgang naar bevestigd; een bestaande lezer (al bevestigd) en
  een herhaalde klik plannen niets. Zonder bewaarde editie of zonder broadcast-route gebeurt er niets.
- **Geen dubbele mail:** queue-sleutel `nl-welkom:<tag>:<consent>`, en na verzenden een
  `NewsletterSend`-rij met dezelfde tag; wie die al heeft (ook via `send_newsletter`) wordt
  overgeslagen, in de planner en in de renderer.
