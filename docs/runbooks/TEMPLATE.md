# [Runbook naam]

## Wanneer

[Onder welke omstandigheden gebruik je deze runbook. Eén tot drie zinnen. Wees specifiek: "bij een Mollie webhook timeout" is beter dan "als er iets met betalingen mis is".]

## Vereisten

- [ ] Toegang tot [host], SSH key werkt
- [ ] [Benodigde credentials of env vars]
- [ ] [Optioneel: branch staat op X, geen uncommitted changes]
- [ ] [Optioneel: backup is gemaakt binnen de laatste N uur]

Check deze eerst. Als een vereiste niet klopt, stop en repareer dat voordat je verder gaat.

## Stappen

### Stap 1: [Wat deze stap doet]

```
concrete commando met expliciete args
```

Uitleg in één zin als het commando niet zelfverklarend is. Wat je verwacht als output: een regel, een exit code, een zichtbaar effect.

### Stap 2: [...]

```
volgend commando
```

### Stap 3: [...]

## Verificatie

Hoe weet je dat het gelukt is:

```
verificatie commando
```

Verwachte output: [concrete regel of waarde]. Als je iets anders ziet, ga naar Rollback.

Optionele browser-check:

- Open [URL] in een browser
- Controleer [specifiek element zichtbaar, bijv. "het dashboard toont vandaag"]

## Rollback

Als de procedure faalt of de verificatie iets anders toont dan verwacht:

### Stap 1: [Eerste rollback actie]

```
rollback commando
```

### Stap 2: [...]

Einddoel: terug naar de staat van voor de runbook begon. Als rollback zelf faalt, escaleer: [wie bellen of waar loggen].

## Waarschuwingen

- **Niet** [specifieke fout die vaak wordt gemaakt]
- **Niet** [andere valkuil]
- **Controleer** [iets dat makkelijk over het hoofd wordt gezien]
- Let op: [subtiele consequentie, bijvoorbeeld "dit herstart de web container waardoor lopende sessies uitloggen"]

## Bronnen

- `docs/reference/OPERATIONS.md` sectie X - achtergrond
- `docs/adr/NNNN-...md` - waarom deze procedure bestaat
- `Makefile` target `deploy-prod` - onderliggende implementatie
