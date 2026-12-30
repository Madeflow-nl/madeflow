# Optionele onderdelen

Niet elke bakkerij gebruikt alles. Dit overzicht zegt per onderdeel of het standaard aan
of uit staat bij een nieuwe bakkerij, en hoe je het aanzet. De schakelaars staan op de
bakkerij zelf (`core/models/tenant.py`).

## Een schakelaar omzetten

Het beheer op `/admin/` (onderdeel Tenants, het blok met de naam van het onderdeel) is alleen
voor een superuser. De beheerder die `make bakkerij` aanmaakt is dat bewust niet. In een eigen
installatie zet je een schakelaar daarom om vanaf de opdrachtregel, met de slug van je bakkerij
en de naam van de schakelaar uit de tabellen hieronder:

```bash
docker compose exec web python manage.py shell -c "from core.models import Tenant; print(Tenant.objects.filter(slug='bakkerij-x').update(oven_screen_enabled=True))"
```

De uitvoer is `1` als de bakkerij gevonden is. Wil je het beheer gebruiken, maak dan eerst een
superuser aan met `docker compose exec web python manage.py createsuperuser`.

## Uitgangspunt

- **Uit betekent dat het onderdeel niet bestaat** voor die bakkerij: de route weigert en er
  draait geen achtergrondtaak voor.
- **Wat een eigen apparaat of een extern account nodig heeft, staat standaard uit.** Een
  verse installatie werkt zonder ovenscherm, printer, boekhoudpakket of betaalaccount.
- **Kassa en pinterminal staan altijd aan.** De pinterminal doet pas iets nadat een
  terminal aan een kassatoestel is gekoppeld; daar hoort geen schakelaar bij.

## Lokale apparaten

| Onderdeel | Schakelaar | Standaard | Aanzetten |
|---|---|---|---|
| Ovenscherm bij de ovens (weekplanning lezen, afgeronde bak melden) | `oven_screen_enabled` | uit | Schakelaar aan, daarna `python manage.py provision_oven_screen issue --tenant <slug> --label <naam>` |
| Print-agent voor pakbonnen en productielijsten | `pakbon_print_enabled` | uit | Schakelaar aan, daarna `python manage.py provision_pakbon_print_agent issue --tenant <slug> --label <naam>` |

Gedrag bij uit:

- aanmelden van een apparaat wordt geweigerd met een melding die de schakelaar noemt;
- een eerder uitgegeven, geldig credential krijgt dezelfde afwijzing als een onbekend
  credential, zonder databasequery;
- de bakkerij valt uit de printbewaking (`check_pakbon_print_runs`) en krijgt dus geen mail
  over een gemiste printronde.

Uitzetten trekt niets in. Zet je de schakelaar weer aan, dan werkt een bestaand apparaat
weer. Definitief afsluiten doe je met `revoke`.

Het apparaat zelf zit niet in dit pakket. De koppeling staat beschreven in
[ovenwekker-productiecockpit.md](ovenwekker-productiecockpit.md) (HTTP-contract en
manifest) en [pakbon-autoprint.md](pakbon-autoprint.md) (agent-script in
`scripts/print_agent/`), zodat je een eigen scherm of printer kunt aansluiten.

Bij de invoering (migratie `core/0103`) kreeg elke bakkerij met een actief apparaat de
bijbehorende schakelaar aan, zodat niets stilviel.

## Modules per bakkerij

| Onderdeel | Schakelaar | Standaard |
|---|---|---|
| Boekhoudkoppeling | `accounting_enabled` | uit |
| Vraagvoorspeller | `forecasting_enabled` | uit |
| Website-thema | `website_theme_enabled` | uit |
| Website zonder bestelknop (ijssalon, lunchroom) | `website_zonder_bestelknop` | uit |
| Automatische deegcap (deegpotten) | `dough_pool_enabled` | uit |
| Automatische incasso | `direct_debit_enabled` | uit |
| Betalen met bitcoin | `bitcoin_enabled` | uit |
| Kortingscodes | `promo_codes_enabled` | uit |
| Cadeaubonnen (kassa en webshop) | `gift_vouchers_enabled` | uit |
| Agenda op de website | `website_agenda_enabled` | uit |
| Biologische administratie (massabalans, trace, certificaten) | `organic_admin_enabled` | uit |
| Winkelvoorraad (scherm Winkelvoorraad nu, tellingen en `/api/v1/winkelstand/`) | `winkelvoorraad_aan` | uit (aan voor `hlw`) |

Winkelvoorraad: uit = geen item in de zijbalk (`MenuItem.module` in `core/navigatie.py`, werkt voor
elk menu-item), niet te vinden in de zoekbalk, en de pagina, de telling en de API geven 404
(`@schakelaar_vereist`). Details: `docs/features/winkelpot.md`.

Agenda op de website: de tab Agenda (website) in Instellingen en de openbare feed
`/api/website/agenda/`. Uit = de tab staat niet in de zijbalk, het adres van de tab stuurt
door naar Uitstraling en de feed geeft 404. Ook het blok "Agenda" in de paginabouwer is dan
niet te kiezen, en een bestaand agenda-blok toont niets.

Cadeaubonnen: aanzetten in Instellingen, Cadeaubonnen; weigert bij Moneybird. Eenmaal aangezet
blijft `gift_vouchers_in_use` aan, ook na uitzetten: verkopen en inwisselen stoppen, maar een bondeel
terugzetten en verkochte bonnen laten vervallen bij een retour blijven werken. Zie
`docs/features/kassa-cadeaubon.md`.

Biologische administratie: de pagina's Massabalans, Trace en Certificaten onder Leveringen.
Uit = de pagina's geven 404, de tabs Massabalans en Trace op Leveringen ontbreken (zie
`core/navigatie.py` `SUBNAV`), en de maandelijkse bevriezing
van de massabalans en de controle op verlopende certificaten slaan de bakkerij over. Inkoop,
leveringen en voorraad blijven werken, en het vinkje "biologisch" op een ingrediënt ook.

Zet de biologische administratie niet uit zolang er bio-certificaten zijn ingevoerd: de
webshop blijft een geldig certificaat tonen, maar de waarschuwing voor een verlopend
certificaat komt dan niet meer.

Bij de invoering (migratie `core/0108`) kreeg elke bakkerij die het onderdeel al gebruikte
de schakelaar aan: met een agenda-item of een agenda-blok voor de agenda, en met een
levering, een bio-certificaat, een bevroren massabalans of een biologisch ingrediënt voor
de biologische administratie.

## Koppelingen met een extern account

Deze onderdelen hebben geen schakelaar: ze werken pas als de sleutels van het externe
account zijn ingevuld, en doen zonder sleutels niets.

- Online betalen en pinnen: de Mollie-sleutel van de bakkerij zelf.
- Mail: zonder provider komt alle mail in de lokale testmailbox, zie
  [zelf-installeren.md](zelf-installeren.md).
- Boekhouding en kassakoppeling: de sleutels van het betreffende pakket als
  omgevingsvariabele in `.env`. De namen staan in `bakery_backoffice/settings/base.py`
  (zoek op `CLIENT_ID`).

## Nieuwe schakelaar toevoegen

Volg het bestaande patroon: een `BooleanField` op de bakkerij met `default=False`, de
controle in de service (niet alleen in de view of het menu), een blok in het beheer, een
regel in dit overzicht en een test die bewijst dat uit ook echt dicht is.
