# Repositorysecretguard

## Doel

De repositorysecretguard blokkeert hoogbetrouwbare credentialpatronen voordat ze in git belanden.
Dezelfde scanner controleert lokaal de gestagede tekstbestanden en in CI de volledige tracked tree.
Een vondst toont nooit de gevonden waarde.

Dit vangnet vervangt providerrotatie niet. Bij een echte vondst blijft intrekken of roteren een
eigenaaractie buiten de scanner.

## Aanroep en scope

Pre-commit roept `scripts/check_no_plaintext_secrets.sh` aan met bestandsnamen. De wrapper delegeert
naar `python3 -m audit_checks.secret_guard`.

- Gewone pre-commit: alleen de door pre-commit aangeleverde staged tekstbestanden.
- `pre-commit run --all-files`: alle door pre-commit aangeleverde tracked tekstbestanden.
- Binaire bestanden: defensief overgeslagen; pre-commit filtert daarnaast op `types: [text]`.
- Geen argumenten: groene no-op.
- Een onleesbaar of verdwenen aangeleverd bestand: fail-closed met `[scanner-error]`.

De bestaande mapregels blijven gelden: onder `secrets/` zijn alleen `.gitkeep`, `README.md` en echt
versleutelde `*.env.sops`-bestanden toegestaan.

## Gedetecteerde patronen

De eerste set kiest precisie boven een brede entropiescan:

- Mailgun-keys met een bekende prefix.
- Een 32-teken hexwaarde op een regel die zowel Mailgun- als API-context bevat.
- Headers van private sleutels.
- Hoogbetrouwbare AWS-, GitHub- en Stripe-liveprefixen.

De scanner rapporteert uitsluitend `bestand:regel [patroontype]`. De match en omliggende regel
worden nooit naar stdout of stderr geschreven.

## Synthetische fixtures

Een test of document mag een bewust synthetisch patroon op dezelfde regel toestaan met:

```text
secretguard: allow-synthetic
```

Gebruik deze marker niet voor echte credentials en niet als algemene bestandsallowlist. De regels
voor bestanden onder `secrets/` blijven altijd actief.

## Herstel bij een vondst

1. Kopieer of print de waarde niet.
2. Bepaal via bestand en regel welk providersysteem geraakt kan zijn.
3. Laat de eigenaar het credential intrekken of roteren als geldigheid niet uitgesloten is.
4. Redigeer de huidige tree en controleer staged plus all-files modus opnieuw.
5. Beslis afzonderlijk of een history-rewrite nodig is. Dat is destructief en geen onderdeel van
   een gewone herstelcommit.

Een scannerfout of ontbrekende dekking is `INCOMPLETE`, nooit groen.
