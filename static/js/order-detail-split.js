/**
 * Split-modal state en methodes voor order-detail.
 *
 * Wordt geinstalleerd op het `orderDetail` Alpine-component via
 * `window.installSplitState(this)` in `order-detail.js::init()`. Dat patroon
 * (i.p.v. Alpine.data('orderDetailSplit', ...) mixen) hebben we gekozen omdat
 * alle method-bindings via `self` blijven werken zonder Alpine-context-magie.
 *
 * Computed waardes (canExecuteSplit, splitRemaining, childTotal, ...) zijn
 * gewone methodes en worden in de template als `foo()` aangeroepen. Een via
 * `Object.defineProperty` op het runtime-component geprikte getter ziet Alpine
 * niet in zijn expressie-scope (geeft "is not defined"); een methode wel.
 *
 * Bevat alleen split-state. Order-state (orderLines, hasUnsavedChanges, etc.)
 * en CSRF/API/toast-utilities blijven in `order-detail.js`. We gebruiken
 * `self.orderLines`, `self._apiRequest()` en `self._toast()` van de parent.
 *
 * Viewport-detection: matchMedia (max-width: 720px) bepaalt of de body de
 * tabel- of wizard-variant toont. Allocaties + pickup-dates blijven behouden
 * bij een viewport-switch midden in de flow.
 *
 * Browser-baseline (zie CLAUDE.md): Safari 14 / iOS 14 — matchMedia met
 * addEventListener('change', ...) zit binnen die baseline; addListener (deprecated)
 * is niet nodig.
 */
