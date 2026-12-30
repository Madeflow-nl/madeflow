/**
 * Herroepen in twee stappen (/herroepen/, docs/features/herroeping.md).
 *
 * Stap 1 zoekt de bestelling op (naam, e-mail, bestelnummer, Turnstile) via
 * /api/herroepen/opzoeken/ en krijgt een kortlevende sleutel terug. Stap 2 kiest de
 * producten (hele bestelling voorgevinkt) en bevestigt via /api/herroepen/bevestigen/.
 * De server toetst alles opnieuw; hier staat alleen de weergave.
 *
 * Patroon [data-stap] + hidden zoals gift-confirm-page.js. Productnamen gaan via
 * textContent, nooit als HTML. Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
(function () {
  'use strict';

  var OPZOEKEN = '/api/herroepen/opzoeken/';
  var BEVESTIGEN = '/api/herroepen/bevestigen/';
  var STAPPEN = ['opzoeken', 'kiezen', 'niets', 'ontvangen'];
  // Teksten via de JS-catalogus van de pagina (75T002); zonder catalogus NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  var ALGEMENE_FOUT = gettext('Dat lukte niet. Probeer het nog een keer.');
  // Zin met waarden (75T007): split/join, zodat een naam met $ of % letterlijk blijft.
  function vul(tekst, waarden) {
    Object.keys(waarden).forEach(function (k) { tekst = tekst.split('%(' + k + ')s').join(waarden[k]); });
    return tekst;
  }
  // Besteldatum in de paginataal, want de zin eromheen is vertaald; NL ongewijzigd.
  function datumLocale() {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    return { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[taal] || 'nl-NL';
  }

  var root = document.querySelector('[data-herroepen]');
  if (!root || !window.fetch) return;

  var stap1 = root.querySelector('[data-stap="opzoeken"]');
  var stap2 = root.querySelector('[data-stap="kiezen"]');
  var hele = stap2.querySelector('[data-hele]');
  var lijst = stap2.querySelector('[data-regels]');
  var sleutel = '';
  var regels = [];

  function toon(naam) {
    STAPPEN.forEach(function (stap) {
      var el = root.querySelector('[data-stap="' + stap + '"]');
      if (el) el.hidden = stap !== naam;
    });
    var kop = root.querySelector('[data-stap="' + naam + '"] .herroepen-titel');
    if (kop) kop.focus();
  }

  function fout(form, tekst) {
    form.querySelector('[data-fout]').textContent = tekst || '';
  }

  function bezig(form, aan, tekst) {
    var knop = form.querySelector('[data-knop]');
    if (!knop.getAttribute('data-tekst')) knop.setAttribute('data-tekst', knop.textContent);
    knop.disabled = aan;
    knop.textContent = aan ? tekst : knop.getAttribute('data-tekst');
  }

  function foutUit(response) {
    return response.json().then(function (data) {
      if (data && data.error) return data.error;
      if (data && data.detail && typeof data.detail === 'string') return data.detail;
      return ALGEMENE_FOUT;
    }, function () {
      return response.status === 403 ? gettext('Te veel pogingen. Probeer het later nog eens.') : ALGEMENE_FOUT;
    });
  }

  function postJson(url, payload) {
    return window.fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
  }

  // ── Stap 2: de regels ──

  function aantalKeuze(regel) {
    var select = document.createElement('select');
    select.className = 'field-input retour-aantal';
    select.setAttribute('aria-label', vul(gettext('Aantal %(naam)s'), { naam: regel.naam }));
    for (var n = regel.max; n >= 1; n--) {
      var optie = document.createElement('option');
      optie.value = String(n);
      optie.textContent = n + ' stuks';
      select.appendChild(optie);
    }
    return select;
  }

  function regelRij(regel) {
    var rij = document.createElement('div');
    rij.className = 'retour-keuze' + (regel.kiesbaar ? '' : ' herroepen-grijs');
    var label = document.createElement('label');
    label.className = 'retour-vink';
    var vink = document.createElement('input');
    vink.type = 'checkbox';
    vink.disabled = !regel.kiesbaar;
    vink.checked = regel.kiesbaar && hele.checked;
    var naam = document.createElement('span');
    naam.textContent = regel.naam;
    label.appendChild(vink);
    label.appendChild(naam);
    rij.appendChild(label);
    if (!regel.kiesbaar) {
      var reden = document.createElement('p');
      reden.className = 'herroepen-hint herroepen-reden';
      reden.textContent = regel.reden_niet_kiesbaar;
      rij.appendChild(reden);
      return rij;
    }
    var select = regel.max > 1 ? aantalKeuze(regel) : null;
    if (select) rij.appendChild(select);
    vink.addEventListener('change', function () {
      if (!vink.checked) hele.checked = false;
      if (select) select.disabled = !vink.checked;
    });
    if (select) select.addEventListener('change', function () {
      if (Number(select.value) !== regel.max) hele.checked = false;
    });
    regel._vink = vink;
    regel._select = select;
    return rij;
  }

  function vulRegels(container, lijstRegels) {
    while (container.firstChild) container.removeChild(container.firstChild);
    lijstRegels.forEach(function (regel) { container.appendChild(regelRij(regel)); });
  }

  hele.addEventListener('change', function () {
    regels.forEach(function (regel) {
      if (!regel.kiesbaar) return;
      regel._vink.checked = hele.checked;
      if (regel._select) {
        regel._select.disabled = !hele.checked;
        if (hele.checked) regel._select.value = String(regel.max);
      }
    });
  });

  function gekozen() {
    var keuze = [];
    regels.forEach(function (regel) {
      if (!regel.kiesbaar || !regel._vink.checked) return;
      var aantal = regel._select ? Number(regel._select.value) : 1;
      keuze.push({ orderregel_id: regel.orderregel_id, aantal: aantal });
    });
    return keuze;
  }

  // ── Stap 1: opzoeken ──

  stap1.addEventListener('submit', function (event) {
    event.preventDefault();
    fout(stap1, '');
    if (!stap1.checkValidity()) {
      fout(stap1, gettext('Vul je naam, het e-mailadres van je bestelling en het bestelnummer in.'));
      return;
    }
    var payload = {
      naam: stap1.naam.value,
      email: stap1.email.value,
      bestelnummer: stap1.bestelnummer.value
    };
    bezig(stap1, true, gettext('Even zoeken'));
    var verstuur = window.TurnstileRetry
      ? window.TurnstileRetry.postJson(OPZOEKEN, payload)
      : postJson(OPZOEKEN, payload);
    verstuur.then(function (response) {
      if (!response.ok) return foutUit(response).then(function (tekst) { fout(stap1, tekst); });
      return response.json().then(toonKeuze);
    }).catch(function () {
      fout(stap1, ALGEMENE_FOUT);
    }).then(function () {
      bezig(stap1, false);
      // Een Turnstile-token werkt één keer: klaarzetten voor de volgende poging.
      var widget = document.querySelector('.cf-turnstile');
      if (widget && window.turnstile && typeof window.turnstile.reset === 'function') {
        window.turnstile.reset(widget);
      }
    });
  });

  function toonKeuze(data) {
    sleutel = data.sleutel;
    regels = data.regels || [];
    var datum = new Date(data.besteldatum + 'T12:00:00');
    root.querySelector('[data-bestelling]').textContent =
      vul(gettext('Bestelling %(nummer)s, besteld op %(datum)s.'), {
        nummer: data.bestelnummer,
        datum: datum.toLocaleDateString(datumLocale(), { day: 'numeric', month: 'long', year: 'numeric' })
      });
    var kiesbaar = regels.filter(function (regel) { return regel.kiesbaar; });
    if (!kiesbaar.length) {
      vulRegels(root.querySelector('[data-regels-niets]'), regels);
      toon('niets');
      return;
    }
    hele.checked = true;
    vulRegels(lijst, regels);
    fout(stap2, '');
    toon('kiezen');
  }

  // ── Stap 2: bevestigen ──

  stap2.addEventListener('submit', function (event) {
    event.preventDefault();
    fout(stap2, '');
    var payload = { sleutel: sleutel, toelichting: stap2.toelichting.value };
    if (hele.checked) {
      payload.hele_bestelling = true;
    } else {
      payload.regels = gekozen();
      if (!payload.regels.length) {
        fout(stap2, gettext('Kies minstens één product om te herroepen.'));
        return;
      }
    }
    bezig(stap2, true, gettext('Even geduld'));
    postJson(BEVESTIGEN, payload).then(function (response) {
      if (!response.ok) return foutUit(response).then(function (tekst) { fout(stap2, tekst); });
      return response.json().then(toonOntvangen);
    }).catch(function () {
      fout(stap2, ALGEMENE_FOUT);
    }).then(function () {
      bezig(stap2, false);
    });
  });

  function toonOntvangen(data) {
    root.querySelector('[data-ontvangen]').textContent = data.ontvangen_op;
    root.querySelector('[data-ontvangen-bestelling]').textContent =
      vul(gettext('Bestelling %(nummer)s.'), { nummer: data.bestelnummer });
    var volgende = data.voor_verzending ? 'voor' : (data.retour ? 'retour' : 'contact');
    Array.prototype.forEach.call(root.querySelectorAll('[data-volgende]'), function (el) {
      el.hidden = el.getAttribute('data-volgende') !== volgende;
    });
    toon('ontvangen');
  }

  Array.prototype.forEach.call(root.querySelectorAll('[data-terug]'), function (knop) {
    knop.addEventListener('click', function () { toon('opzoeken'); });
  });
})();
