/* Backoffice offline lezen: registreert de service worker en toont de offline-balk.
 *
 * Aan als <body data-offline-sw="/offline-sw.js">. Zonder dat attribuut ruimt dit
 * script een eerder geregistreerde worker en zijn kopie op.
 * Zie docs/features/backoffice-offline-lezen.md.
 */
(function () {
  'use strict';

  if (!('serviceWorker' in navigator) || !window.caches) return;

  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  var gettext = window.django && typeof django.gettext === 'function'
    ? django.gettext
    : function (s) { return s; };
  var zin = function (fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  };
  var DATUMTAAL = { nl: 'nl-NL', en: 'en-GB', de: 'de-DE', fr: 'fr-FR' };

  var SW_PAD = '/offline-sw.js';
  var body = document.body;
  var swUrl = body.dataset.offlineSw;

  function wisKopie() {
    return caches.keys().then(function (namen) {
      return Promise.all(namen.filter(function (n) {
        return n.indexOf('mf-offline-') === 0;
      }).map(function (n) { return caches.delete(n); }));
    });
  }

  if (!swUrl) {
    navigator.serviceWorker.getRegistrations().then(function (registraties) {
      registraties.forEach(function (r) {
        var w = r.active || r.waiting || r.installing;
        if (w && new URL(w.scriptURL).pathname === SW_PAD) r.unregister();
      });
    });
    wisKopie();
    return;
  }

  var balk = document.getElementById('offline-balk');
  var tekst = balk ? balk.querySelector('[data-offline-tekst]') : null;
  var bewaardOp = null;

  function tijd(ms) {
    var taal = (document.documentElement.lang || 'nl').slice(0, 2);
    return new Date(ms).toLocaleString(DATUMTAAL[taal] || 'nl-NL', {
      weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
    });
  }

  function toonBalk() {
    if (!balk || !tekst) return;
    var offline = navigator.onLine === false;
    if (!offline && !bewaardOp) {
      balk.hidden = true;
      return;
    }
    var delen = [offline ? gettext('Offline.') : gettext('Geen verbinding met MadeFlow.')];
    if (bewaardOp) delen.push(zin(gettext('Je ziet de bewaarde stand van %(tijd)s.'), { tijd: tijd(bewaardOp) }));
    delen.push((balk.dataset.offlineStaart || gettext('Wijzigen kan pas als je weer online bent.')).trim());
    tekst.textContent = delen.join(' ');
    balk.hidden = false;
  }

  var actief = null;

  function stuur(bericht) {
    var c = navigator.serviceWorker.controller || actief;
    if (c) c.postMessage(bericht);
  }

  navigator.serviceWorker.addEventListener('message', function (event) {
    var data = event.data || {};
    if (data.type === 'mf-offline-stand' || data.type === 'mf-offline-kopie') {
      if (data.bewaard) bewaardOp = data.bewaard;
      toonBalk();
    }
  });

  // De kassa-productbron toonde een bewaarde lijst (bewaard) of is weer bij (null).
  window.addEventListener('mf-offline-kopie', function (event) {
    bewaardOp = (event.detail && event.detail.bewaard) || null;
    toonBalk();
  });

  window.addEventListener('offline', function () {
    toonBalk();
    stuur({ type: 'mf-offline-stand', url: location.href, offline: true });
  });
  window.addEventListener('online', function () {
    bewaardOp = null;
    toonBalk();
    stuur({ type: 'mf-offline-warm' });
  });

  // Uitloggen wist de kopie ook vanuit de pagina; de worker doet het bij de POST zelf.
  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (form && form.getAttribute('action') && new URL(form.action).pathname === '/logout/') {
      stuur({ type: 'mf-offline-wis' });
      wisKopie();
    }
  }, true);

  navigator.serviceWorker.register(swUrl, { scope: '/' }).then(function () {
    return navigator.serviceWorker.ready;
  }).then(function (registratie) {
    actief = registratie.active;
    stuur({ type: 'mf-offline-stand', url: location.href, offline: navigator.onLine === false });
    if (navigator.onLine !== false) stuur({ type: 'mf-offline-warm' });
  }).catch(function () {
    // Geen worker (bijv. privévenster): de backoffice werkt gewoon online.
  });

  toonBalk();
})();