(function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands (BO04T062).
  const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  const zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

  /**
   * Mail-status dict (order_number -> "sent"|"failed"|"skipped_recurring"|
   * "skipped_counter") naar een klant-bevestigingsmail-zin voor de success-card.
   */
  function summarizeMailStatus(mailStatus) {
    if (!mailStatus) return '';
    var values = Object.keys(mailStatus).map(function (k) { return mailStatus[k]; });
    if (values.length === 0) return '';
    var allSent = values.every(function (v) { return v === 'sent'; });
    if (allSent) return gettext('Bevestigingsmail is verzonden naar de klant.');
    var allRecurring = values.every(function (v) { return v === 'skipped_recurring'; });
    if (allRecurring) {
      return gettext('Geen bevestigingsmail (recurring-bestelling heeft eigen mail-pad).');
    }
    var allCounter = values.every(function (v) { return v === 'skipped_counter'; });
    if (allCounter) return gettext('Geen bevestigingsmail (toonbankverkoop).');
    var anyFailed = values.some(function (v) { return v === 'failed'; });
    if (anyFailed) {
      return gettext('Bevestigingsmail kon niet voor alle deelorders verstuurd worden. Bekijk de split-log.');
    }
    return gettext('Bevestigingsmail-status gemixt; bekijk de split-log.');
  }

  function installSplitState(self) {
    // ── State ───────────────────────────────────────────────────────────
    self.splitModalOpen = false;
    self.splitChildCount = 2;
    self.splitAllocations = {};
    self.splitPickupDates = { 0: '', 1: '', 2: '', 3: '' };
    self.splitExecuting = false;
    self.splitError = '';
    self.splitSuccess = null;
    self.splitWizardStep = 1;
    self.splitViewMode = 'table';

    // ── Helpers ─────────────────────────────────────────────────────────
    self._initSplitAllocations = function () {
      var alloc = {};
      self.orderLines.forEach(function (line) {
        alloc[line.id] = { 0: 0, 1: 0, 2: 0, 3: 0 };
      });
      self.splitAllocations = alloc;
      self.splitPickupDates = { 0: '', 1: '', 2: '', 3: '' };
    };

    // Borg een lege allocatie-entry voor een net (client-side) toegevoegde regel.
    // De split-tabel-binding `splitAllocations[line.id][j-1]` is een x-model (heeft
    // een lvalue nodig, dus geen `|| {}`-vangnet); zonder entry raakt Alpine undefined
    // -> Sentry-ruis bij elke regel-toevoeging. Aangeroepen vanuit _doAddLine.
    self._ensureSplitAllocation = function (lineId) {
      if (lineId != null && !self.splitAllocations[lineId]) {
        self.splitAllocations[lineId] = { 0: 0, 1: 0, 2: 0, 3: 0 };
        self.splitAllocations = Object.assign({}, self.splitAllocations);
      }
    };

    self.openSplitModal = function () {
      self.splitModalOpen = true;
      self.splitError = '';
      self.splitSuccess = null;
      self.splitExecuting = false;
      self.splitWizardStep = 1;
      self._initSplitAllocations();
    };

    self.closeSplitModal = function () {
      self.splitModalOpen = false;
    };

    self.onChildCountChange = function () {
      self.orderLines.forEach(function (line) {
        if (self.splitAllocations[line.id]) {
          for (var i = self.splitChildCount; i < 4; i++) {
            self.splitAllocations[line.id][i] = 0;
          }
        }
      });
      self.splitAllocations = Object.assign({}, self.splitAllocations);
    };

    // ── Reactive getters via methods ───────────────────────────────────
    self.splitRemaining = function (lineId) {
      var line = self.orderLines.find(function (l) { return l.id === lineId; });
      if (!line) return 0;
      var available = parseInt(line.quantity) || 0;
      var alloc = self.splitAllocations[lineId] || {};
      var totalAllocated = 0;
      for (var i = 0; i < self.splitChildCount; i++) {
        totalAllocated += parseInt(alloc[i]) || 0;
      }
      return available - totalAllocated;
    };

    self.splitRowHasError = function (lineId) {
      return self.splitRemaining(lineId) < 0;
    };

    self.childTotal = function (j) {
      var idx = j - 1;
      var total = 0;
      self.orderLines.forEach(function (line) {
        var alloc = self.splitAllocations[line.id] || {};
        var qty = parseInt(alloc[idx]) || 0;
        var unit = parseFloat(line.unitPriceIncl) || 0;
        total += qty * unit;
      });
      return total;
    };

    // ── Globale verdeel-acties ─────────────────────────────────────────
    self.splitDistributeEvenly = function () {
      var n = self.splitChildCount;
      self.orderLines.forEach(function (line) {
        var qty = parseInt(line.quantity) || 0;
        var base = Math.floor(qty / n);
        var per = { 0: 0, 1: 0, 2: 0, 3: 0 };
        for (var i = 0; i < n; i++) per[i] = base;
        per[0] += qty - base * n;
        self.splitAllocations[line.id] = per;
      });
      self.splitAllocations = Object.assign({}, self.splitAllocations);
    };

    self.splitReset = function () {
      self.orderLines.forEach(function (line) {
        self.splitAllocations[line.id] = { 0: 0, 1: 0, 2: 0, 3: 0 };
      });
      self.splitAllocations = Object.assign({}, self.splitAllocations);
    };

    // ── Wizard navigatie ───────────────────────────────────────────────
    self.wizardCanContinue = function () {
      for (var i = 0; i < self.splitChildCount; i++) {
        if (!self.splitPickupDates[i]) return false;
      }
      return true;
    };

    self.wizardNext = function () {
      if (self.wizardCanContinue()) self.splitWizardStep = 2;
    };

    self.wizardBack = function () {
      self.splitWizardStep = 1;
    };

    self.stepperInc = function (lineId, j) {
      var idx = j - 1;
      var alloc = self.splitAllocations[lineId] || { 0: 0, 1: 0, 2: 0, 3: 0 };
      var line = self.orderLines.find(function (l) { return l.id === lineId; });
      var max = line ? parseInt(line.quantity) || 0 : 0;
      var current = parseInt(alloc[idx]) || 0;
      // Som van alle allocaties mag total niet overschrijden
      var otherSum = 0;
      for (var i = 0; i < self.splitChildCount; i++) {
        if (i !== idx) otherSum += parseInt(alloc[i]) || 0;
      }
      if (current + otherSum >= max) return;
      alloc[idx] = current + 1;
      self.splitAllocations[lineId] = Object.assign({}, alloc);
      self.splitAllocations = Object.assign({}, self.splitAllocations);
    };

    self.stepperDec = function (lineId, j) {
      var idx = j - 1;
      var alloc = self.splitAllocations[lineId] || { 0: 0, 1: 0, 2: 0, 3: 0 };
      var current = parseInt(alloc[idx]) || 0;
      if (current <= 0) return;
      alloc[idx] = current - 1;
      self.splitAllocations[lineId] = Object.assign({}, alloc);
      self.splitAllocations = Object.assign({}, self.splitAllocations);
    };

    // ── Computed: canExecuteSplit (methode, net als de buren hierboven) ─
    self.canExecuteSplit = function () {
      if (self.splitExecuting) return false;
      var hasAnyAllocation = false;
      var allValid = true;
      for (var k = 0; k < self.orderLines.length; k++) {
        var line = self.orderLines[k];
        if (self.splitRemaining(line.id) < 0) allValid = false;
        var alloc = self.splitAllocations[line.id] || {};
        for (var i = 0; i < self.splitChildCount; i++) {
          if ((parseInt(alloc[i]) || 0) > 0) hasAnyAllocation = true;
        }
      }
      if (!hasAnyAllocation || !allValid) return false;
      for (var p = 0; p < self.splitChildCount; p++) {
        if (!self.splitPickupDates[p]) return false;
      }
      return true;
    };

    // ── Execute ────────────────────────────────────────────────────────
    self.executeSplit = function () {
      var childCount = self.splitChildCount;
      var allocations = {};
      var childPickupDates = {};
      self.orderLines.forEach(function (line) {
        var lineAllocations = {};
        var alloc = self.splitAllocations[line.id] || {};
        for (var j = 0; j < childCount; j++) {
          var qty = parseInt(alloc[j]) || 0;
          if (qty > 0) lineAllocations[String(j + 1)] = qty;
        }
        if (Object.keys(lineAllocations).length > 0) {
          allocations[String(line.id)] = lineAllocations;
        }
      });
      for (var i = 1; i <= childCount; i++) {
        var dateVal = self.splitPickupDates[i - 1];
        if (!dateVal) {
          self.splitError = zin(gettext('Pickup date voor nieuwe bestelling #%(nr)s is verplicht.'), { nr: i });
          return;
        }
        childPickupDates[String(i)] = dateVal;
      }
      if (Object.keys(allocations).length === 0) {
        self.splitError = gettext('Je moet minstens één orderregel toewijzen aan een nieuwe bestelling.');
        return;
      }

      self.splitExecuting = true;
      self.splitError = '';

      self._apiRequest('/orders/' + self.orderId + '/split/execute/', 'POST', {
        child_count: childCount,
        allocations: allocations,
        child_pickup_dates: childPickupDates,
      })
        .then(function (result) {
          if (result.split_ok) {
            self.splitSuccess = {
              childCount: result.children.length,
              children: result.children,
              mailStatus: result.mail_status || {},
              mailStatusText: summarizeMailStatus(result.mail_status),
            };
            self.splitModalOpen = false;
          } else {
            var errorMessages = [];
            if (result.errors && Array.isArray(result.errors)) {
              errorMessages = errorMessages.concat(result.errors);
            }
            if (result.line_errors) {
              self.orderLines.forEach(function (line) {
                var lineIdStr = String(line.id);
                if (result.line_errors[lineIdStr]) {
                  errorMessages.push(line.productName + ': ' + result.line_errors[lineIdStr]);
                }
              });
            }
            if (errorMessages.length === 0) {
              errorMessages.push(result.error || gettext('Onbekende fout'));
            }
            self.splitError = errorMessages.join('\n');
          }
        })
        .catch(function (error) {
          console.error('[order-detail-split] Error executing split:', error);
          self._toast('error', zin(gettext('Fout bij splitsen: %(fout)s'), { fout: error.message }));
        })
        .finally(function () {
          self.splitExecuting = false;
        });
    };

    self.dismissSplitSuccess = function () {
      self.splitSuccess = null;
    };

    // ── Viewport-detection ─────────────────────────────────────────────
    var mq = window.matchMedia('(max-width: 720px)');
    self.splitViewMode = mq.matches ? 'wizard' : 'table';
    mq.addEventListener('change', function (e) {
      self.splitViewMode = e.matches ? 'wizard' : 'table';
    });

    // Allocaties alvast vullen op basis van de al-geladen orderLines. De
    // tabel-binding `splitAllocations[line.id][j-1]` (zonder `|| {}`-vangnet,
    // want x-model heeft een lvalue nodig) wordt door Alpine direct bij het
    // laden geevalueerd; zonder deze pre-fill geeft dat console-ruis tot de
    // modal opengaat. openSplitModal() reset het daarna alsnog.
    self._initSplitAllocations();
  }

  window.installSplitState = installSplitState;
})();
