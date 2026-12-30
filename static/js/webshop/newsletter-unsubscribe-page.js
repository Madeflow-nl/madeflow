/**
 * Afmeldpagina nieuwsbrief (/account/mail/afmelden/nieuwsbrief/<token>/).
 * Zie docs/features/afmelden-een-klik.md.
 *
 * De GET muteert niets. Dit script meldt meteen af met één POST naar dezelfde URL
 * (CSRF-token uit het formulier) en toont dan "Je bent afgemeld".
 * Linkscanners (besluit 30 sep 2026, zelfde regel als gift-confirm-page.js): meldt de
 * browser zich als geautomatiseerd (navigator.webdriver), dan blijft de knop staan en
 * telt alleen een echte klik (isTrusted). Een verborgen tabblad wacht tot het zichtbaar
 * wordt. Zonder JavaScript post de knop "Meld mij af" het formulier gewoon zelf.
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
(function () {
  'use strict';

  var STATES = ['start', 'busy', 'done', 'resubscribed', 'invalid', 'error'];
  var root = document.querySelector('[data-newsletter-unsubscribe]');
  if (!root || root.getAttribute('data-state-now') !== 'start') return;
  var form = root.querySelector('[data-unsubscribe-form]');
  if (!form || !window.fetch) return;

  function show(name) {
    STATES.forEach(function (state) {
      var el = root.querySelector('[data-state="' + state + '"]');
      if (el) el.hidden = state !== name;
    });
  }

  function automated() {
    try { return navigator.webdriver === true; } catch (e) { return false; }
  }

  function csrfToken() {
    var input = form.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  var busy = false;

  function send() {
    if (busy) return;
    busy = true;
    show('busy');
    window.fetch(window.location.pathname, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'X-CSRFToken': csrfToken()
      },
      body: 'action=unsubscribe&csrfmiddlewaretoken=' + encodeURIComponent(csrfToken())
    })
      .then(function (res) {
        if (res.status >= 200 && res.status < 300) return show('done');
        show(res.status === 404 ? 'invalid' : 'error');
      }, function () { show('error'); })
      .then(function () { busy = false; });
  }

  function onTrusted(event) {
    if (event) event.preventDefault();
    if (event && event.isTrusted === true) send();
  }

  form.addEventListener('submit', onTrusted);
  var retry = root.querySelectorAll('[data-unsubscribe-retry]');
  for (var i = 0; i < retry.length; i++) retry[i].addEventListener('click', onTrusted);

  if (automated()) return;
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
