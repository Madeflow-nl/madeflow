// Vaste teksten via de statische taalcatalogus; zonder catalogus blijft het NL.
function accountVertaald() {
    return window.django && typeof django.gettext === 'function';
}
function accountOpgeslagen() {
    return accountVertaald() ? django.gettext('Opgeslagen') : 'Opgeslagen';
}
function accountOpslaanMislukt() {
    const nl = 'Opslaan is niet gelukt, probeer het opnieuw';
    return accountVertaald() ? django.gettext('Opslaan is niet gelukt, probeer het opnieuw') : nl;
}
function accountHerinneringAan() {
    return accountVertaald() ? django.gettext('Herinnering ingesteld!') : 'Herinnering ingesteld!';
}
function accountHerinneringUit() {
    return accountVertaald() ? django.gettext('Herinnering uitgeschakeld') : 'Herinnering uitgeschakeld';
}
// Hele zin met benoemde placeholder; de naam via een functie, zodat `$&` letterlijk blijft.
function accountInMandje(naam) {
    const nl = '%(naam)s toegevoegd aan winkelwagen';
    const zin = accountVertaald() ? django.gettext('%(naam)s toegevoegd aan winkelwagen') : nl;
    return zin.replace('%(naam)s', () => naam);
}

document.addEventListener('alpine:init', () => {

    Alpine.data('welcomeModal', (dagen) => {
        const params = new URLSearchParams(window.location.search);
        const dayNum = parseInt(params.get('dag') || '0', 10);
        return {
            showModal: params.has('welkom'),
            reminderEnabled: false,
            dayNum: dayNum,
            // De server geeft de weekdagen in de paginataal mee; anders de naam uit de link.
            dayName: (Array.isArray(dagen) && dagen[dayNum]) || params.get('dagnaam') || '',

            async toggleReminder() {
                this.reminderEnabled = !this.reminderEnabled;
                const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
                    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
                const url = this.reminderEnabled
                    ? '/account/herinnering/instellen/'
                    : '/account/herinnering/uitschrijven-interface/';
                const body = this.reminderEnabled
                    ? JSON.stringify({ weekday: this.dayNum })
                    : undefined;
                try {
                    const res = await fetch(url, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
                        body: body
                    });
                    if (!res.ok) { this.reminderEnabled = !this.reminderEnabled; }
                    else {
                        const days = this.reminderEnabled ? [this.dayNum] : [];
                        window.dispatchEvent(new CustomEvent('reminder-days-updated', { detail: { days } }));
                    }
                } catch {
                    this.reminderEnabled = !this.reminderEnabled;
                }
            },

            close() {
                this.showModal = false;
                window.history.replaceState({}, '', window.location.pathname);
            }
        };
    });

    Alpine.data('reminderSettings', (initial) => ({
        // De server geeft de korte weekdagen in de paginataal mee; NL als vangnet.
        dayLabels: (initial && initial.day_labels) || ['Ma', 'Di', 'Wo', 'Do', 'Vr', 'Za', 'Zo'],
        selectedDays: [...((initial && initial.reminder_days) || [])],
        bakingReminder: initial ? !!initial.baking_reminder_enabled : true,
        reviewRequest: initial ? !!initial.review_request_enabled : true,
        saving: false,
        statusMsg: '',
        statusError: false,

        init() {
            window.addEventListener('reminder-days-updated', (e) => {
                this.selectedDays = [...e.detail.days];
            });
        },

        toggleDay(idx) {
            const pos = this.selectedDays.indexOf(idx);
            if (pos > -1) {
                this.selectedDays.splice(pos, 1);
            } else {
                this.selectedDays.push(idx);
            }
            this.statusMsg = '';
        },

        async savePreferences() {
            this.saving = true;
            this.statusMsg = '';
            this.statusError = false;
            try {
                const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
                    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
                const res = await fetch('/account/instellingen/email-voorkeuren/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken
                    },
                    body: JSON.stringify({
                        reminder_days: this.selectedDays,
                        baking_reminder_enabled: this.bakingReminder,
                        review_request_enabled: this.reviewRequest
                    })
                });
                if (res.ok) {
                    this.statusMsg = accountOpgeslagen();
                    setTimeout(() => { this.statusMsg = ''; }, 3000);
                } else {
                    this.statusError = true;
                    this.statusMsg = accountOpslaanMislukt();
                }
            } catch (e) {
                console.error('Kon voorkeuren niet opslaan', e);
                this.statusError = true;
                this.statusMsg = accountOpslaanMislukt();
            } finally {
                this.saving = false;
            }
        }
    }));

    Alpine.data('bestellingen', () => ({
        bannerDismissed: false,
        reminderDisabled: false,
        toastMsg: '',

        async acceptReminder(weekday) {
            try {
                const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
                    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
                const res = await fetch('/account/herinnering/instellen/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken
                    },
                    body: JSON.stringify({ weekday: weekday })
                });
                if (res.ok) {
                    this.bannerDismissed = true;
                    this.showToast(accountHerinneringAan());
                    window.dispatchEvent(new CustomEvent('reminder-days-updated', { detail: { days: [weekday] } }));
                }
            } catch (e) {
                console.error('Kon herinnering niet instellen', e);
            }
        },

        async dismissReminder() {
            try {
                const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
                    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
                const res = await fetch('/account/herinnering/weigeren/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken
                    }
                });
                if (res.ok) {
                    this.bannerDismissed = true;
                }
            } catch (e) {
                console.error('Kon herinnering niet weigeren', e);
            }
        },

        async disableReminder() {
            try {
                const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value
                    || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
                const res = await fetch('/account/herinnering/uitschrijven-interface/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken
                    }
                });
                if (res.ok) {
                    this.reminderDisabled = true;
                    this.showToast(accountHerinneringUit());
                    window.dispatchEvent(new CustomEvent('reminder-days-updated', { detail: { days: [] } }));
                }
            } catch (e) {
                console.error('Kon herinnering niet uitschakelen', e);
            }
        },

        addNewProduct(productId, name, price, image) {
            try {
                let cart = JSON.parse(localStorage.getItem('cart') || '[]');
                const existing = cart.find(c => c.product_id === productId && !c.selected_option_ids?.length);
                if (existing) {
                    existing.quantity += 1;
                } else {
                    cart.push({
                        cart_key: String(productId),
                        product_id: productId,
                        name: name,
                        price: price,
                        image: image || null,
                        quantity: 1,
                        selected_option_ids: [],
                        options_display: [],
                        options_total: 0
                    });
                }
                localStorage.setItem('cart', JSON.stringify(cart));
                window.dispatchEvent(new CustomEvent('cart-updated'));
                this.showToast(accountInMandje(name));
            } catch (e) {
                console.error('Kon product niet toevoegen', e);
            }
        },

        showToast(msg) {
            this.toastMsg = msg;
            setTimeout(() => { this.toastMsg = ''; }, 3000);
        }
    }));

});
