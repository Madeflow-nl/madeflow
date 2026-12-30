/**
 * Instellingen > Afhaallocaties: rijen "Extra open dagen" toevoegen en verwijderen.
 * Zonder dit script werkt het formulier ook: er staat altijd één lege rij klaar.
 * Zie docs/features/extra-openingsdag.md.
 */
(function () {
  'use strict';

  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

  var teller = 0;

  function leegEnHernoem(rij, prefix) {
    teller += 1;
    var velden = rij.querySelectorAll('input');
    for (var i = 0; i < velden.length; i++) {
      var veld = velden[i];
      var nieuwId = veld.name + '_' + prefix + '_js' + teller;
      var label = rij.querySelector('label[for="' + veld.id + '"]');
      veld.value = '';
      veld.id = nieuwId;
      if (label) label.setAttribute('for', nieuwId);
    }
    var knop = rij.querySelector('[data-extra-remove]');
    if (knop) knop.setAttribute('aria-label', gettext('Deze extra dag verwijderen'));
    return rij;
  }

  function init(blok) {
    var rijen = blok.querySelector('[data-extra-rows]');
    var prefix = blok.getAttribute('data-extra-prefix') || 'x';
    if (!rijen) return;

    blok.addEventListener('click', function (event) {
      var doel = event.target;
      if (!(doel instanceof Element)) return;

      if (doel.closest('[data-extra-add]')) {
        var alle = rijen.querySelectorAll('[data-extra-row]');
        var nieuw = leegEnHernoem(alle[alle.length - 1].cloneNode(true), prefix);
        rijen.appendChild(nieuw);
        var eerste = nieuw.querySelector('input');
        if (eerste) eerste.focus();
        return;
      }

      var weg = doel.closest('[data-extra-remove]');
      if (!weg) return;
      var rij = weg.closest('[data-extra-row]');
      if (!rij) return;
      // De laatste rij blijft staan (leeg), zodat er altijd iets in te vullen is.
      if (rijen.querySelectorAll('[data-extra-row]').length > 1) {
        rij.parentNode.removeChild(rij);
      } else {
        leegEnHernoem(rij, prefix);
      }
    });
  }

  var blokken = document.querySelectorAll('[data-extra-days]');
  for (var b = 0; b < blokken.length; b++) init(blokken[b]);
})();
