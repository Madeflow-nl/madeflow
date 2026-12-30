/**
 * Eigen veldmeldingen voor de inlog- en accountformulieren.
 *
 * Zonder dit script toont de browser bij een leeg of fout ingevuld veld zijn eigen
 * witte ballonnetje, in de taal van de browser (vaak Engels: "Please fill out this
 * field"). Dit script vangt het `invalid`-event op, onderdrukt dat ballonnetje en
 * zet een melding in de huisstijl (--color-error) onder het veld. De browser houdt
 * het versturen nog steeds tegen; de servercontrole blijft gewoon staan.
 */
(function () {
    'use strict';

    var EN = (document.documentElement.lang || '').toLowerCase().indexOf('en') === 0;
    var T = EN ? {
        leeg: 'Please fill in this field.',
        leegEmail: 'Please fill in your email address.',
        leegWachtwoord: 'Please fill in your password.',
        leegNaam: 'Please fill in your name or email.',
        email: 'This is not a valid email address, e.g. name@example.com.',
        kort: 'Too short: use at least {n} characters.',
        lang: 'Too long: use at most {n} characters.',
        patroon: 'This does not have the right format.',
        anders: 'Please check this field.'
    } : {
        leeg: 'Vul dit veld in.',
        leegEmail: 'Vul je e-mailadres in.',
        leegWachtwoord: 'Vul je wachtwoord in.',
        leegNaam: 'Vul je naam of e-mail in.',
        email: 'Dit is geen geldig e-mailadres, bijvoorbeeld naam@voorbeeld.nl.',
        kort: 'Te kort: gebruik minstens {n} tekens.',
        lang: 'Te lang: gebruik hooguit {n} tekens.',
        patroon: 'Dit heeft niet de goede vorm.',
        anders: 'Controleer dit veld.'
    };

    var CSS = '' +
        '.veld-melding{display:flex;align-items:flex-start;gap:.45rem;margin-top:.45rem;' +
        'padding:.55rem .75rem;border-radius:10px;font-size:.85rem;line-height:1.35;' +
        'color:var(--color-error,#b42318);background:rgba(220,53,69,.08);' +
        'border:1px solid var(--color-error,#b42318);animation:veldMeldingIn .16s ease-out}' +
        '.veld-melding::before{content:"!";flex:0 0 auto;display:inline-flex;align-items:center;' +
        'justify-content:center;width:1.1rem;height:1.1rem;margin-top:.05rem;border-radius:50%;' +
        'background:var(--color-error,#b42318);color:#fff;font-weight:700;font-size:.75rem}' +
        '.veld-fout,.veld-fout:focus{border-color:var(--color-error,#b42318)!important;' +
        'box-shadow:0 0 0 3px rgba(220,53,69,.15)!important}' +
        '@keyframes veldMeldingIn{from{opacity:0;transform:translateY(-3px)}to{opacity:1;transform:none}}';

    function zetStijl() {
        if (document.getElementById('veldmeldingen-css')) return;
        var s = document.createElement('style');
        s.id = 'veldmeldingen-css';
        s.textContent = CSS;
        document.head.appendChild(s);
    }

    function tekstVoor(veld) {
        var v = veld.validity;
        if (v.valueMissing) {
            if (veld.type === 'email') return T.leegEmail;
            if (veld.type === 'password') return T.leegWachtwoord;
            if (veld.name === 'username') return T.leegNaam;
            return T.leeg;
        }
        if (v.typeMismatch && veld.type === 'email') return T.email;
        if (v.tooShort) return T.kort.replace('{n}', veld.minLength);
        if (v.tooLong) return T.lang.replace('{n}', veld.maxLength);
        if (v.patternMismatch) return veld.title || T.patroon;
        return T.anders;
    }

    function meldingId(veld) {
        if (!veld.id) veld.id = 'veld-' + Math.random().toString(36).slice(2, 9);
        return veld.id + '-melding';
    }

    function wis(veld) {
        var el = document.getElementById(meldingId(veld));
        if (el) el.remove();
        veld.classList.remove('veld-fout');
        veld.removeAttribute('aria-invalid');
    }

    function toon(veld) {
        var id = meldingId(veld);
        var el = document.getElementById(id);
        if (!el) {
            el = document.createElement('div');
            el.id = id;
            el.className = 'veld-melding';
            el.setAttribute('role', 'alert');
            // Na een eventueel wachtwoord-oogje of andere wrapper: na de directe ouder
            // als die alleen het veld omsluit, anders direct na het veld.
            var anker = veld;
            var ouder = veld.parentElement;
            if (ouder && ouder !== veld.form && ouder.querySelectorAll('input,select,textarea').length === 1
                && !ouder.classList.contains('form-group')) {
                anker = ouder;
            }
            anker.insertAdjacentElement('afterend', el);
        }
        el.textContent = tekstVoor(veld);
        veld.classList.add('veld-fout');
        veld.setAttribute('aria-invalid', 'true');
        veld.setAttribute('aria-describedby', id);
    }

    // De browser blokkeert het versturen zelf en vuurt per fout veld een `invalid`;
    // preventDefault() onderdrukt alleen zijn eigen ballonnetje. Op document-niveau,
    // dus ook voor formulieren die Alpine pas later op de pagina zet.
    var eersteDezeRonde = true;
    document.addEventListener('invalid', function (e) {
        var veld = e.target;
        if (!veld || !/^(INPUT|SELECT|TEXTAREA)$/.test(veld.tagName)) return;
        e.preventDefault();
        zetStijl();
        toon(veld);
        if (eersteDezeRonde) {
            eersteDezeRonde = false;
            veld.focus();
            setTimeout(function () { eersteDezeRonde = true; }, 0);
        }
    }, true);

    // Melding weg zodra het veld goed is; opnieuw tonen gebeurt pas bij versturen.
    document.addEventListener('input', function (e) {
        var veld = e.target;
        if (veld && veld.classList && veld.classList.contains('veld-fout') && veld.checkValidity()) wis(veld);
    }, true);

    function start() {
        zetStijl();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', start);
    } else {
        start();
    }
})();
