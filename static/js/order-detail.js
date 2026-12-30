/**
 * Order Detail Page Controller — Alpine.js component
 *
 * Manages all order detail functionality: order lines editing, product modal,
 * split modal, remarks, log details modal, and status form.
 *
 * All order lines, totals, split allocations, and log details are Alpine-reactive.
 * No manual DOM manipulation for data display.
 *
 * Usage: <div x-data="orderDetail"> ... </div>
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands (BO04T049).
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

  Alpine.data('orderDetail', function () {
    return {
      // ── R6: tab-state (klantprofiel-stijl) ──────────────────
      // 'overzicht' | 'bestelregels' | 'communicatie' | 'logs'.
      // Hash-routing via x-init in templates/orders/order_detail.html.
      activeTab: 'overzicht',

      // ── Server data ──────────────────────────────────────────
      orderId: 0,
      orderLines: [],
      splitLogs: {},
      isStaff: false,

      // ── Lines state ──────────────────────────────────────────
      lineTaxRatios: {},
      hasUnsavedChanges: false,
      savingLines: false,
      syncError: '',

      // Mailkeuze-modal vóór een regel-save: de balie kiest of de klant per
      // e-mail wordt geïnformeerd. saveLines() opent de modal,
      // confirmSaveLines(notify) doet de save. Zie _modal_save_mail.html.
      saveMailModal: false,

      // Waarschuwing bij weg-navigeren met niet-opgeslagen wijzigingen.
      // pendingUrl onthoudt het onderschepte link-doel. Zie
      // _installUnsavedGuard / _modal_unsaved_changes.html.
      unsavedModal: { open: false, pendingUrl: '' },

      // ── Product modal state ──────────────────────────────────
      // R5b: zoek/laad/qty state is verhuisd naar productPicker() Alpine
      // factory in product-picker.js. De order-detail-scope houdt alleen
      // nog de open/dicht-toestand bij. `addLine` ontvangt het
      // `product-picker:add` event en doet de daadwerkelijke API-call.
      productModalOpen: false,
      addingProduct: false,

      // R8.5/R8.8: capacity-override modal state.
      // Werkt zowel voor +Product (addLine) als voor regel-wijzigingen
      // (saveLines). `_retry` is een callback die de actie opnieuw doet
      // met force=true wanneer de bakker bevestigt.
      capacityModal: {
        open: false,
        productName: '',
        available: null,
        requested: null,
        overage: null,
        rawMessage: '',
        problems: [],
        isPot: false,
        _retry: null
      },

      // Split-modal state + methods worden geinstalleerd vanuit
      // `static/js/order-detail-split.js` via window.installSplitState(this).
      // Zie die file voor: splitModalOpen, splitChildCount, splitAllocations,
      // splitPickupDates, splitExecuting, splitError, splitSuccess,
      // splitWizardStep, splitViewMode, en alle bijbehorende methodes.

      // ── Remarks state ────────────────────────────────────────
      remarks: '',
      savingRemarks: false,
      remarksSyncError: '',

      // ── Payment difference ──────────────────────────────────
      molliePaidAmount: null,

      // ── Log details modal ────────────────────────────────────
      logModalOpen: false,
      logModalData: null,

      // ═══════════════════════════════════════════════════════════════
      // STATE & INITIALISATION
      // ═══════════════════════════════════════════════════════════════
      init: function () {
        var dataEl = document.getElementById('order-data-json');
        if (!dataEl) return;

        try {
          var data = JSON.parse(dataEl.textContent);
          this.orderId = data.orderId;
          this.orderLines = data.orderLines || [];
          this.splitLogs = data.splitLogs || {};
          this.isStaff = data.isStaff || false;
          this.molliePaidAmount = data.molliePaidAmount != null ? parseFloat(data.molliePaidAmount) : null;
        } catch (e) {
          console.error('[order-detail] Failed to parse order data:', e);
          return;
        }

        // Calculate tax ratio per line (= BTW-tarief)
        var self = this;
        this.orderLines.forEach(function (line) {
          var totalPriceExcl = parseFloat(line.totalPriceExcl) || 0;
          var totalTax = parseFloat(line.totalTax) || 0;
          self.lineTaxRatios[line.id] = totalPriceExcl > 0 ? totalTax / totalPriceExcl : 0;
        });
        window.OrderDetailKorting.remember(this.orderLines);

        // Init remarks from textarea
        var textarea = document.getElementById('remarks-textarea');
        if (textarea) this.remarks = textarea.value;

        // Installeer split-state (zie static/js/order-detail-split.js).
        if (typeof window.installSplitState === 'function') {
          window.installSplitState(this);
        }
        // Verschil terugstorten na verlagen (zie static/js/order-detail-refund.js).
        window.installRefundDifferenceState(this, data);

        // Health indicator
        var healthIndicator = document.getElementById('js-health-indicator');
        if (healthIndicator) {
          healthIndicator.setAttribute('data-js', 'ok');
        }

        this._installUnsavedGuard();

        console.log('[order-detail] controller initialized');
      },

      // ═══════════════════════════════════════════════════════════════
      // NIET-OPGESLAGEN-WIJZIGINGEN — WAARSCHUWING BIJ WEGGAAN
      // ═══════════════════════════════════════════════════════════════

      /**
       * Hybride waarschuwing bij weg-navigeren met onopgeslagen wijzigingen.
       * Eigen modal voor klikken op interne backoffice-links; tab-sluiten en
       * verversen vallen op de browser-eigen beforeunload-popup terug (daar
       * staan browsers geen eigen modal toe). Eénmalig vanuit init().
       */
      _installUnsavedGuard: function () {
        var self = this;

        // Vangnet: tab sluiten / verversen / hard weg-navigeren.
        window.addEventListener('beforeunload', function (e) {
          if (self.hasUnsavedChanges) {
            e.preventDefault();
            e.returnValue = '';
          }
        });

        // Eigen modal: onderschep kliks op interne links binnen de backoffice.
        document.addEventListener('click', function (e) {
          if (!self.hasUnsavedChanges || self.unsavedModal.open) return;
          var anchor = e.target.closest ? e.target.closest('a[href]') : null;
          if (!anchor) return;
          // Nieuw tabblad / download / modifier- of midden-klik: laat door.
          if (anchor.target === '_blank' || anchor.hasAttribute('download')) return;
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
          var href = anchor.getAttribute('href');
          if (!href || href.charAt(0) === '#') return;
          if (/^(mailto:|tel:|javascript:)/i.test(href)) return;
          // Zelfde pagina (enkel een hash-/tab-wissel): laat door.
          if (anchor.pathname === window.location.pathname && anchor.search === window.location.search) return;
          e.preventDefault();
          self.unsavedModal.pendingUrl = anchor.href;
          self.unsavedModal.open = true;
        });
      },

      /**
       * Statusformulier tegenhouden zolang er niet-opgeslagen regelwijzigingen
       * zijn. Anders vraagt de browser-eigen beforeunload-popup, en bij "Blijf"
       * bleef de knop eeuwig op "Bezig..." staan. Doorzetten zou de wijzigingen
       * stil weggooien, dus eerst opslaan. True = tegengehouden.
       */
      blockIfUnsaved: function (e) {
        if (!this.hasUnsavedChanges) return false;
        e.preventDefault();
        this._toast('error', gettext('Sla eerst je wijzigingen op. Daarna kun je de status wijzigen.'));
        return true;
      },

      /** Verlaat de pagina alsnog naar het onderschepte link-doel. */
      leaveUnsaved: function () {
        var url = this.unsavedModal.pendingUrl;
        // Zet de vlag uit zodat het beforeunload-vangnet niet alsnog vraagt.
        this.hasUnsavedChanges = false;
        this.unsavedModal.open = false;
        if (url) window.location.href = url;
      },

      // ═══════════════════════════════════════════════════════════════
      // UTILITIES — CSRF, API, TOAST
      // ═══════════════════════════════════════════════════════════════
      _getCsrfToken: function () {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? match[1] : '';
      },

      _apiRequest: function (url, method, data) {
        var self = this;
        var options = {
          method: method,
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': self._getCsrfToken()
          },
          credentials: 'same-origin'
        };
        if (data) {
          options.body = JSON.stringify(data);
        }
        return fetch(url, options)
          .then(function (response) {
            if (!response.ok) {
              return response.text().then(function (text) {
                console.error('API request failed: ' + response.status + ' ' + response.statusText, text);
                throw new Error('Request failed: ' + response.status + ' ' + response.statusText);
              });
            }
            return response.json();
          });
      },

      _toast: function (type, message) {
        if (typeof showToast === 'function') {
          showToast(type, message);
        } else {
          if (type === 'error') {
            alert(message);
          } else {
            console.log('[order-detail] ' + type + ': ' + message);
          }
        }
      },

      _notifyOrderModified: function () {
        var self = this;
        this._apiRequest('/orders/' + this.orderId + '/notify-modified/', 'POST')
          .then(function (result) {
            if (result.ok) {
              self._toast('success', gettext('Klant is per e-mail geïnformeerd'));
            }
          })
          .catch(function (error) {
            console.error('[order-detail] Error sending modification email:', error);
          });
      },

      // ═══════════════════════════════════════════════════════════════
      // ORDER LINES — COMPUTED TOTALS (Alpine-reactive)
      // ═══════════════════════════════════════════════════════════════

      /** Actiekorting op een ongewijzigde gekorte regel, anders '' (order-detail-korting.js). */
      lineDiscount: function (line) { return window.OrderDetailKorting.discount(line); },

      /** Line total incl. VAT: bevroren bij een gekorte regel, anders aantal x stukprijs incl. */
      lineTotal: function (line) {
        var frozen = window.OrderDetailKorting.frozenIncl(line);
        if (frozen !== null) return frozen.toFixed(2);
        var qty = parseInt(line.quantity) || 0;
        var priceIncl = parseFloat(line.unitPriceIncl) || 0;
        return (qty * priceIncl).toFixed(2);
      },

      /** Grand total incl. VAT computed from all lines. */
      get orderTotal() {
        var total = 0;
        var self = this;
        this.orderLines.forEach(function (line) {
          total += parseFloat(self.lineTotal(line)) || 0;
        });
        return total.toFixed(2);
      },

      /** Total excl. VAT computed from all lines (een gekorte regel: zijn bevroren excl-bedrag). */
      get orderTotalExcl() {
        var total = 0;
        var self = this;
        this.orderLines.forEach(function (line) {
          var frozen = window.OrderDetailKorting.frozenExcl(line);
          if (frozen !== null) { total += frozen; return; }
          var qty = parseInt(line.quantity) || 0;
          var priceIncl = parseFloat(line.unitPriceIncl) || 0;
          var taxRatio = self.lineTaxRatios[line.id] || 0;
          var unitExcl = priceIncl / (1 + taxRatio);
          total += unitExcl * qty;
        });
        return total.toFixed(2);
      },

      /** Total VAT computed from all lines. */
      get orderTotalTax() {
        var incl = parseFloat(this.orderTotal) || 0;
        var excl = parseFloat(this.orderTotalExcl) || 0;
        return (incl - excl).toFixed(2);
      },

      /** Payment difference: current total minus what Mollie charged. */
      get paymentDiff() {
        if (this.molliePaidAmount == null) return null;
        var diff = parseFloat(this.orderTotal) - this.molliePaidAmount;
        return Math.abs(diff) < 0.005 ? null : diff;
      },

      /** Human-readable payment difference text. */
      get paymentDiffText() {
        var diff = this.paymentDiff;
        if (diff == null) return '';
        // Alleen de notatie via de gedeelde hulp (NL-23a); de afronding blijft toFixed.
        if (diff > 0) return window.BoBedrag.bedrag(diff.toFixed(2)) + ' bij te betalen';
        return window.BoBedrag.bedrag(Math.abs(diff).toFixed(2)) + ' terug te geven';
      },

      onLineInput: function () {
        this.hasUnsavedChanges = true;
      },

      // ═══════════════════════════════════════════════════════════════
      // ORDER LINES — CRUD & EDITING
      // ═══════════════════════════════════════════════════════════════

      saveLines: function () {
        // Open eerst de mailkeuze-modal; de daadwerkelijke save gebeurt pas na
        // de keuze (confirmSaveLines). Voorkomt de stille auto-mail naar de klant.
        this.saveMailModal = true;
      },

      /** Keuze uit de mailkeuze-modal: notify=true mailt de klant na een geslaagde save. */
      confirmSaveLines: function (notify) {
        this.saveMailModal = false;
        this._doSaveLines(false, notify);
      },

      /**
       * R8.8: interne implementatie van saveLines met optionele force-flag
       * voor capacity-override (na confirm-modal). Gebruikt directe fetch
       * zodat we de response-body ook bij 400 kunnen uitlezen.
       * notifyCustomer bepaalt of na een geslaagde save de klant-mail afgaat
       * (keuze uit de mailkeuze-modal, doorgegeven aan de capacity-retry).
       */
      _doSaveLines: function (force, notifyCustomer) {
        var self = this;
        this.savingLines = true;

        var updates = [];
        try {
          this.orderLines.forEach(function (line) {
            var quantity = parseInt(line.quantity);
            var price = parseFloat(line.unitPriceIncl);
            if (quantity < 1) throw new Error(gettext('Aantal moet minimaal 1 zijn'));
            if (price < 0) throw new Error(gettext('Prijs mag niet negatief zijn'));
            updates.push({ line_id: line.id, quantity: quantity, price: price });
          });
        } catch (e) {
          self._toast('error', e.message);
          self.savingLines = false;
          return;
        }

        fetch('/orders/' + self.orderId + '/lines/update/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': self._getCsrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify({ updates: updates, force: !!force })
        })
          .then(function (response) {
            return response.json().then(function (result) {
              return { status: response.status, body: result };
            });
          })
          .then(function (resp) {
            var result = resp.body;
            if (result.success) {
              self.hasUnsavedChanges = false;
              window.OrderDetailKorting.afterSaved(self.orderLines, result.lines);

              if (result.woo_sync_ok === false) {
                var warningMsg = result.warning || gettext('WooCommerce sync mislukt');
                var opId = result.operation_id ? ' (operation_id: ' + result.operation_id + ')' : '';
                self.syncError = warningMsg + opId;
              } else {
                self.syncError = '';
                self._toast('success', force ? gettext('Opgeslagen boven capaciteit') : gettext('Orderregels opgeslagen'));
                // Te veel betaald via Mollie: eerst de terugstort-vraag, de mail daarna.
                var vraagt = self.naOpslaanVerschil(result, notifyCustomer);
                if (notifyCustomer && !vraagt) {
                  self._notifyOrderModified();
                }
              }

              if (result.lines && Array.isArray(result.lines)) {
                result.lines.forEach(function (lineUpdate) {
                  if (lineUpdate.total_price_excl !== undefined && lineUpdate.total_tax !== undefined) {
                    var excl = parseFloat(lineUpdate.total_price_excl) || 0;
                    var tax = parseFloat(lineUpdate.total_tax) || 0;
                    self.lineTaxRatios[lineUpdate.id] = excl > 0 ? tax / excl : 0;
                  }
                });
                self.lineTaxRatios = Object.assign({}, self.lineTaxRatios);
              }

              if (!result.order_total && !result.lines) {
                window.location.reload();
              }
              return;
            }

            // R8.8: capacity-overschrijding -> open mooie modal, retry op confirm.
            var err = result.error || gettext('Onbekende fout');
            // De server zet `capacity: true` bij elke cap-weigering (ook een
            // deegpot-tekort); niet meer raden op woorden in de foutzin.
            var isCapacity = resp.status === 400 && result.capacity === true;
            if (isCapacity && !force && self._kanCapaciteitOverrulen()) {
              self.savingLines = false;
              self._openCapacityModal(err, result.capacity_problems, '', function () {
                self._doSaveLines(true, notifyCustomer);
              });
              return;
            }
            self._toast('error', err);
          })
          .catch(function (error) {
            console.error('[order-detail] Error saving order lines:', error);
            self._toast('error', gettext('Netwerkfout bij opslaan. Probeer het opnieuw.'));
          })
          .finally(function () {
            self.savingLines = false;
          });
      },

      deleteLine: function (lineId) {
        var self = this;

        showConfirm({
          title: gettext('Regel verwijderen?'),
          desc: gettext('Weet je zeker dat je deze regel wilt verwijderen?'),
          confirmText: gettext('Ja, verwijderen'),
          danger: true,
          onConfirm: function () {
            self.orderLines = self.orderLines.filter(function (l) { return l.id !== lineId; });
            delete self.lineTaxRatios[lineId];
            self.hasUnsavedChanges = true;
          }
        });
      },

      // ═══════════════════════════════════════════════════════════════
      // PRODUCT SEARCH MODAL (R5b: zoek/laad/qty zit nu in productPicker)
      // ═══════════════════════════════════════════════════════════════
      openProductModal: function () {
        this.productModalOpen = true;
      },

      closeProductModal: function () {
        this.productModalOpen = false;
      },

      /**
       * Handler voor `product-picker:add` event. Payload-shape:
       *   { productId, qty, variantId, optionIds }
       * variantId en optionIds worden door /lines/add/ genegeerd in R5b;
       * R5c kan ze meesturen wanneer de API ze accepteert.
       */
      /**
       * Totaal aantal van productId in de huidige orderLines. Door
       * productPicker aangeroepen voor de "aantal × "-badge in de modal.
       */
      qtyInOrder: function (productId) {
        var total = 0;
        for (var i = 0; i < this.orderLines.length; i++) {
          if (this.orderLines[i].productId === productId) {
            total += this.orderLines[i].quantity || 0;
          }
        }
        return total;
      },

      addLine: function (detail) {
        if (!detail || this.addingProduct) return;
        // Vrije verkoop (Diversen-modal): geen productId; de COMMIT_1-backend
        // accepteert de vrije velden via dezelfde /lines/add/-endpoint.
        if (!detail.isFree && (!detail.productId || !detail.qty)) return;
        this._doAddLine(detail, false);
      },

      /**
       * R8.5/R8.8: handler voor 'Toch doorzetten'-knop in capacity-modal.
       * Sluit modal en roept de pending retry-callback aan (add of save
       * met force=true).
       */
      confirmCapacityOverride: function () {
        var retry = this.capacityModal._retry;
        this.capacityModal.open = false;
        if (typeof retry === 'function') {
          retry();
        }
      },

      // Opent de gedeelde limieten-modal met het eerste geweigerde product.
      openLimitsFromCapacity: function () {
        var p = this.capacityModal.problems[0];
        if (!p) return;
        this.capacityModal.open = false;
        Alpine.store('limitsModal').show(p.product_id, p.product_name, p.fulfilment_date);
      },

      // Vullen en parsen van de capacity-modal: order-detail-capaciteit.js.
      _kanCapaciteitOverrulen: function () {
        return !!this.$root.querySelector('.order-detail-modal--capacity');
      },
      _openCapacityModal: function (err, problems, productName, retry) {
        window.OrderDetailCapaciteit.vulModal(this.capacityModal, err, problems, productName, retry);
      },

      /**
       * Interne implementatie van addLine. Bij capacity-overschrijding
       * (HTTP 400 met capacity: true) toont een confirm-dialog;
       * bij JA roept zichzelf opnieuw aan met force=true zodat de server
       * de capacity-check overslaat.
       */
      _doAddLine: function (detail, force) {
        var self = this;
        self.addingProduct = true;

        fetch('/orders/' + self.orderId + '/lines/add/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': self._getCsrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify(detail.isFree
            ? {
              free_amount: detail.freeAmount,
              quantity: detail.qty,
              preset_id: detail.presetId || undefined,
              vat_category_id: detail.vatCategoryId || undefined,
              description: detail.description || '',
              force: !!force
            }
            : {
              // De gekozen variant, niet het hoofdproduct: dat is sinds 28 sep 2026
              // niet los te bestellen (voorraad en prijs horen bij de variant).
              product_id: detail.variantId || detail.productId,
              quantity: detail.qty,
              force: !!force
            })
        })
          .then(function (response) {
            return response.json().then(function (result) {
              return { status: response.status, body: result };
            });
          })
          .then(function (resp) {
            if (resp.body.ok === true) {
              var line = resp.body.line;
              // R8.3 dedup-merge: server kan bestaande line.id teruggeven.
              var existingIdx = -1;
              for (var k = 0; k < self.orderLines.length; k++) {
                if (self.orderLines[k].id === line.id) { existingIdx = k; break; }
              }
              if (existingIdx !== -1) {
                self.orderLines[existingIdx].quantity = line.qty;
                self.orderLines[existingIdx].unitPriceIncl = parseFloat(line.unit_price).toFixed(2);
                self.orderLines = self.orderLines.slice();
              } else {
                self.orderLines.push({
                  id: line.id,
                  productId: line.product_id,
                  productName: line.product_name,
                  sku: line.sku || '',
                  imageUrl: detail.product && detail.product.image_url ? detail.product.image_url : null,
                  quantity: line.qty,
                  unitPriceIncl: parseFloat(line.unit_price).toFixed(2)
                });
              }
              // Borg een split-allocatie-entry voor de nieuwe regel (anders Sentry-ruis
              // op de split-tabel-binding zodra er een regel bijkomt).
              if (self._ensureSplitAllocation) self._ensureSplitAllocation(line.id);
              if (line.total_price_excl !== undefined && line.total_tax !== undefined) {
                var excl = parseFloat(line.total_price_excl) || 0;
                var tax = parseFloat(line.total_tax) || 0;
                self.lineTaxRatios[line.id] = excl > 0 ? tax / excl : 0;
                self.lineTaxRatios = Object.assign({}, self.lineTaxRatios);
              }
              self.hasUnsavedChanges = true;
              if (force) {
                self._toast('success', gettext('Toegevoegd boven capaciteit'));
              } else {
                self._toast('success', gettext('Toegevoegd'));
              }
              return;
            }
            // R8.5: capacity-overschrijding -> nette modal ipv window.confirm.
            var err = resp.body.error || gettext('Onbekende fout');
            var isCapacity = resp.status === 400 && resp.body.capacity === true;
            if (isCapacity && !force && self._kanCapaciteitOverrulen()) {
              self.addingProduct = false;
              var naam = (detail.product && detail.product.name) ? detail.product.name : '';
              self._openCapacityModal(err, resp.body.capacity_problems, naam, function () {
                self._doAddLine(detail, true);
              });
              return;
            }
            self._toast('error', err);
          })
          .catch(function () {
            self._toast('error', gettext('Netwerkfout bij toevoegen'));
          })
          .finally(function () {
            self.addingProduct = false;
          });
      },

      // ═══════════════════════════════════════════════════════════════
      // REMARKS & NOTES
      // ═══════════════════════════════════════════════════════════════
      get remarksCharCount() {
        return this.remarks.length;
      },

      get remarksNearLimit() {
        return this.remarks.length > 4500;
      },

      saveRemarks: function () {
        var self = this;
        this.savingRemarks = true;
        this.remarksSyncError = '';

        var requestId = 'remarks-' + Date.now() + '-' + Math.random().toString(36).substr(2, 9);

        this._apiRequest('/orders/' + this.orderId + '/remarks/update/', 'POST', {
          remarks: this.remarks,
          request_id: requestId
        })
          .then(function (result) {
            var isSuccess = result.ok === true || result.success === true;

            if (isSuccess) {
              self._toast('success', gettext('Opmerkingen opgeslagen'));

              if (result.woo_sync_ok === false) {
                var warningMsg = result.warning || gettext('WooCommerce sync mislukt');
                var opId = result.operation_id ? ' (operation_id: ' + result.operation_id + ')' : '';
                self.remarksSyncError = warningMsg + opId;
              } else {
                self.remarksSyncError = '';
              }
            } else {
              var errorMsg = result.error || gettext('Onbekende fout');
              self._toast('error', zin(gettext('Fout bij opslaan opmerkingen: %(fout)s'), { fout: errorMsg }));
            }
          })
          .catch(function (error) {
            console.error('[order-detail] Error saving remarks:', error);
            var errorMsg = error.message;
            if (error.message.indexOf('Request failed') !== -1) {
              errorMsg = gettext('Server fout bij opslaan opmerkingen. Probeer het opnieuw.');
            }
            self._toast('error', zin(gettext('Fout bij opslaan opmerkingen: %(fout)s'), { fout: errorMsg }));
            self.remarksSyncError = '';
          })
          .finally(function () {
            self.savingRemarks = false;
          });
      },

      retryRemarksSync: function () {
        var self = this;
        var requestId = 'remarks-retry-' + Date.now() + '-' + Math.random().toString(36).substr(2, 9);

        this._apiRequest('/orders/' + this.orderId + '/remarks/update/', 'POST', {
          remarks: this.remarks,
          request_id: requestId
        })
          .then(function (result) {
            if (result.success && result.woo_sync && result.woo_sync.success) {
              self.remarksSyncError = '';
              self._toast('success', gettext('WooCommerce sync succesvol'));
            } else {
              var errorMsg = (result.woo_sync && result.woo_sync.error) || 'WooCommerce sync failed';
              self.remarksSyncError = errorMsg;
            }
          })
          .catch(function (error) {
            console.error('Error retrying remarks sync:', error);
            self.remarksSyncError = zin(gettext('Fout bij opnieuw proberen: %(fout)s'), { fout: error.message });
          });
      },

      // SPLIT ORDER MODAL — state + methodes staan in
      // static/js/order-detail-split.js, geinstalleerd via init().

      // ═══════════════════════════════════════════════════════════════
      // LOG & HISTORY — Alpine-reactive (structured data, not HTML)
      // ═══════════════════════════════════════════════════════════════
      openLogModal: function (operationId) {
        var log = this.splitLogs[operationId];
        if (!log) {
          alert(gettext('Log details niet gevonden'));
          return;
        }
        this.logModalData = log;
        this.logModalOpen = true;
      },

      closeLogModal: function () {
        this.logModalOpen = false;
        this.logModalData = null;
      },

      formatJson: function (obj) {
        if (!obj) return '';
        return JSON.stringify(obj, null, 2);
      },

      // ═══════════════════════════════════════════════════════════════
      // QUICK READY BUTTONS
      // ═══════════════════════════════════════════════════════════════
      onReadySubmit: function (event, newStatus, label) {
        event.preventDefault();
        var form = event.target;
        var isPickup = newStatus === 'ready_pickup';
        showConfirm({
          title: label,
          desc: isPickup
            ? 'Weet je zeker dat je deze bestelling als klaar voor afhalen wilt markeren? De klant ontvangt een email.'
            : 'Weet je zeker dat je deze bestelling als klaar voor verzending wilt markeren? De klant ontvangt een email.',
          confirmText: 'Ja, markeren',
          onConfirm: function () {
            form.submit();
          }
        });
      },

      // STATUS FORM
      // ═══════════════════════════════════════════════════════════════
      onStatusSubmit: function (event) {
        var select = event.target.querySelector('select[name="new_status"]');
        if (select && select.value === 'cancelled') {
          event.preventDefault();
          var form = event.target;
          showConfirm({
            title: 'Order annuleren?',
            desc: 'Weet je zeker dat je deze order wilt annuleren?',
            confirmText: 'Ja, annuleren',
            danger: true,
            inputLabel: 'Reden voor annulering (optioneel)',
            inputPlaceholder: 'Bijv. product niet op voorraad, klantverzoek...',
            onConfirm: function (reason) {
              var textarea = form.querySelector('textarea[name="cancellation_reason"]');
              if (textarea && reason) textarea.value = reason;
              form.submit();
            }
          });
        }
      }
    };
  });
});
