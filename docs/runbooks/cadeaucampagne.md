# Cadeaucampagne beheren ("Een broodje als cadeautje")

## Wanneer

- Een bakkerij wil een cadeaucampagne aanzetten, pauzeren, verlengen of het plafond aanpassen.
- Je wilt nagaan of de dagelijkse doorgeefmail (cron `send_gift_forward_mails`) klopt.
- Er is iets mis: een release met cadeauwerk moet terug, of een cadeaucode of -token is gelekt.

Wat de campagne doet staat in `docs/features/broodje-als-cadeautje.md`; dit runbook is
alleen het hoe. Stand 26 sep 2026: Korenschoof (tenant 1), campagne 1 actief sinds v2.92.0, product
2786 "Broodje als cadeautje", plafond 1.000.000, einde 2027-09-26.

## Vereisten

- [ ] Superuser-login op de backoffice van de bakkerij (tenant-host). De admin toont alleen
      campagnes van `request.tenant`; zonder tenant-host zie je niets.
- [ ] Read-only prod-toegang: `ssh deploy@prod-server './claude-ro.sh'` (SELECT-rol, groen).
- [ ] Voor alles wat op de VPS draait of env wijzigt (docker exec, secrets, deploy): De productowner
      voert uit. Dat is rood, ook een `--dry-run`.
- [ ] Env-vars en gateway per omgeving: zie `docs/reference/OPERATIONS.md`, secties
      "Env-vars: cadeaucampagne en nieuwsbrief-broadcast" en "Private cadeaugateway". Secrets
      wijzigen met `make secret-edit` (intern runbook, niet in de open-source-uitgave). Niet hier dupliceren.

## Stappen

### Stap 1: GO/NO-GO vóór activeren

Activeren kan pas als alle regels GO zijn. De admin weigert zelf (formulier en service,
`campaign_activation_problems`) bij: geen actief gewoon product van deze bakkerij, plafond
kleiner dan 1, einddatum niet in de toekomst, geen `GIFT_PUBLIC_CAMPAIGNS`-binding voor precies
deze tenant en campagne, of geen `NEWSLETTER_BROADCAST_ROUTES`-route. De rest moet je zelf zien:

| Check | GO als | Hoe |
|---|---|---|
| Cadeauproduct | Eigen product, actief, niet gearchiveerd, `hide_from_webshop` aan, met btw-categorie | Backoffice, product openen |
| Plafond en looptijd | Bewust gekozen plafond en einddatum; codes gelden altijd 90 dagen vanaf uitgifte | Admin, campagne |
| Publieke route | Webshophost in `GIFT_PUBLIC_CAMPAIGNS_JSON` met juiste tenant, campagne en website-origin | OPERATIONS.md, env-tabel |
| Broadcast (cadeaumail) | Postmark-stream en server van deze bakkerij in `NEWSLETTER_BROADCAST_ROUTES_JSON` | idem |
| Doorgeven en doorgeefmail | `GIFT_REFERRAL_ROUTES_JSON` en `GIFT_SHARE_BLOCK_ROUTES_JSON` met dezelfde route; ook in `/app/.env.cron` | idem; leeg = doorgeven dicht, dat is een bewuste NO-GO voor doorgeven |
| Mailgrondslag vriendmail en doorgeefmail | Juridische/providercheck gedaan of door de productowner bewust open gelaten, met datum | Hoofdplan, "Bewust open" |
| Private gateway en website | Website-stack hangt aan het gatewaynetwerk; een aanmelding via de website komt aan | OPERATIONS.md, "Private cadeaugateway" |
| Privacy | Geen code of token in `docker logs`, Caddy-accesslog en Sentry (redactie specs 39/40 gedeployd) | Na een testaanmelding: `docker logs` doorzoeken op het codeprefix |
| Tests | Volledige suite groen, plus de PostgreSQL-races (`gifts.tests_campaign_concurrency` e.a.) | Hoofdplan, Commit-voortgang |
| Feature-server-E2E | Aanmelden, bevestigmail, klik, cadeaumail, EUR 0-bestelling, doorgeefmail na ophalen, echte mail op een testadres | Plan; lokale tests vervangen dit niet |

Eén NO-GO = niet activeren. Open bewijs betekent niet gereed.

### Stap 2: Campagne aanmaken (uitgeschakeld)

Backoffice-host van de bakkerij, `/admin/gifts/giftcampaign/add/`. Vul naam, slug, product,
plafond (`issuance_limit`), start en einde in en laat "actief" uit. Opslaan logt
`gift_campaign_created`. Noteer het campagne-ID: dat is de `campaign_id` in de env-JSON.

### Stap 3: Env inrichten en deployen (productowner, rood)

Binding en routes met dit campagne-ID in de sops-env zetten en deployen volgens
OPERATIONS.md. Pas daarna kan stap 4 slagen.

### Stap 4: Activeren

Admin, campagne openen, "actief" aan, opslaan. Weigert de admin, dan staat de reden erbij
(zie stap 1). Gelukt = `gift_campaign_activated` in het activiteitenlog.

### Stap 5: Pauzeren, hervatten, verlengen, plafond

- **Pauzeren**: "actief" uit (`gift_campaign_paused`). Stopt nieuwe aanmeldingen (neutraal
  antwoord, geen mail), doorgeven en nieuwe doorgeefmails. Uitgegeven codes blijven werken tot
  hun eigen vervaldatum, ook in de checkout.
- **Hervatten**: "actief" aan. Doorgeefmails die tijdens de pauze bleven liggen, gaan bij de
  volgende cronrun alsnog (geen ondergrens op de afhaaldatum).
- **Verlengen**: einddatum later zetten (`gift_campaign_updated`). Verlengt geen bestaande
  codes; die houden hun 90 dagen.
