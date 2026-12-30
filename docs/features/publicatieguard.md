# Publicatieguard in de ontwikkelwerkwijze

Nieuwe artefacten en eerdere technische selectie worden bij iedere commit/merge
gecontroleerd. Dit voorkomt dat een oude beoordeling stil blijft gelden voor andere
inhoud. Canonieke afspraken: `docs/werkwijze/PUBLICATIEVEILIGHEID.md`.

`audit_checks/publication_review.py` valideert het interne JSON-register en beoordeelt
pad/blob/mode, nieuwe risicobestanden, registratie en volledige releaseselectie.
`audit_checks/publication_guard.py` verbindt dit aan de Git-index of CI-doel-tree.
Het register staat in `docs/audit/open-source-2026-11-05/selection.json`.

## Publicatieveiligheid

Tests gebruiken synthetische bestanden en tijdelijke Git-repositories. Geen provider,
database, decryptie of externe verbinding. Git-vervangrefs en automatische fetch zijn uit.
Een technische retain-beslissing is geen privacy-/rechtenvrijgave. De drie bewijsvelden
privacy, rights en configuration blijven leeg tot een inhoudelijke review ze onderbouwt.
De guard controleert aanwezigheid, geen waarheid of juridische geldigheid van dat bewijs.

## Hoe je het test

`python -m django test tests.test_publication_review tests.test_publication_guard --settings=bakery_backoffice.settings.test --noinput`

- Gewijzigde/verwijderde/beveiligingsmode: oude beoordeling faalt; expliciet pending mag privé.
- Onbekende nieuwe bestanden vereisen registratie; bekende interne plannen blijven toegestaan.
- Nieuwe DB-/key-/env-/auth-/contractartefacten falen, ongeacht een retain-claim.
- Ongeldig register, dubbele keys/paden en onbekende statussen falen gesloten.
- Release vereist actuele retain-selectie, alle drie bewijzen, projectlicentie en geselecteerde licentietekst.
- Index/CI-regressies bewijzen dat ongestagede reparaties geen staged fout maskeren.

Een groene commit betekent private ontwikkelhygiëne. Een groene releasecontrole betekent
uitsluitend dat de machinevoorwaarden kloppen; kandidaatbuild, inhoudsreview en expliciete
publicatietoestemming blijven vereist. Bewust overgeslagen hooks worden niet tegengehouden.
