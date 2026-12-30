/**
 * Vaste-bestelling optie in de checkout.
 *
 * Safari 14 baseline: geen optional chaining, geen Array.at(), geen
 * crypto.randomUUID(). De eerste checkout-POST is de enige schrijfactie;
 * activering gebeurt uitsluitend server-side na de betaaluitkomst.
 */
(function () {
  'use strict';

  // Teksten in de paginataal (61T004) via de statische catalogus; zonder catalogus blijft alles
  // woordelijk NL. `zin` vult `%(naam)s` via een vervangfunctie, zodat "$&" letterlijk blijft.
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }
  function pgettext(ctx, s) {
    return window.django && typeof django.pgettext === 'function' ? django.pgettext(ctx, s) : s;
  }
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
  }

  // Labels zijn NL-terugval; de checkouttemplate toont de weekdagknoppen in de paginataal.
  var WEEKDAYS = [
    { value: 0, label: 'Ma' },
    { value: 1, label: 'Di' },
    { value: 2, label: 'Wo' },
    { value: 3, label: 'Do' },
    { value: 4, label: 'Vr' },
    { value: 5, label: 'Za' },
    { value: 6, label: 'Zo' },
  ];

  var FREQUENCIES = ['weekly', 'biweekly', 'monthly', 'specific_weekdays', 'custom_interval'];

  // Inloggen vanuit de checkout: na inloggen komt de klant terug op dezelfde dag, locatie
  // en keuze "Vaste bestelling" (?ritme=). Relatief pad, zodat shop_login hem toelaat.
  function loginUrl(date, locationId, frequency) {
    var params = [];
    if (date) params.push('date=' + encodeURIComponent(date));
    if (locationId) params.push('location=' + encodeURIComponent(String(locationId)));
    params.push('ritme=' + encodeURIComponent(FREQUENCIES.indexOf(frequency) !== -1 ? frequency : 'weekly'));
    return '/account/login/?next=' + encodeURIComponent('/bestellen/?' + params.join('&'));
  }

  function addDaysIso(iso, days) {
    var delen = String(iso || '').split('-');
    if (delen.length !== 3) return '';
    var d = new Date(Number(delen[0]), Number(delen[1]) - 1, Number(delen[2]));
    if (isNaN(d.getTime())) return '';
    d.setDate(d.getDate() + days);
    var maand = String(d.getMonth() + 1).padStart(2, '0');
    var dag = String(d.getDate()).padStart(2, '0');
    return String(d.getFullYear()) + '-' + maand + '-' + dag;
  }

  function dateNl(iso) {
    if (!iso) return '';
    var delen = String(iso).split('-');
    if (delen.length !== 3) return '';
    var d = new Date(Number(delen[0]), Number(delen[1]) - 1, Number(delen[2]));
    if (isNaN(d.getTime())) return '';
    // Paginataal (61T004), zoals recurring.js; NL blijft 'nl-NL'.
    var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    var locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    return d.toLocaleDateString(locale, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      year: 'numeric',
    });
  }

  function itemsText(items) {
    var rows = items || [];
    var names = [];
    for (var i = 0; i < rows.length; i++) {
      names.push(String(rows[i].quantity) + 'x ' + rows[i].name);
    }
    if (names.length === 0) return '';
    if (names.length === 1) return names[0] + '.';
    return zin(pgettext('opsomming', '%(reeks)s en %(laatste)s'), {
      reeks: names.slice(0, -1).join(', '),
      laatste: names[names.length - 1],
    }) + '.';
  }

  function rhythmSentence(frequency, intervalDays, startDate) {
    var labels = {
      weekly: gettext('Elke week'),
      biweekly: gettext('Om de week'),
      monthly: gettext('Elke maand'),
      specific_weekdays: gettext('Op de gekozen weekdagen'),
      custom_interval: zin(gettext('Om de %(aantal)s dagen'), { aantal: intervalDays }),
    };
    var label = labels[frequency] || labels.weekly;
    var datum = dateNl(startDate);
    return datum
      ? zin(gettext('%(ritme)s, voor het eerst op %(datum)s.'), { ritme: label, datum: datum })
      : label + '.';
  }

  function createState(options) {
    var opts = options || {};
    var allowsOnAccount = !!opts.allowsOnAccount;
    var directDebitAvailable = !!opts.directDebitAvailable;
    // Gast: geen klant-id, wel de bakkerijpoort open. Alleen incasso, start na de klik in de mail.
    var requiresActivation = !!opts.requiresActivation && !opts.customerId;
    if (requiresActivation) allowsOnAccount = false;
    return {
      enabled: !!opts.canStart,
      customerId: opts.customerId || null,
      requiresActivation: requiresActivation,
      hasValidMandate: !!opts.hasValidMandate && !requiresActivation,
      hasPendingMandate: !!opts.hasPendingMandate && !requiresActivation,
      allowsOnAccount: allowsOnAccount,
      directDebitAvailable: directDebitAvailable,
      // 100% korting: misschien niets te betalen. Pas `nulpadActief` (afhalen en een
      // totaal van nul, zie syncNulpad) zet incasso uit en toont "Niets te betalen";
      // de service toetst het bedrag daarna opnieuw.
      nietsTeBetalen: !!opts.nietsTeBetalen && !requiresActivation,
      nulpadActief: false,
      checked: false,
      frequency: 'weekly',
      weekdayMask: [],
      intervalDays: 7,
      startDate: '',
      startDateEdited: false,
      paymentMethod: !allowsOnAccount && directDebitAvailable ? 'direct_debit' : '',
      // Toestemming voor incasso staat nooit vooraf aan: niet bij laden, niet na
      // opnieuw kiezen. Alleen een klik van de klant zet hem aan.
      consent: false,
      consentError: '',
      weekdays: WEEKDAYS,
      // Een tijdelijke afhaallocatie (met periode) kan geen vaste bestelling dragen.
      locationTemporary: false,
      // Een extra open dag kan geen vaste bestelling dragen: daarna is die weekdag dicht
      // (docs/features/extra-openingsdag.md; de server weigert het ook).
      orderDateExtra: false,

      get available() {
        if (this.locationTemporary || this.orderDateExtra) return false;
        // 100% korting zonder rekening en zonder incasso: alleen als het echt niets kost.
        if (this.nietsTeBetalen && !this.allowsOnAccount && !this.directDebitAvailable &&
            !this.nulpadActief) return false;
        return this.enabled && (!!this.customerId || (this.requiresActivation && this.directDebitAvailable));
      },

      get needsConsent() {
        return this.checked && this.available && this.paymentMethod === 'direct_debit';
      },

      get ritmeZin() {
        return rhythmSentence(this.frequency, this.intervalDays, this.startDate);
      },

      toggle: function (orderDate) {
        this.checked = !this.checked;
        if (!this.checked) {
          this.consent = false;
          this.consentError = '';
        }
        if (this.checked && !this.startDateEdited) this.syncOrderDate(orderDate);
        if (this.checked && !this.allowsOnAccount && this.directDebitAvailable && !this.nulpadActief) {
          this.paymentMethod = 'direct_debit';
        }
      },

      // Aangeroepen bij elke wijziging van vorm of totaal. `gratis`: afhalen met een
      // totaal van nul. Alleen dan geldt het pad zonder incasso; anders gewoon incasso.
      syncNulpad: function (gratis) {
        var actief = this.nietsTeBetalen && !!gratis;
        if (actief === this.nulpadActief) return;
        this.nulpadActief = actief;
        if (actief) {
          this.paymentMethod = '';
          this.consent = false;
          this.consentError = '';
        } else if (!this.allowsOnAccount && this.directDebitAvailable) {
          this.paymentMethod = 'direct_debit';
        }
      },

      // Radiogroep eenmalig/vaste bestelling: alleen omzetten als de gewenste keuze
      // verschilt, zodat de actieve keuze opnieuw aanklikken niets terugdraait.
      choose: function (wantRecurring, orderDate) {
        if (!!wantRecurring !== this.checked) this.toggle(orderDate);
      },

      // Aangeroepen bij elke locatiekeuze. Tijdelijke locatie: keuze terug naar
      // eenmalig, zodat er geen verborgen herhaalwens meegaat.
      syncLocation: function (locations, locationId) {
        var temporary = false;
        for (var i = 0; i < (locations || []).length; i++) {
          if (locations[i].id === locationId) temporary = !!locations[i].is_temporary;
        }
        if (temporary && this.checked) this.choose(false);
        this.locationTemporary = temporary;
      },

      // Aangeroepen bij elke dagkeuze. Extra open dag: keuze terug naar eenmalig,
      // zodat er geen verborgen herhaalwens meegaat.
      syncExtraDay: function (availableDates, orderDate) {
        var extra = false;
        for (var i = 0; i < (availableDates || []).length; i++) {
          var item = availableDates[i];
          if (item && item.date === orderDate && item.extra_open) extra = true;
        }
        if (extra && this.checked) this.choose(false);
        this.orderDateExtra = extra;
      },

      syncOrderDate: function (orderDate) {
        if (!this.checked || this.startDateEdited) return;
        this.startDate = addDaysIso(orderDate, 7);
      },

      markStartDateEdited: function () {
        this.startDateEdited = true;
      },

      toggleWeekday: function (day) {
        var idx = this.weekdayMask.indexOf(day);
        if (idx === -1) {
          this.weekdayMask.push(day);
        } else {
          this.weekdayMask.splice(idx, 1);
        }
      },

      // Terug van inloggen: ?ritme= zet "Vaste bestelling" weer aan met dat ritme.
      applyRhythmFromUrl: function (value, orderDate) {
        if (!value || FREQUENCIES.indexOf(value) === -1 || !this.available) return false;
        this.choose(true, orderDate);
        this.frequency = value;
        return true;
      },

      setConsent: function (value) {
        this.consent = value === true;
        if (this.consent) this.consentError = '';
      },

      // Vóór de betaalkeuze: zonder vinkje bij incasso gaat er niets door en staat
      // de melding bij het vinkje. Retour: mag de checkout verder.
      checkConsent: function () {
        if (this.needsConsent && !this.consent) {
          // Zelfde msgid als DIRECT_DEBIT_CONSENT_REQUIRED (consent.py), in de paginataal (61T031).
          this.consentError = gettext('Vink dit aan om je vaste bestelling te starten.');
          return false;
        }
        this.consentError = '';
        return true;
      },

      buildIntentPayload: function () {
        if (!this.checked || !this.available || !this.startDate) return null;
        var payload = {
          frequency: this.frequency,
          weekday_mask: this.frequency === 'specific_weekdays' ? this.weekdayMask : [],
          interval_days: this.frequency === 'custom_interval' ? this.intervalDays : null,
          start_date: this.startDate,
          payment_method: this.paymentMethod || '',
        };
        if (this.paymentMethod === 'direct_debit') payload.direct_debit_consent = this.consent === true;
        return payload;
      },

    };
  }

  window.CheckoutRecurring = {
    createState: createState,
    itemsText: itemsText,
    loginUrl: loginUrl,
  };
}());