- **Plafond**: `issuance_limit` telt aanmeldingen én doorgegeven cadeaus. Verlagen onder het
  aantal uitgegeven rechten stopt nieuwe uitgifte, trekt niets in.
- **Product wisselen**: geldt alleen voor nieuwe rechten; oude rechten houden hun product.

### Stap 6: Doorgeefmail-run controleren

Wat de cron vandaag zou plannen, met dezelfde env als de cron (productowner, rood):

```
ssh deploy@prod-server 'docker exec bakery-platform-cron-1 /app/scripts/run_cron_command.sh send_gift_forward_mails --dry-run'
```

Verwacht: per recht een regel `[DRY RUN] Doorgeefmail voor cadeaurecht <id>` en daarna
`Doorgeefmails gepland: 0`. Geen regels terwijl je er wel verwacht: controleer dat de order op
klaar/opgehaald staat, de afhaaldatum twee dagen terug ligt, het recht nog niet is doorgegeven,
de campagne actief is en de routes in `/app/.env.cron` staan.

Na de echte run (10:05), read-only:

```
printf "SELECT count(*) FILTER (WHERE sent_at IS NOT NULL) AS verstuurd, count(*) FILTER (WHERE sent_at IS NULL) AS open FROM gifts_giftdelivery WHERE tenant_id = 1 AND delivery_key LIKE 'gift:forward:%%' AND created_at > now() - interval '1 day';\n" | ssh deploy@prod-server './claude-ro.sh'
```

`open` hoort binnen enkele minuten 0 te zijn. Blijft hij staan: een intern runbook (niet in de open-source-uitgave).

## Verificatie

```
printf "SELECT id, tenant_id, is_active, product_id, issuance_limit, ends_at FROM gifts_giftcampaign;\nSELECT action, created_at FROM core_activitylog WHERE action LIKE 'gift_campaign_%%' ORDER BY created_at DESC LIMIT 5;\n" | ssh deploy@prod-server './claude-ro.sh'
```

Verwacht: de campagnerij met de gekozen stand en de laatste beheeractie bovenaan. Daarna één
testaanmelding via de website met een eigen testadres: eerst komt de bevestigmail (zonder code);
na de klik daarin de cadeaumail, met de code erin.

## Rollback

### Stap 1: Campagne pauzeren

Eerste en meestal enige stap: "actief" uit in de admin (stap 5). Direct effect, geen deploy,
bestaande codes en orders blijven werken.

### Stap 2: Release terugdraaien (productowner, rood)

Volgens een intern runbook (niet in de open-source-uitgave), Rollback (revert plus `make deploy-prod`). Voor
het cadeauwerk na v2.92.0 geldt: geen nieuwe migraties, dus terug naar v2.92.0 raakt geen
data. Rechten, codes, orderbindingen en `GiftDelivery`-markeringen blijven staan en werken in
v2.92.0 gewoon. Nooit terug naar een versie vóór v2.92.0 (de `gifts`-app bestaat daar niet;
migraties zijn onveranderlijk).

### Stap 3: Alleen doorgeven dichtzetten (productowner, rood)

`GIFT_SHARE_BLOCK_ROUTES_JSON` leeg (geen doorgeefmail) of ook `GIFT_REFERRAL_ROUTES_JSON` leeg
(geen doorgeven), deployen. Aanmelden en bestellen lopen door.

## Waarschuwingen

- **Niet** het cadeauproduct archiveren of inactief zetten zolang er geldige codes zijn: de
  checkout weigert dan elke code ("niet beschikbaar"). Pauzeer de campagne in plaats daarvan.
- **Niet** rechten verwijderen of in de database aanpassen; de admin voor rechten is bewust
  alleen-lezen. Er is geen intrekknop voor één code.
- **Controleer** na elke env-wijziging ook `/app/.env.cron`: de cron ziet alleen de whitelist.
- Let op: pauzeren houdt ook doorgeven en doorgeefmails tegen; na hervatten volgt de inhaalrun.

### Bij een lek

- **Eén code of maillink gedeeld** (bijvoorbeeld op sociale media): een code is één broodje,
  één keer. Er is geen intrekknop; laat hem lopen, of pauzeer bij misbruik op schaal.
  Een gelekte bestellink (checkouttoken) vult bij het bestellen naam en e-mailadres van de
  eigenaar voor; een doorgeeflink toont zijn voornaam en kan hooguit één doorgave doen.
  Een getypte code onthult nooit gegevens.
- **Codes of tokens in logs of Sentry**: controleer eerst of de redactie van specs 39/40 op
  prod staat. Verwijder de betreffende Sentry-events en logs. Tokens zijn ondertekend met
  `SECRET_KEY` (salt `hlw-gift-mail-v1.<doel>`) en vervallen na 90 dagen; alles tegelijk
  ongeldig maken kan alleen door `SECRET_KEY` te roteren, en dat breekt ook alle sessies en
  andere ondertekende links. Alleen met de productowner besluiten.
- **Database gelekt**: codes staan versleuteld (`EncryptedCharField`) plus een digest;
  tokens staan nergens opgeslagen. Behandel het als
  datalek volgens de gewone procedure; pauzeer de campagne tot het is uitgezocht.

## Bronnen

- `docs/features/broodje-als-cadeautje.md` - gedrag, mailcontract, gateway, redactie
- `docs/reference/OPERATIONS.md` - cron, env-vars en private gateway per omgeving
- `docs/plans/…` - stand, open punten en besluiten
- `gifts/services/campaign_admin.py` - activeringsvoorwaarden en beheerlog
- `gifts/management/commands/send_gift_forward_mails.py` - doorgeefcron en `--dry-run`
