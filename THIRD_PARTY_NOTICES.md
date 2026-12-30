# Notices voor meegeleverde fonts en browserbibliotheken

Dit bestand beschrijft de hieronder genoemde distributiebestanden. Het kiest geen licentie
voor MadeFlow en geeft geen rechten op merknamen, foto's of overige projectinhoud.
Python-/systeemafhankelijkheden hebben eigen licenties in hun distributies; deze lijst is
nog geen volledige software bill of materials of vrijgave van een openbaar pakket.

## Fonts

| Bestanden | Licentie en bron |
|---|---|
| `static/fonts/PlusJakartaSans-*.ttf` | [SIL OFL 1.1](static/fonts/PlusJakartaSans-OFL.txt), Copyright 2020 The Plus Jakarta Sans Project Authors, Tokotype. [Bronnen en formaatconversie](static/fonts/README.md). |
| `static/fonts/madeflow/DMSans.ttf` | [SIL OFL 1.1](static/fonts/madeflow/DMSans-OFL.txt), DM Sans Project Authors. [Google Fonts bron](https://github.com/google/fonts/tree/db50662ac42c361aa77afeef89ae2e6e2298e2ab/ofl/dmsans). |
| `static/fonts/madeflow/Fraunces.ttf`, `static/landing/fonts/fraunces-*.woff2` | [SIL OFL 1.1](static/fonts/madeflow/Fraunces-OFL.txt), Fraunces Project Authors. [Google Fonts bron](https://github.com/google/fonts/tree/ac502d8eff76ef4d9477cdcc8ef7d0c84fde5372/ofl/fraunces). |
| `static/landing/fonts/outfit-*.woff2` | [SIL OFL 1.1](static/landing/fonts/Outfit-OFL.txt), Outfit Project Authors. [Google Fonts bron](https://github.com/google/fonts/tree/29e94d990c84a54f83644e7c43f42dfc9e1a4ac7/ofl/outfit). |

De volledige copyright- en licentieteksten blijven bij de bestanden. De landingfonts zijn
Google Fonts WOFF2-subsets (Fraunces v38, Outfit v15); de TTF's onder `madeflow/` zijn
ongewijzigde variabele fonts uit de genoemde broncommits.

## Browserbibliotheken

- **Alpine.js en Collapse 3.14.8:** [MIT](static/vendor/licenses/alpine-3.14.8-MIT.txt),
  Caleb Porzio and contributors. Alpine bevat Vue reactivity/shared 3.1.5:
  [Vue MIT](static/vendor/licenses/vue-3.1.5-MIT.txt), Evan You.
- **htmx 2.0.4:** [0BSD](static/vendor/licenses/htmx-2.0.4-0BSD.txt), Big Sky Software en
  contributors. `dist/htmx.min.js` uit het npm-pakket `htmx.org@2.0.4`; alleen een afsluitende
  regelovergang is lokaal toegevoegd. Het upstream-bestand zonder die regelovergang heeft
  sha384 `HGfztofotfshcF7+8n44JQL2oJmowVChPTg48S+jvZoztPfvwD79OC/LTtG6dMp+` (gelijk aan de
  SRI-hash in de htmx-documentatie bij v2.0.4).
- **PostHog 1.386.6, array.full.no-external:** de [volledige pakketlicentie](static/vendor/licenses/posthog-1.386.6-LICENSE.txt)
  bevat Apache-2.0 en de door upstream opgenomen componentnotices. Copyright Posthog/Hiberly,
  Mixpanel en overige rechthebbenden zoals letterlijk vermeld. Alleen de afsluitende
  `sourceMappingURL`-regel is lokaal verwijderd.
- **Sentry 8.55.2, bundle.replay:** [MIT](static/vendor/licenses/sentry-8.55.2-MIT.txt),
  Sentry en contributors. Alleen de afsluitende `sourceMappingURL`-regel is lokaal verwijderd.
  De hieronder genoemde componentnotices horen eveneens bij deze bundel.

## In Sentry opgenomen componenten

- rrweb, rrweb-snapshot en rrdom 2.31.0: [oorspronkelijke en Sentry MIT-teksten](static/vendor/licenses/rrweb-2.31.0-MIT.txt).
- fflate 0.8.1 in de compressieworker: [MIT](static/vendor/licenses/fflate-0.8.1-MIT.txt).
- Google web-vitals, de door Sentry 8.55.2 onderhouden afgeleide versie:
  [Apache-2.0](static/vendor/licenses/web-vitals-4.2.4-Apache-2.0.txt).
  Copyright 2020, 2022, 2024 Google LLC. Sentry heeft onder meer BFCache- en herhaalde
  rapportagelogica aangepast. De [vendoring-notities](https://github.com/getsentry/sentry-javascript/blob/8.55.2/packages/browser-utils/src/metrics/web-vitals/README.md)
  noemen in de changelog de overstap naar 4.2.4; de oude versie in de kop is verouderd.
- TraceKit-afgeleide stackparser: [de originele notice in Sentry 8.55.2](static/vendor/licenses/tracekit-Sentry-8.55.2-MIT.txt).
- Angular-afgeleide History API-controle: [de originele notice in Sentry 8.55.2](static/vendor/licenses/angular-Sentry-8.55.2-MIT.txt).
- Sucrase-afgeleide polyfills: [MIT](static/vendor/licenses/sucrase-MIT.txt) en [AUTHORS](static/vendor/licenses/sucrase-AUTHORS.txt),
  broncommit `265887868966917f3b924ce38dfad01fbab1329f`.

## Merken en keurmerken

De volgende beelden zijn merken van derden. Ze staan in het pakket om een betaalwijze of
keurmerk aan te duiden en vallen niet onder de AGPL; de rechten blijven bij de merkhouder.
Gebruik ze alleen waarvoor ze bedoeld zijn en volgens de voorwaarden van de merkhouder.

| Bestand | Merk en houder |
|---|---|
| `static/img/payment/ideal-mark.png`, `static/img/payment/ideal-wero.png` | iDEAL en Wero, merken van Currence iDEAL B.V. en de European Payments Initiative; alleen tonen als de bakkerij deze betaalwijze aanbiedt. |
| `static/img/payment/bitcoin-logo.png`, `static/img/payment/bitcoin-mark.png`, `static/img/payment/bitcoin.svg` | Bitcoin-logo, door de makers vrijgegeven voor algemeen gebruik. |
| `static/img/eu-biologo.jpg` | Biologisch logo van de Europese Unie; alleen voor producten die volgens de EU-regels biologisch gecertificeerd zijn. |

## Het merk MadeFlow

De naam MadeFlow en het logo (`static/landing/img/madeflow-logo*.{png,svg}`) zijn het merk van
dit project. Ze zitten in het pakket zodat de software zich als MadeFlow toont, maar vallen
niet onder de AGPL. Een aangepaste versie die je als eigen dienst aanbiedt, geef je een eigen
naam en beeld.

## Foto's

De broodfoto's onder `static/img/defaults/`, `static/img/styleguide/` en
`static/img/gifts/` zijn eigen werk van de projecteigenaar. `hero-default.jpg` is een
gegenereerd kleurverloop.

## Bekende beperking van dit overzicht

De bundels van Sentry en PostHog zijn ongewijzigd overgenomen van de makers en vallen onder
hun eigen licenties, die hierboven staan. In zo'n bundel zit ook code van anderen die de
maker zelf heeft opgenomen. Dit overzicht noemt wat de makers daarover vermelden; het is geen
eigen onderzoek naar elk ingesloten onderdeel. Twee gevallen waar de bron minder precies is:

- De debounce-helper in Sentry Replay noemt lodash.debounce als basis, zonder versie. De
  [Lodash 4.17.21-notice](static/vendor/licenses/lodash-4.17.21-LICENSE.txt) is daarom als
  aanvullende vermelding bijgevoegd.
- De URL-parser verwijst naar [RFC 3986 appendix B](https://www.rfc-editor.org/rfc/rfc3986#appendix-B).

Zie je een onderdeel dat hier ontbreekt of verkeerd vermeld staat, meld het dan via een issue.
