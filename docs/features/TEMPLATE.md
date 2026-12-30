# [Feature naam]

## Wat het doet
[1-3 zinnen vanuit het perspectief van de gebruiker. Wat ziet hij in de UI, wat gebeurt er als hij op iets klikt, welk probleem wordt opgelost? Vermijd implementatiedetails in deze sectie.]

## Waarom het bestaat
[Het business probleem dat het oplost. Niet de technische trade-off, wel het "waarom bouwen we dit". Als je hier niets kunt opschrijven dat voor een niet-ontwikkelaar begrijpelijk is, is de feature waarschijnlijk niet goed afgebakend.]

## Waar de code leeft
- `app/module.py` → wat dit bestand doet voor deze feature
- `app/forms.py` → welke Form class, welke validatie
- `app/services/xxx.py` → welke service functie, wat zij doet
- `app/views.py` → welke view of viewset
- `templates/...` → welk template, welke Alpine component (indien relevant)
- `app/tests_xxx.py` → welke test klas

Wees specifiek over bestandsnamen en maak duidelijk welke rol elk bestand heeft. Geen uitputtende lijst, wel de belangrijkste raakpunten.

## Publicatieveiligheid
[Beschrijf voorbeeldgegevens, externe configuratie en herkomst/rechten van assets.
Verwijs naar negatieve tests en het beoordelingsregister; benoem open controles.
Volg docs/werkwijze/PUBLICATIEVEILIGHEID.md; N.v.t. vraagt een concrete reden.]

## Hoe je het test
```
python manage.py test app.tests_xxx
```

Test namen:
- `test_happy_path` - [1 zin over wat dit test]
- `test_error_case` - [1 zin]
- `test_tenant_isolation` - [1 zin, als user-data betrokken is]

## Wat je hier niet moet doen
- **Niet** [bekende valkuil 1, bijvoorbeeld: de business rule ook in een ander veld checken, dat hoort in de service]
- **Niet** [valkuil 2, bijvoorbeeld: het veld X toevoegen aan het Y scherm, dat raakt een andere scope]
- **Niet** [valkuil 3, bijvoorbeeld: het bestand X laten groeien boven 400 regels zonder te splitsen]
- Let op: [subtiliteit die niet direct zichtbaar is uit de code, bijvoorbeeld: deze Serializer deelt cross-field validatie met een ander model en een wijziging moet beide raken]

Deze sectie is het belangrijkst. Een feature-doc zonder "wat je hier niet moet doen" sectie is incompleet, want dat is waar de toekomstige fouten zitten.
