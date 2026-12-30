/* ?-knop en hulppaneel per backoffice-scherm (templates/includes/_hulp_scherm.html).
   Openen/sluiten (ook met toets ? en Esc), een stap afspelen in het paneel via MFFragment, meer stappen
   uitklappen, en "Kom je er niet uit?" via het bestaande Support-menu (includes/_whatsapp_support.html).
   De film staat alleen op madeflow.nl (canary); de knop verschijnt pas als de poster daar laadt, zodat
   hij zonder bereikbare film verborgen blijft. docs/features/hulppagina.md */
(function () {
  'use strict';

  function init(knop) {
    var sleutel = knop.dataset.hulpKnop;
    var paneel = document.querySelector('[data-hulp-paneel="' + sleutel + '"]');
    var achter = document.querySelector('[data-hulp-achter="' + sleutel + '"]');
    if (!paneel || !achter || paneel.dataset.klaar) return;
    paneel.dataset.klaar = '1';
    // Naar <body>: kop en toolbar kunnen een transform of overflow hebben (zie het Support-menu).
    document.body.appendChild(achter);
    document.body.appendChild(paneel);

    var fragment = paneel.querySelector('[data-hulp-fragment]');
    var lijf = paneel.querySelector('.hulp-paneel__lijf');
    var F = window.MFFragment;

    paneel.querySelectorAll('[data-tijd]').forEach(function (el) {
      el.textContent = '▶ ' + F.tijd(+el.dataset.tijd) + (el.textContent.trim() ? ' · ' + el.textContent.trim() : '');
    });

    function isOpen() { return paneel.classList.contains('is-open'); }
    // Staat er al een ander venster open (Alpine x-show of hidden)? Dan laat de toets ? het met rust.
    function vensterOpen() {
      return Array.prototype.some.call(
        document.querySelectorAll('[role="dialog"], [aria-modal="true"], .bo-modal-overlay, .support-modal-overlay'),
        function (el) {
          if (el === paneel || paneel.contains(el) || !el.getClientRects().length) return false;
          // Snelpanelen en demovensters staan buiten beeld geparkeerd; alleen wat in beeld staat telt.
          var r = el.getBoundingClientRect(), c = getComputedStyle(el);
          return r.right > 0 && r.bottom > 0 && r.left < innerWidth && r.top < innerHeight &&
            c.visibility !== 'hidden' && +c.opacity > 0;
        }
      );
    }
    function openen() {
      if (isOpen()) return;
      achter.hidden = false;
      paneel.hidden = false;
      paneel.setAttribute('aria-hidden', 'false');
      knop.setAttribute('aria-expanded', 'true');
      requestAnimationFrame(function () {
        paneel.classList.add('is-open');
        achter.classList.add('is-open');
      });
      setTimeout(function () { paneel.querySelector('[data-hulp-dicht]').focus(); }, 60);
    }
    function sluiten() {
      if (!isOpen()) return;
      F.stop();
      paneel.classList.remove('is-open');
      achter.classList.remove('is-open');
      paneel.setAttribute('aria-hidden', 'true');
      knop.setAttribute('aria-expanded', 'false');
      setTimeout(function () { if (!isOpen()) { paneel.hidden = true; achter.hidden = true; } }, 320);
      knop.focus();
    }

    knop.addEventListener('click', function () { if (isOpen()) sluiten(); else openen(); });
    achter.addEventListener('click', sluiten);
    paneel.querySelector('[data-hulp-dicht]').addEventListener('click', sluiten);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && isOpen()) { sluiten(); return; }
      var a = document.activeElement;
      var typt = a && (/INPUT|TEXTAREA|SELECT/.test(a.tagName) || a.isContentEditable);
      if (e.key === '?' && !typt && !isOpen() && !vensterOpen()) {
        e.preventDefault();
        openen();
      }
    });

    /* stappen */
    function markeer(b) {
      paneel.querySelectorAll('.hulp-stap.is-speelt').forEach(function (x) { x.classList.remove('is-speelt'); });
      if (b) b.classList.add('is-speelt');
    }
    paneel.querySelectorAll('[data-hulp-stap]').forEach(function (b) {
      b.addEventListener('click', function () {
        if (b.classList.contains('is-speelt')) { F.stop(); return; }
        var start = +b.dataset.start;
        F.speel(fragment, {
          video: paneel.dataset.video,
          poster: paneel.dataset.poster,
          start: start,
          titel: b.querySelector('b').textContent,
          url: b.dataset.url,
          onder: paneel.dataset.tSpeelt + ' ' + F.tijd(start) + (b.dataset.hoofdstuk ? ' · ' + b.dataset.hoofdstuk : ''),
          link: paneel.dataset.tFilm
        });
        markeer(b);
        lijf.scrollTo({ top: 0, behavior: 'smooth' });
      });
    });
    fragment.addEventListener('mf-fragment-stop', function () { markeer(null); });

    var meer = paneel.querySelector('[data-hulp-meer]');
    if (meer) {
      var rest = paneel.querySelector('[data-hulp-rest]');
      var label = meer.querySelector('span');
      var tekstMeer = label.textContent;
      meer.addEventListener('click', function () {
        var open = rest.hidden;
        rest.hidden = !open;
        meer.setAttribute('aria-expanded', open ? 'true' : 'false');
        label.textContent = open ? meer.dataset.tMinder : tekstMeer;
      });
    }

    /* Kom je er niet uit? Hergebruikt de kanalen van het Support-menu (zelfde log, zelfde modal). */
    var steun = paneel.querySelector('[data-hulp-steun]');
    if (steun) {
      var zichtbaar = false;
      steun.querySelectorAll('[data-hulp-kanaal]').forEach(function (b) {
        var bron = document.querySelector('#support-menu [data-support-channel="' + b.dataset.hulpKanaal + '"]');
        if (!bron) return;
        b.hidden = false;
        zichtbaar = true;
        b.addEventListener('click', function () { sluiten(); bron.click(); });
      });
      steun.hidden = !zichtbaar;
    }
  }

  // Eén klein beeld (de poster) zegt of madeflow.nl de film heeft. Lukt dat niet, dan blijft de knop weg.
  function alsFilmBereikbaar(knop, klaar) {
    var paneel = document.querySelector('[data-hulp-paneel="' + knop.dataset.hulpKnop + '"]');
    var poster = paneel && paneel.dataset.poster;
    if (!poster) return;
    var img = new Image();
    img.onload = function () { if (img.naturalWidth) klaar(); };
    img.src = poster;
  }

  function start() {
    document.querySelectorAll('[data-hulp-knop]').forEach(function (knop) {
      alsFilmBereikbaar(knop, function () {
        init(knop);
        knop.hidden = false;
      });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
