/* Leveringen-overzicht: een pakbon annuleren of opnieuw laten lezen.
 *
 * Server-rendered pagina. Deze handler POST naar het juiste endpoint en herlaadt bij succes.
 * Annuleren vraagt eerst een bevestiging (gevaarlijke actie). Backoffice-JS, modern toegestaan. */
(function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft de tekst Nederlands.
  const gettext =
    window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  function csrf() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  async function post(url, knop) {
    knop.disabled = true;
    try {
      const resp = await fetch(url, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrf() },
      });
      if (!resp.ok) {
        const data = await resp.json().catch(() => ({}));
        window.alert(data.error || gettext('Actie mislukt - probeer opnieuw.'));
        knop.disabled = false;
        return;
      }
      window.location.reload();
    } catch (e) {
      window.alert(gettext('Netwerkfout - probeer opnieuw.'));
      knop.disabled = false;
    }
  }

  document.addEventListener('click', function (e) {
    const annuleer = e.target.closest('[data-annuleer-url]');
    if (annuleer) {
      if (window.confirm(gettext('Deze pakbon annuleren? De foto blijft bewaard als bewijs.'))) {
        post(annuleer.dataset.annuleerUrl, annuleer);
      }
      return;
    }
    const herlees = e.target.closest('[data-herlees-url]');
    if (herlees) {
      post(herlees.dataset.herleesUrl, herlees);
    }
  });
})();
