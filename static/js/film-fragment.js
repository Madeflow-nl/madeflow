/* Filmfragment: speelt een uitlegfilm af vanaf één stap (docs/features/hulppagina.md).
   Gebruikt door madeflow.nl/hulp/ en het ?-paneel in de backoffice. Een gewone <video> met de mp4 van
   dezelfde host (/media/films/<id>/), geen iframe: X-Frame-Options DENY en de CSP (frame-src) blijven dicht.
   Er speelt er altijd hooguit één; een nieuw fragment sluit het vorige.

   MFFragment.speel(houder, {video, poster, start, titel, url, onder, link})
     houder  element waarin het fragment komt (wordt zichtbaar gemaakt)
     video   mp4-url; start in seconden; url = link naar de hele film op die stap
     onder   tekst onder het beeld; link = tekst van de link (beide al vertaald door de pagina)
     eind    optioneel: stop op deze seconde (een hoofdstuk) en roep dan opEinde() aan
   MFFragment.stop() */
(function () {
  'use strict';
  var huidig = null;

  function stop() {
    if (!huidig) return;
    var v = huidig.querySelector('video');
    if (v) { v.pause(); v.removeAttribute('src'); v.load(); }
    huidig.innerHTML = '';
    huidig.hidden = true;
    var e = new CustomEvent('mf-fragment-stop', { bubbles: true });
    var h = huidig;
    huidig = null;
    h.dispatchEvent(e);
  }

  function speel(houder, o) {
    stop();
    var beeld = document.createElement('div');
    beeld.className = 'mf-fragment__beeld';
    var v = document.createElement('video');
    v.controls = true;
    v.playsInline = true;
    v.setAttribute('playsinline', '');
    v.preload = 'metadata';
    if (o.poster) v.poster = o.poster;
    if (o.titel) v.setAttribute('aria-label', o.titel);
    var start = Math.max(0, Number(o.start) || 0);
    // #t= laat de browser zelf op de goede plek beginnen; currentTime is het vangnet (Safari).
    v.src = o.video + '#t=' + start;
    v.addEventListener('loadedmetadata', function () {
      if (Math.abs(v.currentTime - start) > 0.5) v.currentTime = start;
    }, { once: true });
    if (o.eind) {
      // Een gekozen hoofdstuk: niet doorlopen in het volgende, maar stoppen en de pagina laten kiezen.
      var klaar = false;
      var kijk = function () {
        if (klaar || v.seeking || v.currentTime < o.eind - 0.15) return;
        if (v.currentTime > o.eind + 2) return; // zelf verder gespoeld: dan niet ingrijpen
        klaar = true;
        v.pause();
        if (o.opEinde) o.opEinde();
      };
      v.addEventListener('timeupdate', kijk);
      v.addEventListener('ended', kijk);
    }
    beeld.appendChild(v);

    var onder = document.createElement('div');
    onder.className = 'mf-fragment__onder';
    var t = document.createElement('span');
    t.textContent = o.onder || '';
    onder.appendChild(t);
    if (o.url) {
      var a = document.createElement('a');
      a.href = o.url;
      a.target = '_blank';
      a.rel = 'noopener';
      a.textContent = o.link || '';
      onder.appendChild(a);
    }

    houder.innerHTML = '';
    houder.appendChild(beeld);
    houder.appendChild(onder);
    houder.hidden = false;
    huidig = houder;
    var p = v.play();
    if (p && p.catch) p.catch(function () { /* geen autoplay: de bediening staat klaar */ });
    return v;
  }

  function tijd(s) {
    s = Math.max(0, Math.floor(s || 0));
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }

  window.MFFragment = { speel: speel, stop: stop, tijd: tijd };
})();
