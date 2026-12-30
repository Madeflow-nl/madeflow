# Contactformulier op de tenant-site

## Wat het doet

Een bezoeker die op de site van de bakkerij een contactblok tegenkomt, kan daar
een bericht achterlaten: naam, e-mailadres en de vraag. Het bericht komt bij de
bakker in de mail, en zij kan er rechtstreeks op antwoorden.

## Waarom het bestaat

Het contactblok toonde alleen gegevens. Voor de bezoeker die geen telefoon wil
pakken is dat een doodlopende weg. De losse statische site van Korenschoof had
er een eigen formulier-service voor; MadeFlow heeft de mailweg al, dus die is
hier niet nodig.

## Waar de code leeft

- `shop/models.py` → `ContactBericht`, tenant-scoped, met `afgehandeld`-vlag.
- `shop/forms.py` → `ContactBerichtForm`, met honeypot en het `terug`-pad.
- `shop/services/contact.py` → `opslaan_en_mailen()`.
- `shop/views/contact.py` → `contact_versturen`, POST-only, met ratelimit.
- `templates/emails/contact_bericht_bakker.html` → de mail aan de bakker.
- `templates/webshop/thema/_secties.html` → het formulier in het contactblok.
- `pages/views.py` → geeft het formulier mee wanneer er een contactblok op de
  pagina staat; `pages/services.py` → `heeft_contactblok()` bepaalt dat, zodat
  een pagina zonder contactblok het formulier niet voor niets opbouwt.

## Hoe spam buiten blijft

Twee lagen, dezelfde als bij de workshop-aanvraag
(`docs/features/workshop-aanvraag.md`):

1. **Honeypot**: een verborgen veld `website` dat een mens nooit invult. Is het
   gevuld, dan wordt het bericht geweigerd.
2. **Ratelimit**: vijf berichten per uur per IP-adres (`django_ratelimit`).

Bewuste keuze om hier geen CAPTCHA te zetten: dat kost elke echte bezoeker
moeite om een probleem tegen te houden dat deze twee lagen al grotendeels
afvangen. Loopt het toch vol, dan is Turnstile de volgende stap; dat staat al in
de codebase (`turnstile_site_key`).

## Hoe je het test

```
python manage.py test shop.tests_services_contact shop.tests_contact_view
```

- `test_een_mislukte_mail_laat_het_bericht_staan` - het record is leidend.
- `test_zonder_adres_wordt_er_niet_gemaild_maar_wel_bewaard` - een bakkerij
  zonder mailadres verliest de vraag niet.
- `test_een_vreemde_bestemming_wordt_genegeerd` - de open redirect.
- `test_gevulde_honeypot_is_spam`.

## Wat je hier niet moet doen

- **Niet** het `terug`-pad zonder controle volgen. Dat veld komt van de
  bezoeker; zonder `url_has_allowed_host_and_scheme()` is het een open redirect
  en daarmee een phishing-ingang. Bij een ongeldig formulier landen we daarom op
  de homepage in plaats van op een pad dat nooit gevalideerd is.
- **Niet** het bericht alleen mailen zonder het op te slaan. Een mailprobleem
  laat de bezoeker denken dat het bericht is aangekomen, terwijl de bakker niets
  heeft; het record is de bron van waarheid.
- **Niet** het antwoordadres op de bakker zetten. Reply-to is de afzender, zodat
  antwoorden gewoon werkt.
- Let op: de view is POST-only. Het formulier hoort bij een blok op een pagina,
  er is geen losse contactpagina om op te landen.
