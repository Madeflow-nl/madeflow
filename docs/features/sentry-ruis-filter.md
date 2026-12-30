# Sentry-ruisfilter

## Wat

Een `before_send`-filter die Sentry-events tegenhoudt die geen echte fout zijn
(scanner-flood, ongeldige hosts), zodat het Sentry-scherm alleen nog echte
fouten bij klanten (webshop/account) en in de backoffice toont.

## Waarom

Het prod-project toonde ~1.2k errors per 7 dagen, waarvan ~95% ruis: een
DisallowedHost-flood op `IP:8080` van scanner-bots, plus shell-snippets en
business-validaties. Doel: terug naar een handvol echte fouten.

## Waar

- **Filter-code**: `core/sentry_filter.py` - pure functie `before_send(event, hint)`,
  dict-in/dict-uit, geen HTTP- of model-toegang.
- **Gebruikt in**: `bakery_backoffice/settings/deploy.py`, als `before_send=` van
  `sentry_sdk.init` (alleen actief als `SENTRY_DSN` gezet is).
- **Niet te verwarren met**: `core/services/monitoring/sentry.py` (lees-kant:
  haalt issues op voor het admin-dashboard). Dit hier is de schrijf-kant.
- **Browser-kant**: `templates/webshop/includes/_sentry_sdk.html` en
  `templates/backoffice/includes/_sentry_sdk.html` - de JS-SDK-init. Naast de
  URL-token-scrub (`beforeSend`) staat hier `ignoreErrors` voor
  browser-extensie-ruis die de Python-filter nooit ziet (events komen rechtstreeks
  uit de browser, niet via Django). Beide partials houden dezelfde lijst aan.

## Hoe testen

```bash
python manage.py test core.tests_sentry_filter orders.tests_validation_log_level
```

`core.tests_sentry_filter` is een kale `SimpleTestCase` (geen tenant/DB nodig):
de filter krijgt een dict en geeft een dict of `None` terug.
`orders.tests_validation_log_level` borgt het tweede mechanisme: verwachte 400's
(business-validaties) loggen op WARNING, niet ERROR.

## Filter-regel-tabel

| Soort event | Waarop matchen we | Waarom ruis |
|---|---|---|
| DisallowedHost / scanner-familie | `hint["exc_info"]` is een subclass van `SuspiciousOperation`, OF `event["logger"]` is exact `django.security.DisallowedHost` | Bots proberen ongeldige hosts (bv. `IP:8080`). Geen app-fout. |
| Interactieve shell-crashes | tekst `commands.shell` in `event["transaction"]` of `event["culprit"]` (raakt `shell` en `shell_plus`) | Eigen typefouten in `manage.py shell`. Geen app-bug. Cron-commands worden gespaard: die hebben hun eigen naam in het pad (`...commands.generate_daily_revenue`), niet `commands.shell` - dus cron-fouten blijven zichtbaar. |
| Browser-extensie-ruis (JS-kant) | `ignoreErrors: [/Object Not Found Matching Id/]` in de browser-SDK-init | `Object Not Found Matching Id:..., MethodName:update` is een bekende handtekening van een browser-add-in (Outlook/Office). Komt nooit uit onze code. Bewust niet op de bredere `Non-Error promise rejection` matchen - dat zou echte eigen promise-bugs dempen. |

## Tweede mechanisme: ruis voorkomen bij de bron

Niet alle ruis komt via de filter. Verwachte business-validaties (een 400 zoals
"nog 0 beschikbaar" of een niet-bewerkbare order) werden als `logger.error`
gelogd, wat Sentry oppakt. Die zijn omgezet naar `logger.warning` in
`orders/views/order_api.py` en `orders/views/order_create.py`, zodat ze bij de
bron al niet in Sentry belanden. Echte 500-fouten blijven `logger.error` met
`exc_info=True` en blijven dus zichtbaar.

## Wat NIET doen

- **Geen echte fouten droppen.** De filter is fail-open: bij twijfel of een
  onverwachte event-structuur gaat het event ALTIJD door. Liever een ruis-event
  te veel dan een echte fout verliezen.
- **Niet op de hele `django.security`-namespace matchen.** CSRF-fouten loggen
  onder `django.security.csrf` en die willen we juist kunnen zien. Daarom een
  exacte match op `django.security.DisallowedHost`.
- **De PII-scrub niet weggooien.** Request-body, cookies en auth-headers worden
  altijd uit het event verwijderd voordat het naar Sentry gaat.
- **De filter mag nooit zelf crashen.** Alles staat in een `try/except` die bij
  elke fout het event teruggeeft.
- **Console-breadcrumbs niet wegfilteren.** Info-regels van extensies (bv.
  `antifingerprint not defined yet`) zijn breadcrumbs, geen issues - ze duiken
  alleen op in de tijdlijn ván een sessie-replay, nooit in de foutenlijst. Ze
  onderdrukken kost het uitzetten van alle console-breadcrumbs, en die context wil
  je juist houden bij een echte fout. `ignoreErrors` raakt ze sowieso niet (het
  werkt op events, niet op breadcrumbs).
