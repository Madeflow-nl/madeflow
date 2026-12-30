/**
 * Invoices List Controller — Alpine.js component
 *
 * Built on createListController() from list-controller.js.
 * Manages the invoice list page: tab filtering (alle/open/verlopen/betaald),
 * search, sort, pagination.
 *
 * Usage: <div x-data="invoiceList"> ... </div>
 */
document.addEventListener('alpine:init', function () {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    const pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    const lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    const locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    Alpine.data('invoiceList', function () {
        var component = Object.assign({}, createListController({
            apiUrl: '/orders/facturen/api/list/',
            tabs: [
                { key: 'alle', label: 'Alle', param: null },
                { key: 'open', label: 'Open', param: 'open' },
                { key: 'verlopen', label: 'Verlopen', param: 'verlopen' },
                { key: 'betaald', label: 'Betaald', param: 'betaald' },
                { key: 'niet_verstuurd', label: 'Niet verstuurd', param: 'niet_verstuurd' }
            ],
            onInit: function () { this.fetchPending(); },
            defaultSort: { key: 'invoice_date', order: 'desc' },
            sortOptions: [
                { key: 'invoice_date', label: 'Factuurdatum' },
                { key: 'due_date', label: 'Vervaldatum' },
                { key: 'total_incl_vat', label: 'Bedrag' },
                { key: 'invoice_number', label: 'Factuurnummer' }
            ],
            pageSize: 50,
            quickViewUrl: '/orders/facturen/api/{id}/detail/'
        }), {
            // === Invoice-specific methods ===

            // OVERRIDE: fetchItems — geeft de optionele accounting_sync_status uit de
            // URL door aan de API, zodat de doorklik vanuit de instellingen-tab
            // (?accounting_sync_status=failed) de lijst echt filtert. De server
            // valideert de waarde tegen een whitelist; onzin wordt genegeerd.
            fetchItems: function (append) {
                var self = this;
                this.loading = true;

                var params = new URLSearchParams();
                if (this.activeTab && this.activeTab !== 'alle') params.set('tab', this.activeTab);
                if (this.search) params.set('search', this.search);
                params.set('sort', this.sort.key);
                params.set('order', this.sort.order);
                params.set('limit', '50');
                params.set('offset', this.offset);

                var syncStatus = new URLSearchParams(window.location.search).get('accounting_sync_status');
                if (syncStatus) params.set('accounting_sync_status', syncStatus);

                fetch('/orders/facturen/api/list/?' + params.toString(), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) throw new Error('Laden mislukt');
                        return resp.json();
                    })
                    .then(function (data) {
                        if (append) {
                            self.items = self.items.concat(data.items);
                        } else {
                            self.items = data.items;
                        }
                        self.counts = data.counts || {};
                        self.totalCount = data.total || 0;
                        self.hasMore = self.items.length < self.totalCount;
                    })
                    .catch(function (err) {
                        if (typeof showToast === 'function') {
                            showToast('error', gettext('Kon gegevens niet laden'));
                        }
                        console.error('List fetch error:', err);
                    })
                    .finally(function () {
                        self.loading = false;
                    });
            },

            // --- Kaart-rij: groepering op urgentie ---------------------------
            // De hele ladder in een oogopslag: wat het langst wacht staat boven.
            // Volgorde binnen een groep is de servervolgorde (de sorteerknop),
            // zodat sorteren blijft werken zonder een tweede sorteerpad in de JS.
            urgencyGroups: function () {
                // Creditfacturen: geld naar de klant. Wat nog terug moet staat
                // bovenaan; terugbetaald hoort bij Betaald (creditfactuur-terugstorten.md).
                var buckets = [
                    { key: 'refund', head: 'r1', label: gettext('Terug te betalen aan klant'), rows: [] },
                    { key: 'dunning', label: gettext('Aanmaning-fase'), rows: [] },
                    { key: 'r2', label: gettext('2e herinnering verstuurd'), rows: [] },
                    { key: 'r1', label: gettext('1e herinnering verstuurd'), rows: [] },
                    { key: 'late', label: gettext('Te laat, nog niet herinnerd'), rows: [] },
                    { key: 'concept', label: pgettext('factuurtab', 'Niet verstuurd'), rows: [] },
                    { key: 'open', label: gettext('Nog niet over datum'), rows: [] },
                    { key: 'done', label: pgettext('factuurtab', 'Betaald'), rows: [] }
                ];
                var byKey = {};
                buckets.forEach(function (b) { byKey[b.key] = b; });

                this.items.forEach(function (item, index) {
                    var row = { item: item, index: index };
                    if (item.is_credit_note) {
                        (item.status === 'refunded' ? byKey.done : byKey.refund).rows.push(row);
                    } else if (item.is_paid) {
                        byKey.done.rows.push(row);
                    } else if (!item.sent_at) {
                        // Een concept is nog nooit bij de klant geweest: het kan niet te laat zijn.
                        byKey.concept.rows.push(row);
                    } else if (item.dunning_ready || item.dunning_sent_at) {
                        byKey.dunning.rows.push(row);
                    } else if (item.reminder_stage >= 2) {
                        byKey.r2.rows.push(row);
                    } else if (item.reminder_stage === 1) {
                        byKey.r1.rows.push(row);
                    } else if (item.days_overdue > 0) {
                        byKey.late.rows.push(row);
                    } else {
                        byKey.open.rows.push(row);
                    }
                });

                return buckets.filter(function (b) { return b.rows.length > 0; });
            },

            isSettled: function (item) {
                return item.is_paid || item.status === 'refunded';
            },

            // Wat er met het geld van een creditfactuur gebeurt, in de taal van de badge.
            creditNextText: function (item) {
                if (item.status === 'refund_open') {
                    return zin(gettext('Maak %(bedrag)s over naar de klant'), { bedrag: this.formatAmount(String(Math.abs(parseFloat(item.total_incl_vat)))) });
                }
                if (item.status === 'refund_running') return gettext('Via Mollie, u hoeft niets te doen');
                if (item.status === 'refund_failed') return gettext('Opnieuw of zelf overmaken');
                return '';
            },

            creditRefundBusy: false,

            creditRefundAction: function (item, action) {
                var self = this;
                // Eén verzoek tegelijk: een dubbelklik mag nooit twee keer terugstorten.
                if (this.creditRefundBusy) return;
                if (action === 'terugbetaald') {
                    var bedrag = this.formatAmount(String(Math.abs(parseFloat(item.total_incl_vat))));
                    var vraag = item.customer_name
                        ? zin(gettext('Heeft u %(bedrag)s overgemaakt naar %(naam)s?'), { bedrag: bedrag, naam: item.customer_name })
                        : zin(gettext('Heeft u %(bedrag)s overgemaakt naar de klant?'), { bedrag: bedrag });
                    if (!confirm(vraag)) return;
                }
                this.creditRefundBusy = true;
                fetch('/orders/facturen/api/' + item.id + '/credit-refund/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({ action: action })
                })
                    .then(function (resp) {
                        return resp.json().then(function (data) {
                            if (!resp.ok) throw new Error(data.error || gettext('Actie mislukt'));
                            return data;
                        });
                    })
                    .then(function (data) {
                        showToast('success', data.status_label);
                        self.closeMenus();
                        self.fetchItems();
                        if (self.qvOpen) self.fetchQuickViewData();
                    })
                    .catch(function (err) {
                        showToast('error', err.message || gettext('Actie mislukt'));
                    })
                    .finally(function () {
                        self.creditRefundBusy = false;
                    });
            },

            /** Niet betaald, geen creditnota en nog nooit verstuurd. */
            isConcept: function (item) {
                return !item.is_paid && !item.is_credit_note && !item.sent_at;
            },

            lateChipText: function (item) {
                if (item.is_paid) return pgettext('factuurstatus', 'Betaald');
                // Een concept is nog niet bij de klant geweest: geen "te laat" (zie de groep hierboven).
                if (this.isConcept(item)) return pgettext('factuurtab', 'Niet verstuurd');
                if (item.days_overdue > 0) return zin(gettext('%(dagen)s dg te laat'), { dagen: item.days_overdue });
                return gettext('Loopt nog');
            },

            lateChipClass: function (item) {
                if (item.is_paid || item.days_overdue === 0 || this.isConcept(item)) return 'is-quiet';
                // Vanaf 30 dagen is het geen "loopt wat achter" meer.
                return item.days_overdue >= 30 ? 'is-heavy' : '';
            },

            // Wat de automaat hierna doet. Komt kant-en-klaar uit de API
            // (next_action), zodat de chip nooit iets anders belooft dan de cron
            // van morgen daadwerkelijk doet.
            nextActionText: function (item) {
                var action = item.next_action;
                if (!action) return '';
                if (!action.on) return zin(gettext('%(label)s: vandaag'), { label: action.label });
                var days = this.daysUntil(action.on);
                if (days <= 0) return zin(gettext('%(label)s: vandaag'), { label: action.label });
                if (days === 1) return zin(gettext('%(label)s: morgen'), { label: action.label });
                return zin(gettext('%(label)s: over %(dagen)s dg'), { label: action.label, dagen: days });
            },

            daysUntil: function (isoDate) {
                var target = new Date(isoDate + 'T00:00:00');
                var today = new Date();
                today.setHours(0, 0, 0, 0);
                return Math.round((target - today) / 86400000);
            },

            formatAmount: function (value) {
                if (!value || value === '0.00') return '\u2014';
                // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
                return window.BoBedrag.bedrag(parseFloat(value));
            },

            isNegativeAmount: function (value) {
                return value && parseFloat(value) < 0;
            },

            formatDate: function (dateStr) {
                if (!dateStr) return '\u2014';
                var d = new Date(dateStr + 'T00:00:00');
                return d.toLocaleDateString(locale, { day: 'numeric', month: 'short', year: 'numeric' });
            },

            formatDateShort: function (dateStr) {
                if (!dateStr) return '\u2014';
                var d = new Date(dateStr + 'T00:00:00');
                return d.toLocaleDateString(locale, { day: 'numeric', month: 'short' });
            },

            syncBadgeClass: function (status) {
                if (status === 'synced') return 'badge--success';
                if (status === 'failed' || status === 'failed_permanent') return 'badge--danger';
                return '';
            },

            syncLabel: function (status) {
                if (status === 'synced') return gettext('Gesyncet');
                if (status === 'failed' || status === 'failed_permanent') return gettext('Sync mislukt');
                return '';
            },

            // In de lijst tonen we alleen een badge bij een gefaalde sync (niet bij
            // synced/pending/skipped) om ruis te voorkomen; spiegelt FAILED_SYNC_STATUSES.
            isSyncFailed: function (status) {
                return status === 'failed' || status === 'failed_permanent';
            },

            retrySyncFromQV: function () {
                if (!this.qvData) return;
                var self = this;
                fetch('/orders/facturen/api/' + this.qvData.id + '/retry-sync/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) { return resp.json(); })
                    .then(function (data) {
                        if (self.qvData) {
                            self.qvData.accounting_sync_status = data.accounting_sync_status;
                        }
                        self.fetchItems();
                        if (data.accounting_sync_status === 'synced') {
                            showToast('success', gettext('Sync gelukt'));
                        } else {
                            showToast('error', gettext('Sync opnieuw mislukt'));
                        }
                    })
                    .catch(function () { showToast('error', gettext('Retry mislukt')); });
            },

            isOverdue: function (item) {
                return item.status === 'overdue';
            },

            markPaid: function (id) {
                var self = this;
                fetch('/orders/facturen/api/' + id + '/mark-paid/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) {
                            return resp.json().then(function (data) {
                                throw new Error(data.error || gettext('Actie mislukt'));
                            });
                        }
                        return resp.json();
                    })
                    .then(function () {
                        showToast('success', gettext('Factuur gemarkeerd als betaald'));
                        self.closeMenus();
                                self.fetchItems();
                        if (self.qvOpen) self.fetchQuickViewData();
                    })
                    .catch(function (err) {
                        showToast('error', err.message || gettext('Actie mislukt'));
                    });
            },

            sendInvoice: function (id, force) {
                var self = this;
                var url = '/orders/facturen/api/' + id + '/send/';
                if (force) url += '?force=true';
                fetch(url, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        return resp.json().then(function (data) {
                            return { ok: resp.ok, data: data };
                        });
                    })
                    .then(function (r) {
                        if (r.ok && r.data.already_sent) {
                            if (confirm(zin(gettext('Deze factuur is al verstuurd op %(datum)s. Opnieuw versturen?'), { datum: new Date(r.data.sent_at).toLocaleDateString(locale) }))) {
                                self.sendInvoice(id, true);
                            }
                            return;
                        }
                        if (r.ok && r.data.success) {
                            showToast('success', zin(gettext('Factuur verstuurd naar %(email)s'), { email: r.data.recipient_email || '' }));
                            self.closeMenus();
                                        self.fetchItems();
                            if (self.qvOpen) self.fetchQuickViewData();
                        } else {
                            showToast('error', r.data.error || gettext('Versturen mislukt.'));
                        }
                    })
                    .catch(function () {
                        showToast('error', gettext('Versturen mislukt.'));
                    });
            },

            sendReminder: function (id) {
                var self = this;
                var count = (self.qvData && self.qvData.reminder_count) || 0;
                var email = (self.qvData && self.qvData.recipient_email) || '';
                if (!confirm(zin(gettext('Herinnering sturen naar %(email)s? Dit wordt herinnering #%(nummer)s.'), { email: email, nummer: count + 1 }))) return;
                fetch('/orders/facturen/api/' + id + '/send-reminder/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) {
                            return resp.json().then(function (data) {
                                throw new Error(data.error || gettext('Herinnering mislukt'));
                            });
                        }
                        return resp.json();
                    })
                    .then(function (data) {
                        showToast('success', zin(gettext('Herinnering verstuurd (%(nummer)se)'), { nummer: data.reminder_count }));
                        self.closeMenus();
                                self.fetchItems();
                        if (self.qvOpen) self.fetchQuickViewData();
                    })
                    .catch(function (err) {
                        showToast('error', err.message || gettext('Herinnering mislukt.'));
                    });
            },

            sendDunning: function (id) {
                var self = this;
                var name = (self.qvData && self.qvData.customer_name) || '';
                var bedrag = (self.qvData && self.qvData.total_incl_vat) || '';
                // Klantnaam en bedrag in de bevestiging: dit is de zwaarste mail die
                // het systeem stuurt, dus je bevestigt niet "ja" maar "ja, aan deze
                // klant, voor dit bedrag".
                var vraag = name
                    ? zin(gettext('Aanmaning versturen aan %(naam)s voor EUR %(bedrag)s?\n\nControleer eerst of er echt niets betaald is.'), { naam: name, bedrag: bedrag })
                    : zin(gettext('Aanmaning versturen aan deze klant voor EUR %(bedrag)s?\n\nControleer eerst of er echt niets betaald is.'), { bedrag: bedrag });
                if (!confirm(vraag)) return;
                fetch('/orders/facturen/api/' + id + '/send-dunning/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) {
                            return resp.json().then(function (data) {
                                throw new Error(data.error || gettext('Aanmaning mislukt'));
                            });
                        }
                        return resp.json();
                    })
                    .then(function () {
                        showToast('success', gettext('Aanmaning verstuurd'));
                        self.closeMenus();
                                self.fetchItems();
                        if (self.qvOpen) self.fetchQuickViewData();
                    })
                    .catch(function (err) {
                        showToast('error', err.message || gettext('Aanmaning mislukt.'));
                    });
            },

            pendingData: null,
            pendingLoading: false,

            // Samenvatting boven de te-factureren-lijst; een klant kan niet meer bestellingen hebben dan er zijn.
            pendingSummary: function () {
                var d = this.pendingData;
                if (!d) return '';
                if (d.customer_count > 1) {
                    return zin(gettext('%(bestellingen)s bestellingen bij %(klanten)s klanten'), { bestellingen: d.order_count, klanten: d.customer_count });
                }
                return zin(ngettext('%(aantal)s bestelling bij 1 klant', '%(aantal)s bestellingen bij 1 klant', d.order_count), { aantal: d.order_count });
            },

            orderCountText: function (n) {
                return zin(ngettext('%(aantal)s bestelling', '%(aantal)s bestellingen', n), { aantal: n });
            },

            reminderInfoText: function (q) {
                var n = q.reminder_count;
                if (q.last_reminder_sent_at) {
                    return zin(ngettext('%(aantal)s herinnering, laatste %(datum)s', '%(aantal)s herinneringen, laatste %(datum)s', n),
                        { aantal: n, datum: this.formatDate(q.last_reminder_sent_at.split('T')[0]) });
                }
                return zin(ngettext('%(aantal)s herinnering', '%(aantal)s herinneringen', n), { aantal: n });
            },

            fetchPending: function () {
                var self = this;
                self.pendingLoading = true;
                fetch('/orders/facturen/api/pending/', {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (resp) { return resp.json(); })
                    .then(function (data) {
                        self.pendingData = data;
                    })
                    .catch(function () {
                        self.pendingData = null;
                    })
                    .finally(function () {
                        self.pendingLoading = false;
                    });
            },

            generatingAll: false,

            generateAll: function () {
                if (!confirm(gettext('Facturen aanmaken voor alle klanten met openstaande bestellingen?'))) return;
                var self = this;
                self.generatingAll = true;
                fetch('/orders/facturen/api/generate-all/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) {
                            return resp.json().then(function (data) {
                                throw new Error(data.error || gettext('Genereren mislukt'));
                            });
                        }
                        return resp.json();
                    })
                    .then(function (data) {
                        if (data.created === 0) {
                            showToast('info', gettext('Geen openstaande bestellingen gevonden'));
                        } else {
                            showToast('success', zin(ngettext('%(aantal)s factuur aangemaakt', '%(aantal)s facturen aangemaakt', data.created), { aantal: data.created }));
                        }
                        self.fetchItems();
                        self.fetchPending();
                    })
                    .catch(function (err) {
                        showToast('error', err.message || gettext('Genereren mislukt'));
                    })
                    .finally(function () {
                        self.generatingAll = false;
                    });
            },

            _csrfToken: function () {
                var el = document.querySelector('[name=csrfmiddlewaretoken]');
                if (el) return el.value;
                var match = document.cookie.match(/csrftoken=([^;]+)/);
                return match ? match[1] : '';
            }
        });
        return component;
    });
});
