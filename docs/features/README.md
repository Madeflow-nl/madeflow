# Feature-documenten

Een feature-document beschrijft één afgebakend stuk werk of functionaliteit in MadeFlow: wat het doet, waarom het bestaat, waar de code leeft, hoe je het test, en wat je er expliciet niet moet doen. Het is géén tutorial, geen marketing, en géén lang verhaal. Halve A4 is de norm.

## Doel

Een nieuwe ontwikkelaar (of een toekomstige versie van jezelf) moet binnen twee minuten kunnen zien waar een feature leeft en wat de bekende valkuilen zijn. Dat voorkomt dat je elke keer opnieuw de code moet doorspitten om hetzelfde uit te zoeken.

Feature-docs zijn verplicht voor elke nieuwe feature of significante wijziging, conform `docs/WERKWIJZE.md` Definition of Done. Zie ook het `feature-doc co-commit` hook uit `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 0.4.

## Wanneer wel, wanneer niet

**Wel een feature-doc**:
- Nieuwe feature (bijv. tekst-op-product, bestelbevestigingsmail, klant-self-service)
- Significante wijziging aan een bestaande feature (bijv. shipping fee via Form + Service refactor)
- Nieuw management command of tooling met eigen gedrag (bijv. copy_tenant_content)

**Geen feature-doc**:
- Bugfix die geen gedragswijziging is (bijv. typo, null check)
- Cleanup-commits die code verplaatsen zonder gedrag te wijzigen
- Refactor die een bestaand feature-doc niet verandert

## Format

Zie `TEMPLATE.md` voor het skelet. Minimaal vereiste secties:

1. **Wat het doet** - 1-3 zinnen, gebruiker-perspectief
2. **Waarom het bestaat** - het probleem dat het oplost
3. **Waar de code leeft** - lijst van files met hun rol
4. **Hoe je het test** - test commando en test namen
5. **Wat je hier niet moet doen** - bekende valkuilen en scope-grenzen

## Naamconventie

Bestandsnaam is `kleine-letters-met-streepjes.md`, bij voorkeur feature-specifiek zonder "feature" in de naam. Bijv. `order-prefix-instelling.md`, niet `feature-order-prefix.md`.

## Bestaande feature-docs

Voor een actuele lijst: `ls docs/features/*.md`. De onderstaande snapshot is een handvol vroege voorbeelden om uit te kopiëren; nieuwere docs hoeven hier niet expliciet vermeld te worden om geldig te zijn.

Vroege snapshot (april 2026), nuttig als format-voorbeeld:

- [`bestelproces-verzendkosten.md`](bestelproces-verzendkosten.md) - Shipping fee via `ShippingFeeForm` en `update_shipping_fee` service (dry-run 1)
- [`order-prefix-instelling.md`](order-prefix-instelling.md) - Bestelprefix editable in bedrijf settings (dry-run 2)
- [`tekst-op-product.md`](tekst-op-product.md) - `allows_custom_text` + `custom_text_fee` velden op Product, DRF Serializer pad (dry-run 3)
- [`copy-tenant-content.md`](copy-tenant-content.md) - Management command voor feature server seeding vanaf prod tenant
- [`besteltijd-override.md`](besteltijd-override.md) - Besteltijd (cutoff-tijd + dagen vooraf) afwijkend per klantgroep/klant + product-ondergrens, cascade via `get_effective_cutoff`
- [`snelstart-koppeling.md`](snelstart-koppeling.md) - SnelStart boekhoudkoppeling: relatie-dedup, token-TTL + 401-retry, metadata-cache, geleide connect-flow (Alpine), grootboek-mapping dagomzet
- [`boekhouding-instellingen-tab.md`](boekhouding-instellingen-tab.md) - Apart Boekhouding-settings-tab: verhuisde boekhoudkoppeling + provider-brede grootboek-mapping-editor (fail-closed) + SnelStart auto-match-parity
- [`boekhoudwizard.md`](boekhoudwizard.md) - Eén wizard van negen stappen voor elk boekhoudpakket: voorstellen uit het standaard rekeningschema, inrichtingsstekker per pakket, boekhouderlink, bitcoin en fooi in de geldstap (ontwerp)
- [`zelfbediening-systeemrekeningen.md`](zelfbediening-systeemrekeningen.md) - Self-service UI voor vaste systeemrekeningen (1300/1600/kas) in de mapping-editor: onboarding zonder server-shell
- [`agenda-productbeschikbaarheid.md`](agenda-productbeschikbaarheid.md) - Agenda + mandje volgen de productbeschikbaarheid van de kar: rode dagen met reden, conflict-banner, checkout-1B-blokkade, mandje-markering van het botsende product (#19)
- [`digitale-download.md`](digitale-download.md) - Gratis recepten per mail (live v2.114.0): digitaal product met pdf, Bestel gratis, receptmail met voorbeeld en downloadknop
- [`madeflow-postvak.md`](madeflow-postvak.md) - MadeFlow mailcentrum (platform-scope): OutboundMessage-model, verzend-service, superuser-views, Mailgun-webhook met afleverstatus

Recent en groot, als voorbeeld van een feature-doc met live-status en bouwgeschiedenis per bundel:

- [`broodje-als-cadeautje.md`](broodje-als-cadeautje.md) - Een broodje als cadeautje (Korenschoof, live v2.92.0): cadeaucode, EUR 0-bestelling, doorgeefmail, nieuwsbriefkeuze, private gateway

Elk van deze is een goed voorbeeld van het format. Kopieer een bestaande die qua scope lijkt op wat jij bouwt en pas hem aan.

## Co-commit check (hard-fail, actief)

De pre-commit hook `feature-doc-cocommit` (zie `scripts/check_feature_doc_cocommit.sh`) blokkeert elke commit die een `<app>/services/*.py` of `<app>/services.py` bestand wijzigt zonder bijbehorende wijziging in `docs/features/*.md`. De commit faalt dan met uitleg welk service-bestand getroffen is en wat de opties zijn.

**Opties bij een geblokkeerde commit**:

1. **Update een feature-doc** (de normale weg): bewerk een bestaand `docs/features/<naam>.md` dat de gewijzigde feature beschrijft, of maak een nieuw doc uit `TEMPLATE.md`. Stage het mee met je code en commit opnieuw.

2. **Escape met `--no-verify`**: als de service-wijziging bewust geen doc-impact heeft (type hint, docstring fix, interne refactor zonder gedragswijziging), gebruik `git commit --no-verify` en leg in de commit message uit waarom deze wijziging geen feature-doc update vereist. De expliciete uitleg is de audit trail.

**Niet te gebruiken voor**: "ik doe de doc later wel". Dat is precies wat deze hook voorkomt.

Bron: `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 0.4. Trigger-conditie (Tier 1.1 staand + voldoende voorbeeld-docs) is formeel gehaald op 2026-04-09.
