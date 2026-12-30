/**
 * Webshop-taalkeuze op de gedeelde controller (docs/features/meertaligheid.md).
 * Zonder JS blijft het POST-formulier werken; hier verdwijnt de knop en wacht een
 * wissel zolang er ingevulde of verzendende invoer is. Pas na bevestigde opslag herladen.
 */
export function mountLanguageSelector(createLanguagePreference, saveLanguagePreference) {
    const forms = Array.from(document.querySelectorAll('form[data-language-selector]'));
    const feedback = document.getElementById('language-feedback');
    const django = window.django;
    if (!forms.length || !feedback || !django || typeof django.gettext !== 'function') return null;
    const gettext = django.gettext;
    const messages = {
        saving: gettext('Taal opslaan...'),
        blocked: gettext('Sla eerst je wijzigingen op om de taal te veranderen.'),
        error: gettext('Taal niet gewijzigd. Probeer opnieuw.'),
        paying: gettext('Rond eerst de betaling af om de taal te veranderen.'),
    };
    const selects = forms.map(function (form) { return form.elements.language; });
    const inputPage = forms.some(function (form) { return form.hasAttribute('data-language-input-page'); });
    const next = window.location.pathname + window.location.search;
    let dirty = false;
    let busy = false;
    // Kassa: zichtbare wachttoestand (afrekenen, QR, pinterminal) = betaling loopt; niet herladen.
    const busySelector = forms.map(function (form) { return form.getAttribute('data-language-busy') || ''; }).filter(Boolean).join(', ');
    function paymentRunning() {
        if (!busySelector) return false;
        return Array.from(document.querySelectorAll(busySelector)).some(function (el) {
            return el.offsetParent !== null || el.getClientRects().length > 0;
        });
    }
    let blockedByPayment = false;

    // Echte invoer telt; zoeken en filters (GET-formulier, type=search) en een mandje (in de
    // browser bewaard) gaan niet verloren. Invoerpagina's (checkout, backoffice: velden zonder
    // <form>, opgeslagen via JS) tellen elk ander veld; elders alleen POST-formulieren.
    // Op het hele document: de checkout vervangt de standaard <main id="main">.
    function track(event) {
        const field = event.target;
        if (!event.isTrusted || !field || !field.closest || field.closest('[data-language-selector]')) return;
        const form = field.closest('form');
        const method = form ? String(form.method).toLowerCase() : '';
        if (method === 'get' || field.type === 'search') return;
        if (inputPage || method === 'post') dirty = true;
    }
    document.addEventListener('input', track, true);
    document.addEventListener('change', track, true);
    window.addEventListener('submitting-changed', function (event) {
        busy = !!(event.detail && event.detail.submitting);
    });

    function show(text, error) {
        feedback.textContent = text;
        feedback.classList.toggle('is-error', error);
        feedback.hidden = false;
    }
    function closeMenu() {
        const close = document.querySelector('.mobile-menu.open .mobile-menu-close');
        if (close) close.click();
    }
    // Vlag volgt de getoonde taal; terug naar de opgeslagen taal bij blokkade of fout.
    function syncFlag(select) {
        const flag = select.form.querySelector('.language-flag');
        const option = select.options[select.selectedIndex];
        if (!flag || !option || !option.getAttribute('data-flag')) return;
        flag.src = option.getAttribute('data-flag');
        flag.alt = option.textContent;
    }
    function render(state, language) {
        selects.forEach(function (select) {
            select.disabled = state === 'saving';
            if (state !== 'saving') select.value = language;
            syncFlag(select);
        });
        if (state === 'saving') show(messages.saving, false);
        if (state === 'saved') window.location.assign(next);
        if (state === 'blocked' || state === 'error') {
            closeMenu();
            show(state === 'blocked' && blockedByPayment ? messages.paying : messages[state], true);
            feedback.scrollIntoView({block: 'nearest'});
        }
    }

    let controller;
    try {
        controller = createLanguagePreference({
            language: document.documentElement.lang,
            isBlocked: function () {
                blockedByPayment = paymentRunning();
                return dirty || busy || blockedByPayment;
            },
            save: function (language) {
                return saveLanguagePreference(language, next, forms[0].elements.csrfmiddlewaretoken.value);
            },
            onState: render,
        });
    } catch (error) {
        return null; // Onbekende paginataal: de server-side keuze blijft zoals gerenderd.
    }
    forms.forEach(function (form) {
        const select = form.elements.language;
        // De keuzelijst ligt nu over de vlag; de no-JS-link is dan geen eigen tabstop meer.
        Array.from(form.querySelectorAll('.language-flag-link')).forEach(function (link) {
            link.setAttribute('tabindex', '-1');
            link.setAttribute('aria-hidden', 'true');
        });
        select.disabled = false;
        select.addEventListener('change', function () {
            syncFlag(select);
            controller.choose(select.value);
        });
        form.addEventListener('submit', function (event) {
            event.preventDefault();
            controller.choose(select.value);
        });
    });
    return controller;
}
