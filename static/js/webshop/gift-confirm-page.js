/**
 * Bedankpagina na de klik in de bevestigmail (/cadeau/aangemeld/).
 * Zie docs/features/broodje-als-cadeautje.md "Aanmelden in twee stappen".
 *
 * gift-link.js heeft het token al uit de adresbalk gehaald (vóór telemetrie);
 * dit script bewaart het per tabblad (herladen werkt) en doet één POST naar
 * /cadeau/bevestig/ met CSRF. De server is idempotent en fail-closed.
 *
 * Middenweg tegen linkscanners (besluit 30 sep 2026): meldt de browser zich als
 * geautomatiseerd (navigator.webdriver), dan eerst de knop "Ja, ik meld me aan"
 * en pas een echte klik (isTrusted) bevestigt. Een verborgen tabblad wacht tot
 * het zichtbaar wordt. Een GET of een scanner zonder JavaScript bevestigt nooit.
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
(function () {
  'use strict';

  var STORE_KEY = 'gift_confirm_page';
  var STATES = ['busy', 'done', 'ask', 'invalid', 'error', 'unsubscribed', 'full'];
  var root = document.querySelector('[data-gift-confirm]');
  var link = window.GiftLink;
  if (!root || !link) return;

  function store(value) {
    try {
      if (value) window.sessionStorage.setItem(STORE_KEY, value);
      return window.sessionStorage.getItem(STORE_KEY) || '';
    } catch (e) { return value || ''; }
  }

  function show(name) {
    STATES.forEach(function (state) {
      var el = root.querySelector('[data-state="' + state + '"]');
      if (el) el.hidden = state !== name;
    });
  }

  function automated() {
    try { return navigator.webdriver === true; } catch (e) { return false; }
  }

  var token = store(link.pageConfirmToken());
  var busy = false;

  function send() {
    if (busy) return;
    busy = true;
    show('busy');
    var ensureCookie = link.csrfToken(document)
      ? Promise.resolve()
      : window.fetch(link.CONFIRM_URL, { method: 'GET', credentials: 'same-origin' });
    ensureCookie
      .then(function () {
        return window.fetch(link.CONFIRM_URL, {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': link.csrfToken(document) },
          body: JSON.stringify({ token: token })
        });
      })
      .then(function (res) {
        if (res.status >= 200 && res.status < 300) return show('done');
        if (res.status === 409) return show('unsubscribed');
        if (res.status === 410) return show('full');
        show(res.status >= 400 && res.status < 500 && res.status !== 429 ? 'invalid' : 'error');
      }, function () { show('error'); })
      .then(function () { busy = false; });
  }

  function onClick(event) {
    if (event && event.isTrusted === true) send();
  }

  var buttons = root.querySelectorAll('[data-confirm-send]');
  for (var i = 0; i < buttons.length; i++) buttons[i].addEventListener('click', onClick);

  if (!token || !window.fetch) { show('invalid'); return; }
  if (automated()) { show('ask'); return; }
  if (document.visibilityState && document.visibilityState !== 'visible') {
    show('busy');
    var onVisible = function () {
      if (document.visibilityState !== 'visible') return;
      document.removeEventListener('visibilitychange', onVisible);
      send();
    };
    document.addEventListener('visibilitychange', onVisible);
    return;
  }
  send();
})();
