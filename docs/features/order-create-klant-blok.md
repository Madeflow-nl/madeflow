# Klant kiezen / nieuwe klant in order-create (backoffice + kassa)

Het "Klant"-blok op de twee bestelschermen (backoffice `Nieuwe bestelling` en de
iPad-kassa `Bestelling`-modus) deelt één engine en hetzelfde gedrag.

## Gedeelde service
`customers/services/customer_create.py`:
- `customer_with_email_exists(tenant, email)` - case-insensitief (`email__iexact`);
  lege e-mail telt nooit als bestaand (constraint `unique_customer_email_per_tenant`
  staat lege e-mails toe).
- `create_customer(*, tenant, name, email, phone, actor, request)` - idempotent op
  e-mail, vangt de race met `try/except IntegrityError`, en logt `customer_created`
  (ActivityLog) met de actor. Single-source zodat backoffice en kassa niet driften.

## Twee lagen (ADR-0002)
- **Voordeur** (nette 400/veldfout): backoffice `NewCustomerForm.clean_new_customer_email`
  (`orders/forms.py`, nu een `EmailField`); kassa `PlaceOrderSerializer.validate`
  (`kassa/serializers.py`). Beide weigeren een al bestaand e-mailadres met dezelfde
  tekst: "Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant."
- **Vangnet** (fail-closed tegen de race): `create_customer` in
  `orders/views/order_create.py::_get_or_create_customer` en
  `kassa/services/checkout.py::place_order_for_later` (cashier als actor).

## UI
- Zoekrij toont naam + bedrijf + telefoon + e-mail (disambiguatie bij gelijke
  achternaam). Backoffice `templates/orders/order_create.html` + `static/js/order-create.js`;
  kassa `templates/kassa/bestelling.html` + `static/js/kassa/bestelling.js`.
- Live "bestaat al"-suggestie tijdens het typen van de **e-mail OF telefoon**
  (`checkExisting('email'|'phone')`, 300ms debounce). Match op het BEGIN (prefix):
  e-mail case-insensitief, telefoon op het kale abonnee-nummer. Verschijnt NA het
  telefoonveld zodat de invoervelden niet verspringen (Variant 1; beslis-mockup
  `docs/mockups/order_create_suggestie_positie_2026-06-27.html`).
- **Lijst bij meerdere treffers**: een nummer of e-mail kan bij meerdere klanten horen
  (gezin, zaak). De suggestie toont dáárom ALLE bestaande klanten waarvan het veld het
  begin is, als lijst (`existingMatches`, max 5), elk met 1-tik "Gebruik deze klant"
  (`useExistingCustomer`). Kop: "Deze klant bestaat al" (één) of "Meerdere klanten met
  deze gegevens" (meer).
- **Na een weigering direct zichtbaar** (sinds nov 2026): weigert de voordeur de nieuwe
  klant omdat het e-mailadres al bestaat, dan roept de backoffice na het herstel van de
  invoer (`_restoreSubmittedState`) en de kassa na de 400 met `detail.new_customer_email`
  (de kassa-view nest veldfouten onder `detail`; de kassa toont dan ook die reden in plaats
  van de vage fout) zelf `checkExisting('email')` aan. De suggestie met "Gebruik deze klant" staat er dan meteen
  en het mandje blijft staan; niet eerst zelf naar Bestaande klant en opnieuw zoeken.
- CSS: `.pos-suggestion-head` / `.pos-customer-card.is-suggestion` (+ `.pos-btn-use`, en
  spatie tussen meerdere kaarten) in `static/css/backoffice/pos.css` (pos.css wordt ook
  door de kassa-shell geladen); de kassa-zoekrij-stapeling in
  `kassa/templates/kassa/_shell_styles.html` (`.k-cust-result`).

## Telefoon format-ongevoelig
`core/phone.py::normalize_phone` reduceert een nummer tot het kale NL abonnee-nummer, zodat
`0612345678`, `+31612345678`, `0031612345678` en `06-12 34 56 78` allemaal `612345678`
worden en elkaar matchen. De zoek-API (`customers/views/detail.py::customer_search`) matcht
daarop (separator-strip in de DB + abonnee-kern), dus zowel de gewone "Bestaande
klant"-zoek als de live-suggestie vinden een nummer ongeacht het opgeslagen of getypte
format. De frontend spiegelt dit met `_phoneDigits` in beide JS-bestanden.

## Bewust buiten scope
Geen plaats, laatste-besteldatum of recentheid-sortering in de zoekrij (telefoon +
e-mail volstaan voor disambiguatie).
