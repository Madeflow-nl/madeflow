# Privacy & observability - wat MadeFlow meet (en wat niet)

MadeFlow is privacy-by-design gebouwd. We meten precies genoeg om de webshop
betrouwbaar en snel te houden, en geen byte meer. Dit A4 legt uit wat we verzamelen,
wat we bewust niet doen, hoe lang we het bewaren en wie de verwerkers zijn. Het is
bedoeld als verkoopargument richting bakkers en als naslag voor een privacyvraag.

## Wat we verzamelen

| Bron | Doel | Persoonsgegevens? | Regio |
|---|---|---|---|
| **Sentry** (browser + server) | Technische fouten opsporen zodra de site hapert | Nee. Errors-only, geen `send_default_pii`. Session Replay alleen bij een fout, met `maskAllText` (geen ingevoerde tekst). Token-URL's gescrubd. | EU (Duitsland) |
| **PostHog** | Anonieme gebruiksstatistiek + funnels (waar haken klanten af?) | Nee. Autocapture zonder cookie (`persistence: "sessionStorage"`: session-scoped, gewist bij tab-sluiten), geen `identify`, geen profielen, geen cross-site. Input-waarden niet vastgelegd; token-URL's gescrubd. | EU Cloud |
| **ActivityLog** | Operationele audit-trail in de backoffice (wie zette welke instelling) en de klant-tijdlijn (binnenkomen via een mail-link, geweigerde bestelpogingen) | Beperkt: medewerker-actie + doel-object, binnen de tenant. Bij een geweigerde bestelpoging ook e-mailadres, naam, telefoon, mandje en geschat bedrag, ook van een gast die niet bestelde. Geen IP-adres of user-agent. | Eigen server (EU) |
| **AuditLog** | Financiele audit-trail (kassa, orders) | Beperkt: order-/betaalmutaties | Eigen server (EU) |
| **Caddy access-logs** | "Welke pagina's zijn opgevraagd" bij een storing | Nee. Token-dragende paden (ook cadeaulinks), code-/tokenquerywaarden, Referer en redirect-Location tonen `[redacted]`. | Eigen server (EU) |
| **E-mail-logs** | Bezorgstatus van orderbevestigingen | E-mailadres (voor de aflevering) | Eigen server (EU) |

## Wat we bewust NIET doen

- **Geen tracking-cookies, geen advertentie-pixels, geen profielen.** PostHog draait cookieloos en anoniem; er is geen cross-site tracking.
- **Geen PII in errors of statistiek.** Ingevoerde tekst wordt in Session Replay gemaskeerd; login- en afmeld-tokens worden uit elke event- en log-URL gescrubd.
- **Geen verkoop of doorgifte** van gegevens aan derden voor marketing.
- **Geen US-dataopslag** voor observability: Sentry (DE) en PostHog (EU Cloud) blijven binnen de EU.

## Cadeaucampagne en nieuwsbrief (sinds v2.92.0)

Voor "een broodje als cadeautje" (Korenschoof, `docs/features/broodje-als-cadeautje.md`):

- **Cadeaucodes**: opgeslagen als versleutelde waarde (`EncryptedCharField`) plus een digest om
  op te zoeken; de beheerweergave toont nooit code of digest. Persoonlijke maillinks dragen
  een ondertekend, tenant- en doelgebonden token; de cadeaucode staat nooit in een link.
- **Tokens uit telemetrie en logs**: `/cadeau/bevestigen/`, `/cadeau/doorgeven/`, `#cadeau=` en
  `#bevestig=` op `/cadeau/aangemeld/` (sinds v2.98.0, valt onder de `/cadeau/`-regel)
  worden gescrubd in Sentry (server en browser), PostHog, de Caddy-accesslog en de serverlogs
  (`core/log_redaction.py`). Serverkant (spec 39) ook: exceptionteksten, frame-vars (weg bij
  elke fout in cadeaucode of op een tokenpad), getypte cadeaucodes en code-/tokenwaarden in
  querystrings. Browserkant (spec 40): het hele Sentry- en PostHog-event gaat door één
  scrubber (`static/js/telemetry-scrub.js`), ook autocapture-elementen, `$initial_*`-props,
  referrer en replay-URL's; op pagina's met een token start Session Replay niet en de
  PostHog-`/flags`-call staat uit. Bewust niet: een code in kleine letters in vrije tekst
  (zou productnamen vals raken); getypte codes komen via invoervelden en die worden nooit
  vastgelegd (PostHog) of gemaskeerd (Replay).
- **Nieuwsbriefkeuze met historie**: `NewsletterConsent` (per tenant en mailbox: status
  pending, bevestigd of afgemeld, met bron, tekstversie en tijdstippen) en
  `NewsletterConsentEvent` (elke keuze apart, niet te overschrijven). Een bestaande klantvlag
  telt niet als toestemming. Afmelden kan zonder klantaccount via
  `/account/mail/afmelden/nieuwsbrief/<token>/`.
- **Mail aan een derde**: een deelnemer kan één cadeau aan iemand anders geven; die ontvanger
  krijgt een cadeaumail en wordt niet aangemeld voor de nieuwsbrief. De juridische en
  providercheck van die mail (grondslag, classificatie, bewaartermijnen) staat bewust open,
  besluit van de productowner bij de livegang (26 sep 2026).

## Bewaartermijnen

| Gegeven | Termijn | Hoe afgedwongen |
|---|---|---|
| Ordergegevens | 7 jaar (boekhoudplicht) | Bestaand beleid |
| ActivityLog (operationeel) | 12 maanden | `cleanup_old_activity_logs` (maandelijkse cron, batchgewijs) |
| AuditLog (financieel) | Onbeperkt | Bewust: hoort bij de boekhouding |
| Sentry-events / replays | Volgens Sentry-retentie (errors-only, lage volumes) | Sentry-instelling |
| PostHog-events | Volgens PostHog-retentie | PostHog-instelling |
| Caddy access-logs / container-logs | Begrensd door rotatie (rol-grootte + aantal) | Caddy `roll_*` + docker json-file `max-size`/`max-file` |

## Verwerkers

- **Sentry** (foutopsporing, EU/Duitsland) - eigen verwerkersvoorwaarden.
- **PostHog** (statistiek, EU Cloud) - eigen verwerkersvoorwaarden.
- **Mollie** (betalingen), **Mailgun** (e-mail), **Cloudflare** (hosting/beveiliging) - zie de webshop-privacyverklaring.

## Grondslag (AVG)

Foutopsporing en anonieme statistiek vallen onder **gerechtvaardigd belang** (een
betrouwbare, werkende webshop) en verwerken geen persoonsgegevens voor statistiek.
PostHog draait zonder cookie (alleen session-scoped sessionStorage), anoniem en
first-party; op die grondslag gaan we uit van geen cookie-banner voor de statistiek.
Dat blijft een juridische afweging (zie de vault-notitie over de funnel/persistence-
keuze). De webshop-privacyverklaring (`shop/defaults.py`, `DEFAULT_PRIVACY`) noemt
Sentry en PostHog expliciet onder "Diensten van derden".
