/**
 * Deur "thuis laten bezorgen": haal vers brood uit het mandje en zeg dat erbij.
 * Plan: (intern plan) De server weigert een postorder met
 * brood toch (order_create); dit voorkomt dat de klant daar pas achter komt.
 * Draait vóór de pagina het mandje leest. Safari 14 baseline: var/function.
 */
(function () {
  'use strict';
  // Melding in de paginataal (75T008); zonder catalogus woordelijk NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  var ngettext = typeof dj.ngettext === 'function' ? dj.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
  var bron = document.getElementById('niet-per-post-ids');
  if (!bron) return;
  var ids;
  try { ids = JSON.parse(bron.textContent) || []; } catch (e) { return; }
  var cart;
  try { cart = JSON.parse(localStorage.getItem('cart') || '[]'); } catch (e) { return; }
  var weg = [];
  var blijft = cart.filter(function (item) {
    var vers = ids.indexOf(Number(item.product_id)) !== -1;
    if (vers) weg.push(item.name || gettext('Brood'));
    return !vers;
  });
  if (!weg.length) return;
  try { localStorage.setItem('cart', JSON.stringify(blijft)); } catch (e) { return; }
  var plek = document.getElementById('deur-melding');
  if (plek) {
    plek.textContent = ngettext(
      '%(namen)s is uit je mandje gehaald: vers brood versturen we niet. Je andere spullen staan er nog.',
      '%(namen)s zijn uit je mandje gehaald: vers brood versturen we niet. Je andere spullen staan er nog.',
      weg.length
    ).split('%(namen)s').join(weg.join(', '));
    plek.hidden = false;
  }
  window.dispatchEvent(new CustomEvent('cart-updated'));
})();
