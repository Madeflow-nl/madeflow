/**
 * Code van zes cijfers als zes losse vakjes (tweestaps instellen).
 *
 * Zet een gewoon invoerveld met `data-code-vakjes` om: het veld zelf blijft bestaan (zelfde
 * `name`, nu verborgen) en krijgt steeds de cijfers uit de vakjes, zodat het formulier en de
 * server niets merken. Zonder script blijft het gewone veld staan.
 *
 * - Een cijfer typen vult het vakje en springt naar het volgende.
 * - Backspace in een leeg vakje gaat een vakje terug en wist dat.
 * - Plakken, of de code die de telefoon uit een sms of app aanbiedt, verdeelt zich over de vakjes.
 * - Alles wat geen cijfer is wordt genegeerd.
 */
(function () {
  'use strict';

  var AANTAL = 6;

  function cijfers(tekst) {
    return String(tekst || '').replace(/\D/g, '');
  }

  function zetOm(veld) {
    var label = veld.id ? document.querySelector('label[for="' + veld.id + '"]') : null;
    var naam = label ? label.textContent.trim() : '';
    var groep = document.createElement('div');
    groep.className = 'code-vakjes';
    groep.setAttribute('role', 'group');
    if (naam) groep.setAttribute('aria-label', naam);

    var vakjes = [];
    for (var i = 0; i < AANTAL; i++) {
      var vak = document.createElement('input');
      vak.type = 'text';
      vak.className = 'code-vakje';
      vak.setAttribute('inputmode', 'numeric');
      vak.setAttribute('pattern', '[0-9]');
      // Ruim genoeg voor een geplakte of door de telefoon aangeboden code; die verdelen we zelf.
      vak.maxLength = AANTAL;
      vak.required = true;
      vak.setAttribute('autocomplete', i === 0 ? 'one-time-code' : 'off');
      vak.setAttribute('aria-label', (naam ? naam + ': ' : '') + (i + 1) + '/' + AANTAL);
      vakjes.push(vak);
      groep.appendChild(vak);
    }

    function bewaar() {
      veld.value = vakjes.map(function (v) { return v.value; }).join('');
      groep.classList.toggle('is-vol', veld.value.length === AANTAL);
    }

    /** Zet de cijfers vanaf vakje `start` neer en geeft het vakje terug waar de invoer verder gaat. */
    function verdeel(start, tekst) {
      var reeks = cijfers(tekst).slice(0, AANTAL - start);
      for (var j = 0; j < reeks.length; j++) vakjes[start + j].value = reeks.charAt(j);
      bewaar();
      return vakjes[Math.min(start + reeks.length, AANTAL - 1)];
    }

    vakjes.forEach(function (vak, i) {
      vak.addEventListener('input', function () {
        var tekst = cijfers(vak.value);
        vak.value = '';
        if (!tekst) { bewaar(); return; }
        verdeel(i, tekst).focus();
      });
      vak.addEventListener('keydown', function (e) {
        if (e.key === 'Backspace' && !vak.value && i > 0) {
          e.preventDefault();
          vakjes[i - 1].value = '';
          vakjes[i - 1].focus();
          bewaar();
        } else if (e.key === 'ArrowLeft' && i > 0) {
          e.preventDefault();
          vakjes[i - 1].focus();
        } else if (e.key === 'ArrowRight' && i < AANTAL - 1) {
          e.preventDefault();
          vakjes[i + 1].focus();
        }
      });
      vak.addEventListener('paste', function (e) {
        var tekst = (e.clipboardData || window.clipboardData).getData('text');
        e.preventDefault();
        if (cijfers(tekst)) verdeel(i, tekst).focus();
      });
      vak.addEventListener('focus', function () { vak.select(); });
    });

    var hadFocus = veld.autofocus || document.activeElement === veld;
    var id = veld.id;
    veld.type = 'hidden';
    veld.required = false;
    veld.removeAttribute('autofocus');
    if (id) {
      // Het label blijft naar het eerste vakje wijzen.
      veld.id = id + '_waarde';
      vakjes[0].id = id;
    }
    veld.parentNode.insertBefore(groep, veld);
    if (veld.value) verdeel(0, veld.value);
    if (hadFocus) vakjes[0].focus();
  }

  function start() {
    var velden = document.querySelectorAll('input[data-code-vakjes]');
    for (var i = 0; i < velden.length; i++) zetOm(velden[i]);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
