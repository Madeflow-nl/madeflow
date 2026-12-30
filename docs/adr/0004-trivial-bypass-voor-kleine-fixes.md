# ADR-0004: Trivial-bypass voor kleine fixes, met expliciete melding

- **Status**: Geaccepteerd
- **Datum**: 2026-05-15
- **Context**: Reflectie aan het einde van het Mollie refund-borging plan (`docs/plans/PLAN_MOLLIE_REFUND_BORGING.md`). Tijdens de dag zijn 11 commits geland op de refund-borging branch, waarvan 6 plan-bookkeeping (resume-gate, plan-update, tripwire-update). Ratio productie:proces was 5:6.

## Context

De werkwijze (`docs/WERKWIJZE.md` en `docs/KOMPAS.md`) schrijft per commit een vaste fase-flow voor:

1. Resume-gate met verificatie-stappen lezen en uitvoeren.
2. Trace zonder wijzigingen.
3. Security en quality trace.
4. Plan voorstellen, akkoord vragen.
5. Implementeren binnen de afgesproken scope.
6. Tests draaien, lint, pre-commit.
7. Commit, plan-update als aparte commit.

Voor security-rakende of structureel-impactvolle wijzigingen is deze discipline precies juist: vandaag werden zo drie reele issues voorkomen (Mollie webhook-aanname empirisch verifieren, klant-mail timing-bug, architecture-baseline groei).

Voor triviale wijzigingen werkt deze flow tegen ons. Voorbeelden uit recente sessies waar de overhead niet in verhouding stond tot het werk:

- Een copy-typo in een mailtemplate.
- Een whitespace-fix in een Python-bestand.
- Een hard-coded URL die naar de juiste tenant moest wijzen, eenmalige tekst.
- Een one-line docstring-correctie.

In deze gevallen voelt Resume-gate als ceremoniality, Trace als overdone, plan-akkoord als ritueel. Het risico is dat developers (zowel mens als Claude) het ritueel stilletjes overslaan om voort te maken, wat de discipline ondermijnt voor de gevallen waar hij wel nodig is.

Een tweede risico is dat plan-bookkeeping-commits de git-log opblazen met meer proces-commits dan productie-commits, waardoor `git log --oneline main..feature` slecht leesbaar wordt voor PR-reviewers.

## Beslissing

### Regel 1: Trivial-bypass voor wijzigingen onder een vast plafond

Een wijziging mag de Trace-, Plan- en Resume-gate-stappen overslaan als alle volgende waar zijn:

1. Diff omvat maximaal 10 regels in maximaal 1 bestand (exclusief blanks en blokken die alleen reformatten).
2. Geen security-rakende laag: geen wijziging in views, forms, serializers, services, models, migraties, settings, of authorization-decorators.
3. Geen UI-rakend: geen wijziging in templates, CSS, of JavaScript anders dan een copy-string.
4. Geen migratie, geen architecture-baseline-bump, geen feature-flag.
5. Niet de eerste commit in een sessie (anders moet de Resume-gate sowieso lopen).

Toegestaan onder trivial-bypass:
- Copy-string in een mailtemplate, docstring, of comment.
- Typo in een log-message.
- One-line fix in een testfixture die niet de assertions raakt.
- Hard-coded test-URL die naar de juiste domein wijst.

### Regel 2: Bypass wordt expliciet gemeld in de commit-message

Een trivial-bypass-commit bevat een footer:

```
trivial-bypass: <reden, 1 regel>
```

Bijvoorbeeld:

```
fix(emails): typo in 2-5 werkdagen kopij annuleer-mail

trivial-bypass: 1-regel copy-fix in template, geen security/UI-impact
```

Zonder de footer is de bypass niet legitiem en moet de volledige flow alsnog gelopen worden.

### Regel 3: Plan-update-commits batchen

Plan-bookkeeping-commits (`chore(plan): plan-update na ...`) mogen worden gebatcht tot één commit per dag of per 2-3 productie-commits, met alle voortgang erin. Niet per individuele productie-commit.

## Alternatieven overwogen

1. **Blijven bij de volledige flow voor elke commit, geen uitzonderingen**. Afgewezen omdat de proces-overhead bij triviale fixes (1-regel typo) zo groot is dat developers het ritueel stilletjes gaan overslaan. Dat ondermijnt de discipline juist voor de commits waar hij wel nodig is. Bewijs: vandaag zat tussen de 11 commits een copy-fix die in volledige flow 7 fasen had moeten doorlopen, terwijl de hele wijziging "Reken op" was.
2. **Helemaal geen discipline voor wijzigingen <X regels**. Afgewezen omdat "klein" subjectief is en zonder expliciete melding wordt elke wijziging "klein" naarmate de tijd vordert. Drift-risico zonder gate.
3. **Lite-flow met alleen Resume-gate, geen Plan**. Afgewezen omdat de Resume-gate de duurste stap is (lezen + verificatie-stappen draaien). Als je toch de Resume-gate doet kun je net zo goed de Trace doen.
4. **Bypass alleen voor docs/comments, niet voor code**. Afgewezen omdat een typo in een log-message of test-helper net zo triviaal is als in een doc-bestand. Onnodige beperking.

## Gevolgen

**Positief**
- Triviale fixes kunnen in minuten ipv tien minuten. Het ritueel staat niet meer in de weg voor copy-typo's.
- Git-log wordt minder vervuild met plan-bookkeeping voor 1-regel-fixes.
- De discipline blijft scherp voor de commits waar hij wel nodig is, omdat hij niet door overdose aan ceremoniality verzwakt raakt.

**Negatief / risico**
- "Trivial" kan misbruikt worden als label voor een grotere wijziging. Een 9-regel-fix in een service-laag kan via deze regel langs Resume-gate sluipen.
- Bypass-footer is een afspraak, geen technische guard. Een vergeten footer is een legitieme bypass die niet getrackt is.
- Plan-bookkeeping-batching kan een eindbalans-commit forceren als je in het midden van de dag wil pauzeren met onafgemaakte plan-status.

**Mitigaties**
- **Hard plafond**: 10 regels, 1 bestand, geen security/UI/migratie. Bij twijfel: volledige flow. Reviewer kan een bypass-commit afkeuren bij PR.
- **Pre-commit hook (toekomstige uitbreiding)**: een hook die diff-stats checkt en bij overschrijding van de plafonds een trivial-bypass-footer weigert. Pas later bouwen, niet nu, om ADR-implementatie niet te blokkeren.
- **Reviewer-discipline**: een PR met bypass-commits hoort die footers visueel te checken. Bij ontbreken: terug naar developer.

## Werkwijze-impact

`docs/WERKWIJZE.md` en `docs/KOMPAS.md` worden bij implementatie van deze ADR aangepast om de trivial-bypass-flow te beschrijven naast de volledige flow. Geen wijziging aan bestaande commit-conventies of pre-commit hooks; alleen een footer-toevoeging.
