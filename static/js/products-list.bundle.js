"use strict";
(() => {
  // static/js/products-list/taal.js
  var gettext = window.django && typeof django.gettext === "function" ? django.gettext : function(s) {
    return s;
  };
  var ngettext = window.django && typeof django.ngettext === "function" ? django.ngettext : function(een, meer, n) {
    return n === 1 ? een : meer;
  };
  var pgettext = window.django && typeof django.pgettext === "function" ? django.pgettext : function(c, s) {
    return s;
  };
  var zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
  var taal = (document.documentElement.getAttribute("lang") || "nl").toLowerCase().slice(0, 2);
  var locale = { en: "en-GB", de: "de-DE", fr: "fr-FR" }[taal] || "nl-NL";
  function weekdagKort(dagNummer) {
    return new Date(2026, 10, 15 + dagNummer).toLocaleDateString(locale, { weekday: "short" });
  }
  function datumKort(datum) {
    return datum.toLocaleDateString(locale, { day: "numeric", month: "short" });
  }

  // static/js/products-list/state.js
  function initialProductsListState() {
    return {
      // Data
      products: [],
      categories: [],
      // Filter / tab state
      tab: "active",
      search: "",
      sortField: "name",
      sortDir: "asc",
      // UI state
      loading: false,
      isSearching: false,
      showSortPopover: false,
      showBulkCategory: false,
      openMenuId: null,
      // Selection
      selectedIds: [],
      // Variant expand
      expandedParents: [],
      // Action sheet (mobile)
      asOpen: false,
      asProduct: null,
      // Dupliceren-modal
      showDuplicate: false,
      dupProduct: null,
      dupName: "",
      dupCopyPrices: true,
      dupCopyCategories: true,
      dupCopyRecipe: false,
      dupZichtbaar: false,
      // QuickView
      qvOpen: false,
      qvData: null,
      qvIndex: -1,
      // QuickView availability
      qvAvailMode: "always",
      qvSeasonDays: false,
      // QuickView voorraad. voorraadActief = de bakkerij-brede schakelaar (tab
      // Recepturen); staat die uit, dan blijft de rij weg. qvVoorraadStand is het
      // invoerveld; de stand ernaast komt altijd van de server.
      voorraadActief: false,
      qvVoorraadStand: null,
      // QuickView changelog (lazy)
      qvChangelog: [],
      qvChangelogOpen: false,
      qvChangelogLoaded: false,
      // Weetje state
      weetje: null,
      // Search debounce
      _searchTimeout: null,
      _keyHandler: null,
      // Category management
      catItems: [],
      catLoading: false,
      catLoaded: false,
      catEditId: null,
      catEditField: null,
      catEditValue: "",
      catNewName: "",
      catAdding: false,
      catDragId: null,
      _catDrag: null,
      _catBeforeDrag: null,
      // Producten sorteren (per-categorie sleep-paneel)
      sortPanelOpen: false,
      sortCatId: null,
      sortCatName: "",
      sortProducts: [],
      sortLoading: false,
      sortSaving: false,
      sortSavedFlash: false,
      sortDragId: null,
      _sortDrag: null,
      _sortBeforeDrag: null,
      _sortSeq: 0,
      _sortSavedTimer: null,
      // ── Computed: filtered + sorted products ─────────────
      get filteredProducts() {
        var results = this.products.slice();
        if (this.sortField) {
          var field = this.sortField;
          var dir = this.sortDir;
          var self = this;
          results.sort(function(a, b) {
            var cmp = 0;
            if (field === "name") {
              cmp = a.name.localeCompare(b.name, "nl");
            } else if (field === "category") {
              cmp = (self._categoryName(a) || "").localeCompare(self._categoryName(b) || "", "nl");
            } else if (field === "price") {
              cmp = (self._defaultPriceNum(a) || 0) - (self._defaultPriceNum(b) || 0);
            } else if (field === "variants") {
              var aLen = (a.variants || []).length;
              var bLen = (b.variants || []).length;
              cmp = aLen - bLen;
            } else if (field === "status") {
              cmp = self._statusRank(a) - self._statusRank(b);
            }
            return dir === "desc" ? -cmp : cmp;
          });
        }
        return results;
      },
      // ── Computed: table rows (parents + expanded variants) ──
      get tableRows() {
        var rows = [];
        var self = this;
        this.filteredProducts.forEach(function(product) {
          rows.push({ type: "parent", product });
          if (product.variants && product.variants.length > 0 && self.isExpanded(product.id)) {
            product.variants.forEach(function(variant) {
              rows.push({ type: "variant", product: variant, parentId: product.id });
            });
          }
        });
        return rows;
      },
      // ── Selection count ─────────────────────────────────
      get selectedCount() {
        return this.selectedIds.length;
      },
      // ── QuickView counters ──────────────────────────────
      get qvCounter() {
        return zin(gettext("%(nummer)s van %(totaal)s"), { nummer: this.qvIndex + 1, totaal: this.filteredProducts.length });
      },
      get qvHasPrev() {
        return this.qvIndex > 0;
      },
      get qvHasNext() {
        return this.qvIndex < this.filteredProducts.length - 1;
      }
    };
  }

  // static/js/products-list/init.js
  var InitMixin = {
    init: function() {
      var catEl = document.getElementById("categories-data");
      if (catEl) {
        this.categories = JSON.parse(catEl.textContent);
      }
      var voorraadEl = document.getElementById("voorraad-actief-data");
      if (voorraadEl) {
        this.voorraadActief = JSON.parse(voorraadEl.textContent);
      }
      var hash = window.location.hash.replace("#", "");
      if (["inactive", "archived", "categorieen", "keuzelijsten"].indexOf(hash) !== -1) {
        this.tab = hash;
      }
      this.fetchCategories();
      if (this.tab === "keuzelijsten") {
        this.$nextTick(function() {
          window.dispatchEvent(new CustomEvent("keuzelijsten-open"));
        });
      } else if (this.tab !== "categorieen") {
        this.fetchProducts();
      }
      var weetjeSelf = this;
      loadWeetje().then(function(w) {
        weetjeSelf.weetje = w;
      });
      var self = this;
      this._keyHandler = function(e) {
        if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
        if (self.qvOpen) {
          if (e.key === "Escape") {
            self.closeQuickView();
            e.preventDefault();
          }
          if (e.key === "j" || e.key === "ArrowDown") {
            self.qvNav(1);
            e.preventDefault();
          }
          if (e.key === "k" || e.key === "ArrowUp") {
            self.qvNav(-1);
            e.preventDefault();
          }
        }
      };
      document.addEventListener("keydown", this._keyHandler);
    },
    destroy: function() {
      if (this._keyHandler) {
        document.removeEventListener("keydown", this._keyHandler);
      }
    },
    // ── Fetch products from API ──────────────────────────
    fetchProducts: function() {
      var self = this;
      this.loading = true;
      var params = new URLSearchParams({ tab: this.tab });
      if (this.search) params.set("q", this.search);
      fetch("/api/products/manage/?" + params.toString(), {
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        self.products = data;
      }).catch(function() {
        showToast("error", gettext("Producten laden mislukt"));
      }).finally(function() {
        self.loading = false;
      });
    }
  };

  // static/js/products-list/ui.js
  var UiMixin = {
    switchTab: function(tab) {
      this.tab = tab;
      this.selectedIds = [];
      this.expandedParents = [];
      this.closeQuickView();
      window.location.hash = tab === "active" ? "" : tab;
      if (tab === "categorieen") {
        if (!this.catLoaded) this.fetchCategories();
      } else if (tab === "keuzelijsten") {
        window.dispatchEvent(new CustomEvent("keuzelijsten-open"));
      } else {
        this.fetchProducts();
      }
    },
    // ── Search ───────────────────────────────────────────
    toggleSearch: function() {
      this.isSearching = !this.isSearching;
      this.showSortPopover = false;
      if (this.isSearching) {
        var self = this;
        this.$nextTick(function() {
          if (self.$refs.searchInput) self.$refs.searchInput.focus();
        });
      } else {
        this.search = "";
        this.fetchProducts();
      }
    },
    onSearch: function() {
      var self = this;
      clearTimeout(this._searchTimeout);
      this._searchTimeout = setTimeout(function() {
        self.fetchProducts();
      }, 300);
    },
    // ── Sort ─────────────────────────────────────────────
    sort: function(field, dir) {
      this.sortField = field;
      this.sortDir = dir;
      this.showSortPopover = false;
    },
    sortColumn: function(field) {
      if (this.sortField === field) {
        this.sortDir = this.sortDir === "asc" ? "desc" : "asc";
      } else {
        this.sortField = field;
        this.sortDir = "asc";
      }
    }
  };

  // static/js/products-list/selection.js
  var SelectionMixin = {
    toggleSelect: function(id) {
      var idx = this.selectedIds.indexOf(id);
      if (idx === -1) {
        this.selectedIds.push(id);
      } else {
        this.selectedIds.splice(idx, 1);
      }
    },
    selectAll: function(event) {
      if (event.target.checked) {
        this.selectedIds = this.filteredProducts.map(function(p) {
          return p.id;
        });
      } else {
        this.selectedIds = [];
      }
    },
    isSelected: function(id) {
      return this.selectedIds.indexOf(id) !== -1;
    },
    // selectedCount getter zit in state.js (Object.assign ondersteunt geen getter-mixing)
    // ── Variant expand/collapse ──────────────────────────
    toggleExpand: function(productId) {
      var idx = this.expandedParents.indexOf(productId);
      if (idx === -1) {
        this.expandedParents.push(productId);
      } else {
        this.expandedParents.splice(idx, 1);
      }
    },
    isExpanded: function(productId) {
      return this.expandedParents.indexOf(productId) !== -1;
    }
  };

  // static/js/products-list/menu.js
  var MenuMixin = {
    openMenu: function(id) {
      this.openMenuId = this.openMenuId === id ? null : id;
    },
    closeMenu: function() {
      this.openMenuId = null;
    },
    // ── Action sheet (mobile) ────────────────────────────
    openActionSheet: function(product) {
      this.asProduct = product;
      this.asOpen = true;
    },
    closeActionSheet: function() {
      this.asOpen = false;
      this.asProduct = null;
    }
  };

  // static/js/products-list/quickview.js
  var QuickviewMixin = {
    openQuickView: function(productId) {
      this.closeMenu();
      var idx = this.filteredProducts.findIndex(function(p) {
        return p.id === productId;
      });
      if (idx === -1) return;
      this.qvIndex = idx;
      this.qvData = this.filteredProducts[idx];
      this.qvSeasonDays = !!(this.qvData.available_days && this.qvData.available_days.length > 0);
      this.qvVoorraadStand = this.qvData.voorraad_totaal;
      this._initQvAvailMode();
      this.qvOpen = true;
      this._resetChangelog();
    },
    closeQuickView: function() {
      this.qvOpen = false;
      this.qvData = null;
      this.qvIndex = -1;
      this.qvSeasonDays = false;
      this._resetChangelog();
    },
    qvNav: function(dir) {
      var newIdx = this.qvIndex + dir;
      if (newIdx < 0 || newIdx >= this.filteredProducts.length) return;
      this.qvIndex = newIdx;
      this.qvData = this.filteredProducts[newIdx];
      this.qvSeasonDays = !!(this.qvData.available_days && this.qvData.available_days.length > 0);
      this.qvVoorraadStand = this.qvData.voorraad_totaal;
      this._initQvAvailMode();
      this._resetChangelog();
    },
    // qvCounter, qvHasPrev, qvHasNext getters zitten in state.js
    // (Object.assign ondersteunt geen getter-mixing)
    // ── QuickView toggles + changelog ─────────────────────
    qvToggleActive: function() {
      var self = this;
      var product = this.qvData;
      if (!product) return;
      fetch("/api/products/manage/" + product.id + "/toggle/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ field: "is_active" })
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        product.is_active = data.is_active;
        showToast("success", data.is_active ? gettext("Product geactiveerd") : gettext("Product gedeactiveerd"));
      }).catch(function() {
        showToast("error", gettext("Actie mislukt"));
      });
    },
    // De UI toont "Zichtbaar in webshop" (aan = zichtbaar); het veld eronder is
    // hide_from_webshop (aan = verborgen), dus de toggle werkt geinverteerd.
    qvToggleWebshopVisible: function() {
      var self = this;
      var product = this.qvData;
      if (!product) return;
      fetch("/api/products/manage/" + product.id + "/toggle/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ field: "hide_from_webshop" })
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        product.hide_from_webshop = data.hide_from_webshop;
        var catHidden = (product.category_ids || []).some(function(cid) {
          var cat = self.catItems.find(function(c) {
            return c.id === cid;
          });
          return !!(cat && cat.hide_products_from_webshop);
        });
        product.kassa_only = data.hide_from_webshop || catHidden;
        showToast("success", data.hide_from_webshop ? gettext("Alleen aan de kassa") : gettext("Zichtbaar in de webshop"));
      }).catch(function() {
        showToast("error", gettext("Actie mislukt"));
      });
    },
    qvTogglePriceAvailable: function(priceId) {
      var self = this;
      var product = this.qvData;
      if (!product) return;
      fetch("/api/product-prices/" + priceId + "/toggle-available/", {
        method: "PATCH",
        headers: { "X-CSRFToken": this._csrfToken() },
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        var prices = product.prices || [];
        for (var i = 0; i < prices.length; i++) {
          if (prices[i].id === priceId) {
            prices[i].is_available = data.is_available;
            break;
          }
        }
        showToast("success", data.is_available ? gettext("Prijs actief") : gettext("Prijs verborgen"));
      }).catch(function() {
        showToast("error", gettext("Actie mislukt"));
      });
    },
    qvToggleChangelog: function() {
      this.qvChangelogOpen = !this.qvChangelogOpen;
      if (this.qvChangelogOpen && !this.qvChangelogLoaded) {
        this.qvLoadChangelog();
      }
    },
    qvLoadChangelog: function() {
      var self = this;
      if (!this.qvData) return;
      fetch("/api/products/manage/" + this.qvData.id + "/changelog/", {
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        self.qvChangelog = data.slice(0, 5);
        self.qvChangelogLoaded = true;
      }).catch(function() {
        showToast("error", gettext("Geschiedenis laden mislukt"));
      });
    },
    _resetChangelog: function() {
      this.qvChangelog = [];
      this.qvChangelogOpen = false;
      this.qvChangelogLoaded = false;
    },
    // ── QuickView availability editing ─────────────────
    _initQvAvailMode: function() {
      var p = this.qvData;
      if (!p) {
        this.qvAvailMode = "always";
        return;
      }
      if (p.available_from || p.available_until) {
        this.qvAvailMode = "season";
        return;
      }
      if (p.available_days && p.available_days.length > 0) {
        this.qvAvailMode = "days";
        return;
      }
      this.qvAvailMode = "always";
    },
    qvSetAvailMode: function(mode) {
      if (mode === this.qvAvailMode) return;
      this.qvAvailMode = mode;
      var p = this.qvData;
      if (!p) return;
      var data = {};
      var hasChanges = false;
      if (mode === "always") {
        if (p.available_from) {
          data.available_from = null;
          hasChanges = true;
        }
        if (p.available_until) {
          data.available_until = null;
          hasChanges = true;
        }
        if (p.available_days && p.available_days.length > 0) {
          data.available_days = [];
          hasChanges = true;
        }
        p.available_from = null;
        p.available_until = null;
        p.available_days = [];
      } else if (mode === "days") {
        if (p.available_from) {
          data.available_from = null;
          hasChanges = true;
        }
        if (p.available_until) {
          data.available_until = null;
          hasChanges = true;
        }
        p.available_from = null;
        p.available_until = null;
        if (!p.available_days) p.available_days = [];
      } else if (mode === "season") {
        if (!p.available_days) p.available_days = [];
      }
      if (hasChanges) {
        this._qvPatchAvailability(data);
      }
    },
    qvToggleDay: function(dayNum) {
      var p = this.qvData;
      if (!p) return;
      if (!p.available_days) p.available_days = [];
      var idx = p.available_days.indexOf(dayNum);
      if (idx === -1) {
        p.available_days.push(dayNum);
        p.available_days.sort();
      } else {
        p.available_days.splice(idx, 1);
      }
      this._qvPatchAvailability({ available_days: p.available_days.slice() });
    },
    qvSetAvailField: function(field, value) {
      var p = this.qvData;
      if (!p) return;
      var val = value || null;
      if (p[field] === val) return;
      p[field] = val;
      var data = {};
      data[field] = val;
      this._qvPatchAvailability(data);
    },
    _qvPatchAvailability: function(data) {
      var product = this.qvData;
      if (!product) return;
      fetch("/api/products/manage/" + product.id + "/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify(data)
      }).then(function(resp) {
        if (resp.ok) {
          showToast("success", gettext("Beschikbaarheid opgeslagen"));
        } else {
          showToast("error", gettext("Opslaan mislukt"));
        }
      }).catch(function() {
        showToast("error", gettext("Opslaan mislukt"));
      });
    },
    // ── QuickView voorraad ───────────────────────────────
    // Zelfde buitendeur als het productformulier (PATCH op de product-API), zodat
    // opt-in en ijkpunt door dezelfde service lopen. De stand komt uit de respons
    // terug; nooit client-side uitrekenen, want de claims van andere kanalen kent
    // alleen de server.
    qvToggleVoorraad: function() {
      var product = this.qvData;
      if (!product) return;
      var aan = !product.houd_voorraad;
      var data = { houd_voorraad: aan };
      if (aan) {
        data.voorraad_stand = this.qvVoorraadStand != null ? this.qvVoorraadStand : 0;
      }
      this._qvPatchVoorraad(data, aan ? gettext("Voorraad bijhouden aan") : gettext("Voorraad bijhouden uit"));
    },
    qvSaveVoorraadStand: function() {
      var product = this.qvData;
      if (!product || !product.houd_voorraad) return;
      var stand = this.qvVoorraadStand != null ? this.qvVoorraadStand : 0;
      if (stand === product.voorraad_totaal) return;
      this._qvPatchVoorraad({ voorraad_stand: stand }, gettext("Voorraad opgeslagen"));
    },
    _qvPatchVoorraad: function(data, melding) {
      var self = this;
      var product = this.qvData;
      fetch("/api/products/manage/" + product.id + "/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify(data)
      }).then(function(resp) {
        if (!resp.ok) throw new Error("patch");
        return resp.json();
      }).then(function(body) {
        product.houd_voorraad = body.houd_voorraad;
        product.voorraad_totaal = body.voorraad_totaal;
        product.voorraad_beschikbaar = body.voorraad_beschikbaar;
        self.qvVoorraadStand = body.voorraad_totaal;
        showToast("success", melding);
      }).catch(function() {
        showToast("error", gettext("Opslaan mislukt"));
      });
    },
    // De telvorm "2 van 5 nog beschikbaar". Het totaal staat er bewust bij: bij
    // doorverkoop aan de balie moet "-2 van 5" leesbaar blijven.
    qvVoorraadSuffix: function(product) {
      if (!product || product.voorraad_beschikbaar == null) return "";
      if (product.voorraad_beschikbaar < 0) {
        return zin(gettext("van %(totaal)s, meer verkocht dan er lag"), { totaal: product.voorraad_totaal });
      }
      return zin(gettext("van %(totaal)s nog beschikbaar"), { totaal: product.voorraad_totaal });
    },
    // Een hoofdproduct met varianten houdt zelf geen voorraad: elke variant
    // telt apart (sinds 28 sep 2026), in de variant-editor van het formulier.
    qvHeeftVarianten: function(product) {
      return !!(product && (product.parent || product.variants && product.variants.length > 0));
    },
    qvVoorraadClass: function(product) {
      if (!product || product.voorraad_beschikbaar == null) return "";
      if (product.voorraad_beschikbaar <= 0) return "is-out";
      if (product.voorraad_beschikbaar <= (product.low_stock_threshold || 3)) return "is-low";
      return "";
    },
    _qvDayLabel: function(dayNum) {
      return dayNum >= 1 && dayNum <= 7 ? weekdagKort(dayNum % 7) : "";
    }
  };

  // static/js/products-list/kebab.js
  var KebabMixin = {
    // Dupliceren: eerst de modal met alle opties (productowner 10 dec 2026, "6b"); een kopie is een
    // concept tot de bakker hem direct zichtbaar maakt.
    duplicateProduct: function(product) {
      this.closeMenu();
      this.closeActionSheet();
      this.dupProduct = product;
      this.dupName = zin(gettext("%(naam)s (kopie)"), { naam: product.name });
      this.dupCopyPrices = true;
      this.dupCopyCategories = true;
      this.dupCopyRecipe = false;
      this.dupZichtbaar = false;
      this.showDuplicate = true;
    },
    closeDuplicate: function() {
      this.showDuplicate = false;
      this.dupProduct = null;
    },
    confirmDuplicate: function() {
      var self = this;
      var product = this.dupProduct;
      if (!product) return;
      fetch("/api/products/manage/" + product.id + "/duplicate/", {
        method: "POST",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({
          name: this.dupName,
          copy_prices: this.dupCopyPrices,
          copy_categories: this.dupCopyCategories,
          copy_recipe: this.dupCopyRecipe,
          zichtbaar: this.dupZichtbaar
        })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Failed");
        return resp.json();
      }).then(function(data) {
        showToast("success", zin(gettext("\u201C%(naam)s\u201D aangemaakt"), { naam: data.name }));
        self.closeDuplicate();
        self.fetchProducts();
      }).catch(function() {
        showToast("error", gettext("Dupliceren mislukt"));
      });
    },
    toggleActive: function(product) {
      var self = this;
      this.closeMenu();
      this.closeActionSheet();
      fetch("/api/products/manage/" + product.id + "/toggle/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ field: "is_active" })
      }).then(function(resp) {
        if (resp.ok) {
          showToast("success", zin(product.is_active ? gettext("%(naam)s gedeactiveerd") : gettext("%(naam)s geactiveerd"), { naam: product.name }));
          self.fetchProducts();
        }
      }).catch(function() {
        showToast("error", gettext("Actie mislukt"));
      });
    },
    confirmArchive: function(product) {
      var self = this;
      this.closeMenu();
      this.closeActionSheet();
      showConfirm({
        title: gettext("Archiveren"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt archiveren?"), { naam: product.name }),
        confirmText: gettext("Archiveren"),
        danger: true,
        onConfirm: function() {
          fetch("/api/products/manage/" + product.id + "/archive/", {
            method: "POST",
            headers: { "X-CSRFToken": self._csrfToken() },
            credentials: "same-origin"
          }).then(function(resp) {
            if (resp.ok) {
              showToast("success", zin(gettext("%(naam)s gearchiveerd"), { naam: product.name }));
              self.fetchProducts();
            }
          }).catch(function() {
            showToast("error", gettext("Archiveren mislukt"));
          });
        }
      });
    },
    restoreProduct: function(product) {
      var self = this;
      this.closeMenu();
      this.closeActionSheet();
      fetch("/api/products/manage/" + product.id + "/restore/", {
        method: "POST",
        headers: { "X-CSRFToken": self._csrfToken() },
        credentials: "same-origin"
      }).then(function(resp) {
        if (resp.ok) {
          showToast("success", zin(gettext("%(naam)s hersteld"), { naam: product.name }));
          self.fetchProducts();
        }
      }).catch(function() {
        showToast("error", gettext("Herstellen mislukt"));
      });
    }
  };

  // static/js/products-list/bulk.js
  var BulkMixin = {
    bulkActivate: function() {
      this._bulkAction(this.selectedIds, function(id, token) {
        return fetch("/api/products/manage/" + id + "/", {
          method: "PATCH",
          headers: {
            "X-CSRFToken": token,
            "Content-Type": "application/json"
          },
          credentials: "same-origin",
          body: JSON.stringify({ is_active: true })
        });
      }, gettext("Producten geactiveerd"));
    },
    bulkDeactivate: function() {
      this._bulkAction(this.selectedIds, function(id, token) {
        return fetch("/api/products/manage/" + id + "/", {
          method: "PATCH",
          headers: {
            "X-CSRFToken": token,
            "Content-Type": "application/json"
          },
          credentials: "same-origin",
          body: JSON.stringify({ is_active: false })
        });
      }, gettext("Producten gedeactiveerd"));
    },
    bulkArchive: function() {
      var self = this;
      var ids = this.selectedIds.slice();
      showConfirm({
        title: gettext("Archiveren"),
        desc: zin(gettext("%(aantal)s product(en) archiveren?"), { aantal: ids.length }),
        confirmText: gettext("Archiveren"),
        danger: true,
        onConfirm: function() {
          self._bulkAction(ids, function(id, token) {
            return fetch("/api/products/manage/" + id + "/archive/", {
              method: "POST",
              headers: { "X-CSRFToken": token },
              credentials: "same-origin"
            });
          }, gettext("Producten gearchiveerd"));
        }
      });
    },
    bulkWebshop: function(show) {
      var self = this;
      var token = this._csrfToken();
      Promise.all(this.selectedIds.map(function(id) {
        return fetch("/api/products/manage/" + id + "/webshop/", {
          method: "PATCH",
          headers: {
            "X-CSRFToken": token,
            "Content-Type": "application/json"
          },
          credentials: "same-origin",
          body: JSON.stringify({ show })
        });
      })).then(function() {
        showToast("success", show ? gettext("Producten zichtbaar in webshop") : gettext("Producten verborgen uit webshop"));
        self.selectedIds = [];
        self.fetchProducts();
      }).catch(function() {
        showToast("error", gettext("Webshop toggle mislukt"));
      });
    },
    bulkAddCategory: function(categoryId) {
      var self = this;
      var token = this._csrfToken();
      var updates = this.selectedIds.map(function(id) {
        var product = self.products.find(function(p) {
          return p.id === id;
        });
        var currentIds = product && product.category_ids ? product.category_ids.slice() : [];
        if (currentIds.indexOf(categoryId) === -1) {
          currentIds.push(categoryId);
        }
        return fetch("/api/products/manage/" + id + "/", {
          method: "PATCH",
          headers: {
            "X-CSRFToken": token,
            "Content-Type": "application/json"
          },
          credentials: "same-origin",
          body: JSON.stringify({ category_ids: currentIds })
        });
      });
      Promise.all(updates).then(function() {
        var cat = self.categories.find(function(c) {
          return c.id === categoryId;
        });
        showToast("success", zin(gettext("%(naam)s toegevoegd"), { naam: cat ? cat.name : gettext("Categorie") }));
        self.selectedIds = [];
        self.showBulkCategory = false;
        self.fetchProducts();
      }).catch(function() {
        showToast("error", gettext("Categorie toevoegen mislukt"));
      });
    },
    _bulkAction: function(ids, actionFn, successMsg) {
      var self = this;
      var token = this._csrfToken();
      Promise.all(ids.map(function(id) {
        return actionFn(id, token);
      })).then(function() {
        showToast("success", successMsg);
        self.selectedIds = [];
        self.fetchProducts();
      }).catch(function() {
        showToast("error", gettext("Bulk actie mislukt"));
      });
    }
  };

  // static/js/products-list/pointer-drag.js
  function createPointerDrag(options) {
    var list = options.list;
    var handleSelector = options.handleSelector;
    var rowSelector = options.rowSelector;
    var keyAttr = options.keyAttr || "data-sort-id";
    var onStart = options.onStart;
    var onMove = options.onMove;
    var onEnd = options.onEnd;
    var clone = null;
    var offsetY = 0;
    var dragKey = null;
    var latestY = 0;
    var rafId = null;
    function rows() {
      return Array.prototype.slice.call(list.querySelectorAll(rowSelector));
    }
    function indexOfKey(all, key) {
      for (var i = 0; i < all.length; i++) {
        if (all[i].getAttribute(keyAttr) === key) return i;
      }
      return -1;
    }
    function stripDirectives(root) {
      var nodes = [root].concat(Array.prototype.slice.call(root.querySelectorAll("*")));
      nodes.forEach(function(node) {
        Array.prototype.slice.call(node.attributes || []).forEach(function(attr) {
          var name = attr.name;
          if (name.charAt(0) === ":" || name.charAt(0) === "@" || name.indexOf("x-") === 0) {
            node.removeAttribute(name);
          }
        });
      });
    }
    function onPointerDown(event) {
      if (event.button != null && event.button !== 0) return;
      if (!event.target || !event.target.closest) return;
      var handle = event.target.closest(handleSelector);
      if (!handle || !list.contains(handle)) return;
      var row = handle.closest(rowSelector);
      if (!row) return;
      if (rows().length < 2) return;
      event.preventDefault();
      dragKey = row.getAttribute(keyAttr);
      var rect = row.getBoundingClientRect();
      offsetY = event.clientY - rect.top;
      clone = row.cloneNode(true);
      stripDirectives(clone);
      clone.classList.add("sort-clone");
      clone.style.width = rect.width + "px";
      clone.style.left = rect.left + "px";
      clone.style.top = rect.top + "px";
      document.body.appendChild(clone);
      latestY = event.clientY;
      if (onStart) onStart(dragKey);
      document.addEventListener("pointermove", onPointerMove);
      document.addEventListener("pointerup", onPointerUp, { once: true });
    }
    function onPointerMove(event) {
      latestY = event.clientY;
      if (clone) clone.style.top = event.clientY - offsetY + "px";
      if (rafId == null) rafId = requestAnimationFrame(processMove);
    }
    function processMove() {
      rafId = null;
      if (!clone) return;
      var all = rows();
      var cur = indexOfKey(all, dragKey);
      if (cur === -1) return;
      var desired = 0;
      for (var i = 0; i < all.length; i++) {
        if (i === cur) continue;
        var box = all[i].getBoundingClientRect();
        if (box.top + box.height / 2 < latestY) desired++;
      }
      if (desired !== cur && onMove) onMove(cur, desired);
    }
    function onPointerUp() {
      document.removeEventListener("pointermove", onPointerMove);
      if (rafId != null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      if (clone) {
        clone.remove();
        clone = null;
      }
      var key = dragKey;
      dragKey = null;
      if (onEnd) onEnd(key);
    }
    list.addEventListener("pointerdown", onPointerDown);
    return {
      destroy: function() {
        list.removeEventListener("pointerdown", onPointerDown);
        document.removeEventListener("pointermove", onPointerMove);
        if (rafId != null) {
          cancelAnimationFrame(rafId);
          rafId = null;
        }
        if (clone) {
          clone.remove();
          clone = null;
        }
        dragKey = null;
      }
    };
  }

  // static/js/products-list/categories.js
  var CategoriesMixin = {
    fetchCategories: function() {
      var self = this;
      this.catLoading = true;
      fetch("/products/api/categories/", { credentials: "same-origin" }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        var cats = data.categories || data;
        var allesOrder = data && data.alles_order != null ? data.alles_order : 0;
        self.catItems = self._withAllesRow(cats, allesOrder);
        self.catLoaded = true;
        self.$nextTick(function() {
          self._initCatDrag();
        });
      }).catch(function() {
        showToast("error", gettext("Categorie\xEBn laden mislukt"));
      }).finally(function() {
        self.catLoading = false;
      });
    },
    // Voeg de "Alle producten"-pseudo-rij op zijn opgeslagen positie in de
    // sleeplijst in. Pseudo-id 'all' = het token dat catSaveOrder terugstuurt.
    _withAllesRow: function(cats, allesOrder) {
      var list = cats.slice();
      var pos = Math.max(0, Math.min(allesOrder, list.length));
      list.splice(pos, 0, { id: "all", is_alles: true, name: gettext("Alle producten") });
      return list;
    },
    // Aantal echte categorie\u00ebn (de Alles-pseudo-rij telt niet mee).
    catRealCount: function() {
      return this.catItems.filter(function(c) {
        return !c.is_alles;
      }).length;
    },
    _catVeldWaarde: function(cat, field) {
      if (field === "name") return cat.name;
      if (field === "zoektekst") return cat.zoektekst || "";
      return cat.ledger_category || "";
    },
    catStartEdit: function(cat, field) {
      this.catEditId = cat.id;
      this.catEditField = field;
      this.catEditValue = this._catVeldWaarde(cat, field);
      this.$nextTick(function() {
        var el = document.getElementById("cat-input-" + cat.id + "-" + field);
        if (el) {
          el.focus();
          el.select();
        }
      });
    },
    catSaveEdit: function(cat) {
      if (this.catEditId !== cat.id) return;
      var field = this.catEditField;
      var value = this.catEditValue.trim();
      if (field === "name" && !value) {
        this.catEditId = null;
        this.catEditField = null;
        return;
      }
      var oldValue = this._catVeldWaarde(cat, field);
      if (value === oldValue) {
        this.catEditId = null;
        this.catEditField = null;
        return;
      }
      var body = {};
      if (field === "name") body.name = value;
      else if (field === "zoektekst") body.zoektekst = value;
      else body.ledger_category = value;
      var self = this;
      fetch("/products/api/categories/" + cat.id + "/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify(body)
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Save failed");
        return resp.json();
      }).then(function(data) {
        var idx = self.catItems.findIndex(function(c) {
          return c.id === cat.id;
        });
        if (idx !== -1) self.catItems[idx] = data;
        showToast("success", gettext("Categorie opgeslagen"));
      }).catch(function() {
        showToast("error", gettext("Opslaan mislukt"));
      }).finally(function() {
        self.catEditId = null;
        self.catEditField = null;
      });
    },
    catCancelEdit: function() {
      this.catEditId = null;
      this.catEditField = null;
    },
    catToggle: function(cat, field) {
      var body = {};
      body[field] = !cat[field];
      cat[field] = !cat[field];
      var self = this;
      fetch("/products/api/categories/" + cat.id + "/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify(body)
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Toggle failed");
        return resp.json();
      }).then(function(data) {
        var idx = self.catItems.findIndex(function(c) {
          return c.id === cat.id;
        });
        if (idx !== -1) self.catItems[idx] = data;
      }).catch(function() {
        cat[field] = !cat[field];
        showToast("error", gettext("Actie mislukt"));
      });
    },
    // Eén "Webshop"-toggle stuurt twee velden: het tabblad (show_in_webshop) en
    // het verbergen van de producten (hide_products_from_webshop, de geteste
    // alleen-kassa-machine). "Webshop uit" = categorie + producten weg uit de webshop.
    catToggleWebshop: function(cat) {
      var newVal = !cat.show_in_webshop;
      cat.show_in_webshop = newVal;
      cat.hide_products_from_webshop = !newVal;
      var self = this;
      fetch("/products/api/categories/" + cat.id + "/", {
        method: "PATCH",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ show_in_webshop: newVal, hide_products_from_webshop: !newVal })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Toggle failed");
        return resp.json();
      }).then(function(data) {
        var idx = self.catItems.findIndex(function(c) {
          return c.id === cat.id;
        });
        if (idx !== -1) self.catItems[idx] = data;
      }).catch(function() {
        cat.show_in_webshop = !newVal;
        cat.hide_products_from_webshop = newVal;
        showToast("error", gettext("Actie mislukt"));
      });
    },
    catDelete: function(cat) {
      if (cat.product_count > 0) return;
      var self = this;
      showConfirm({
        title: gettext("Categorie verwijderen"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt verwijderen?"), { naam: cat.name }),
        confirmText: pgettext("definitief verwijderen", "Verwijderen"),
        danger: true,
        onConfirm: function() {
          fetch("/products/api/categories/" + cat.id + "/delete/", {
            method: "DELETE",
            headers: { "X-CSRFToken": self._csrfToken() },
            credentials: "same-origin"
          }).then(function(resp) {
            if (resp.status === 409) {
              showToast("error", gettext("Categorie heeft producten en kan niet verwijderd worden"));
              return;
            }
            if (resp.status === 204) {
              self.catItems = self.catItems.filter(function(c) {
                return c.id !== cat.id;
              });
              showToast("success", gettext("Categorie verwijderd"));
            }
          }).catch(function() {
            showToast("error", gettext("Verwijderen mislukt"));
          });
        }
      });
    },
    catStartAdd: function() {
      this.catAdding = true;
      this.catNewName = "";
      var self = this;
      this.$nextTick(function() {
        if (self.$refs.catNewInput) self.$refs.catNewInput.focus();
      });
    },
    catSaveNew: function() {
      var name = this.catNewName.trim();
      if (!name) return;
      var self = this;
      fetch("/products/api/categories/create/", {
        method: "POST",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ name })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Create failed");
        return resp.json();
      }).then(function(data) {
        self.catItems.push(data);
        self.catNewName = "";
        self.catAdding = false;
        showToast("success", zin(gettext("\u201C%(naam)s\u201D aangemaakt"), { naam: data.name }));
      }).catch(function() {
        showToast("error", gettext("Aanmaken mislukt"));
      });
    },
    catCancelNew: function() {
      this.catAdding = false;
      this.catNewName = "";
    },
    // ── Category Drag & Drop (gedeelde pointer-events helper) ──
    // Werkt op touch + muis. Save-flow (catSaveOrder) ongewijzigd.
    _initCatDrag: function() {
      if (this._catDrag) return;
      var listEl = this.$refs.catList;
      if (!listEl) return;
      var self = this;
      this._catDrag = createPointerDrag({
        list: listEl,
        handleSelector: ".cat-drag-handle",
        rowSelector: ".cat-row[data-cat-id]",
        keyAttr: "data-cat-id",
        onStart: function(key) {
          self._onCatDragStart(key);
        },
        onMove: function(from, to) {
          self._onCatDragMove(from, to);
        },
        onEnd: function() {
          self._onCatDragEnd();
        }
      });
    },
    _onCatDragStart: function(key) {
      this.catDragId = key === "all" ? "all" : parseInt(key, 10);
      this._catBeforeDrag = this.catItems.slice();
    },
    _onCatDragMove: function(from, to) {
      if (from === to || from < 0 || to < 0) return;
      var moved = this.catItems.splice(from, 1)[0];
      this.catItems.splice(to, 0, moved);
    },
    _onCatDragEnd: function() {
      this.catDragId = null;
      var before = this._catBeforeDrag || [];
      this._catBeforeDrag = null;
      var changed = this.catItems.some(function(c, i2) {
        return !before[i2] || before[i2].id !== c.id;
      });
      if (!changed) return;
      for (var i = 0; i < this.catItems.length; i++) {
        this.catItems[i].display_order = i;
      }
      this.catSaveOrder(before);
    },
    catSaveOrder: function(oldOrder) {
      var ids = this.catItems.map(function(c) {
        return c.is_alles ? "all" : c.id;
      });
      var self = this;
      fetch("/products/api/categories/reorder/", {
        method: "POST",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ order: ids })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Reorder failed");
      }).catch(function() {
        if (oldOrder) self.catItems = oldOrder;
        showToast("error", gettext("Volgorde opslaan mislukt"));
      });
    }
  };

  // static/js/products-list/product-sort.js
  var ProductSortMixin = {
    openSortPanel: function(cat) {
      this.sortCatId = cat.id;
      this.sortCatName = cat.name;
      this.sortProducts = [];
      this.sortDragId = null;
      this.sortPanelOpen = true;
      this.fetchSortProducts();
    },
    // Alles-modus: sortCatId === null is de mode-flag (geen apart state-veld).
    openSortPanelAll: function() {
      this.sortCatId = null;
      this.sortCatName = "";
      this.sortProducts = [];
      this.sortDragId = null;
      this.sortPanelOpen = true;
      this.fetchSortProducts();
    },
    closeSortPanel: function() {
      this.sortPanelOpen = false;
    },
    // URL kiest op mode: globaal (Alles) bij sortCatId === null, anders per-categorie.
    _sortListUrl: function() {
      return this.sortCatId === null ? "/products/api/products/webshop-order/" : "/products/api/categories/" + this.sortCatId + "/products/";
    },
    _sortReorderUrl: function() {
      return this.sortCatId === null ? "/products/api/products/webshop-order/reorder/" : "/products/api/categories/" + this.sortCatId + "/products/reorder/";
    },
    fetchSortProducts: function() {
      var self = this;
      this.sortLoading = true;
      fetch(this._sortListUrl(), {
        credentials: "same-origin"
      }).then(function(resp) {
        if (!resp.ok) throw new Error("load failed");
        return resp.json();
      }).then(function(data) {
        self.sortProducts = data;
        self.$nextTick(function() {
          self._initSortDrag();
        });
      }).catch(function() {
        showToast("error", gettext("Producten laden mislukt"));
      }).finally(function() {
        self.sortLoading = false;
      });
    },
    _initSortDrag: function() {
      if (this._sortDrag) return;
      var listEl = this.$refs.sortList;
      if (!listEl) return;
      var self = this;
      this._sortDrag = createPointerDrag({
        list: listEl,
        handleSelector: ".sort-grip",
        rowSelector: ".sort-row",
        keyAttr: "data-sort-id",
        onStart: function(key) {
          self._onSortDragStart(key);
        },
        onMove: function(from, to) {
          self._onSortDragMove(from, to);
        },
        onEnd: function() {
          self._onSortDragEnd();
        }
      });
    },
    _onSortDragStart: function(key) {
      this.sortDragId = parseInt(key, 10);
      this._sortBeforeDrag = this.sortProducts.slice();
    },
    _onSortDragMove: function(from, to) {
      if (from === to || from < 0 || to < 0) return;
      var moved = this.sortProducts.splice(from, 1)[0];
      this.sortProducts.splice(to, 0, moved);
    },
    _onSortDragEnd: function() {
      this.sortDragId = null;
      var before = this._sortBeforeDrag || [];
      this._sortBeforeDrag = null;
      var changed = this.sortProducts.some(function(p, i) {
        return !before[i] || before[i].id !== p.id;
      });
      if (changed) this._saveSortOrder(before);
    },
    _saveSortOrder: function(before) {
      var ids = this.sortProducts.map(function(p) {
        return p.id;
      });
      var self = this;
      var seq = ++this._sortSeq;
      this.sortSaving = true;
      fetch(this._sortReorderUrl(), {
        method: "POST",
        headers: {
          "X-CSRFToken": this._csrfToken(),
          "Content-Type": "application/json"
        },
        credentials: "same-origin",
        body: JSON.stringify({ ids })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("reorder failed");
        if (self._sortSeq === seq) self._flashSortSaved();
      }).catch(function() {
        if (self._sortSeq === seq) {
          self.sortProducts = before;
          showToast("error", gettext("Opslaan mislukt, probeer opnieuw"));
        }
      }).finally(function() {
        if (self._sortSeq === seq) self.sortSaving = false;
      });
    },
    _flashSortSaved: function() {
      var self = this;
      this.sortSavedFlash = true;
      clearTimeout(this._sortSavedTimer);
      this._sortSavedTimer = setTimeout(function() {
        self.sortSavedFlash = false;
      }, 1400);
    }
  };

  // static/js/products-list/helpers.js
  var HelpersMixin = {
    _categoryName: function(product) {
      if (!product.category_ids || product.category_ids.length === 0) return "";
      var catId = product.category_ids[0];
      var cat = this.categories.find(function(c) {
        return c.id === catId;
      });
      return cat ? cat.name : "";
    },
    _defaultPrice: function(product) {
      return (product.prices || []).find(function(p) {
        return p.is_default === true;
      }) || null;
    },
    _defaultPriceNum: function(product) {
      var dp = this._defaultPrice(product);
      if (!dp) return null;
      var val = dp.display_incl_vat ? dp.price_incl : dp.price_excl;
      return parseFloat(val);
    },
    _formatPrice: function(product) {
      var price = this._defaultPriceNum(product);
      if (price == null) return "\u2014";
      return window.BoBedrag.bedrag(price);
    },
    _formatVariantPrice: function(variant) {
      var val = variant.display_incl_vat ? variant.default_price_incl : variant.default_price;
      if (!val) return "\u2014";
      return window.BoBedrag.bedrag(parseFloat(val));
    },
    _formatPriceValue: function(value) {
      if (!value) return "\u2014";
      return window.BoBedrag.bedrag(parseFloat(value));
    },
    _vatPercent: function(price) {
      var incl = parseFloat(price.price_incl);
      var excl = parseFloat(price.price_excl);
      if (!excl || excl === 0) return 0;
      return Math.round((incl / excl - 1) * 100);
    },
    _categoryNames: function(product) {
      if (!product.category_ids || product.category_ids.length === 0) return [];
      var cats = this.categories;
      return product.category_ids.map(function(catId) {
        var cat = cats.find(function(c) {
          return c.id === catId;
        });
        return cat ? cat.name : "";
      }).filter(function(n) {
        return n;
      });
    },
    _availabilityText: function(product) {
      var parts = [];
      if (product.available_days && product.available_days.length > 0 && product.available_days.length < 7) {
        var days = product.available_days.map(function(d) {
          return d >= 1 && d <= 7 ? weekdagKort(d % 7) : "";
        });
        parts.push(days.join(" "));
      }
      if (product.available_from || product.available_until) {
        var from = product.available_from ? this._formatDate(product.available_from) : "";
        var until = product.available_until ? this._formatDate(product.available_until) : "";
        if (from && until) {
          parts.push(from + " \u2013 " + until);
        } else if (from) {
          parts.push(zin(gettext("vanaf %(datum)s"), { datum: from }));
        } else if (until) {
          parts.push(zin(gettext("t/m %(datum)s"), { datum: until }));
        }
      }
      return parts.join(" \xB7 ");
    },
    // Verkooplimieten (cap-icoontje in de lijst). Nul is een aantal
    // (0 = uitverkocht), dus op null checken, nooit op falsy.
    _hasCapacityLimit: function(product) {
      if (product.daily_capacity != null || product.weekly_capacity != null) return true;
      if (product.period_limits && product.period_limits.length > 0) return true;
      return !!(product.capacity_overrides && product.capacity_overrides.length > 0);
    },
    _capacityTip: function(product) {
      var self = this;
      var parts = [];
      if (product.daily_capacity != null) parts.push(zin(gettext("Daglimiet %(aantal)s"), { aantal: product.daily_capacity }));
      if (product.weekly_capacity != null) parts.push(zin(gettext("Weeklimiet %(aantal)s"), { aantal: product.weekly_capacity }));
      (product.period_limits || []).forEach(function(pl) {
        parts.push(zin(gettext("Periode %(van)s t/m %(tot)s: %(aantal)s"), {
          van: self._formatDate(pl.start_date),
          tot: self._formatDate(pl.end_date),
          aantal: pl.capacity
        }));
      });
      (product.capacity_overrides || []).forEach(function(co) {
        parts.push(zin(gettext("%(dag)s %(datum)s: %(aantal)s"), {
          dag: self._weekdayShort(co.date),
          datum: self._formatDate(co.date),
          aantal: co.capacity
        }));
      });
      return parts.join(" - ");
    },
    _weekdayShort: function(dateStr) {
      return weekdagKort(new Date(dateStr).getDay());
    },
    // Eén status per product (de stip in de Status-kolom):
    // 'active' = te koop, online + balie | 'kassa' = alleen aan de balie |
    // 'unavailable' = actief maar geen enkele prijs te koop | 'inactive' = uit.
    _productStatus: function(product) {
      if (!product.is_active) return "inactive";
      var prices = product.prices || [];
      if (!prices.some(function(p) {
        return p.is_available;
      })) return "unavailable";
      if (product.kassa_only) return "kassa";
      return "active";
    },
    _statusClass: function(product) {
      var s = this._productStatus(product);
      return { "is-live": s === "active", "is-kassa": s === "kassa" };
    },
    _statusTip: function(product) {
      var s = this._productStatus(product);
      if (s === "active") return gettext("Actief - online en aan de balie");
      if (s === "kassa") return gettext("Alleen kassa - niet in de webshop");
      if (s === "unavailable") return gettext("Niet te koop - geen enkele prijs te koop");
      return gettext("Inactief");
    },
    _statusRank: function(product) {
      var s = this._productStatus(product);
      if (s === "active") return 0;
      if (s === "kassa") return 1;
      if (s === "unavailable") return 2;
      return 3;
    },
    _formatDate: function(dateStr) {
      if (!dateStr) return "";
      var d = new Date(dateStr);
      return datumKort(d);
    },
    _timeAgo: function(dateStr) {
      if (!dateStr) return "";
      var now = /* @__PURE__ */ new Date();
      var date = new Date(dateStr);
      var diff = Math.floor((now - date) / 1e3);
      if (diff < 60) return gettext("zojuist");
      if (diff < 3600) {
        var minuten = Math.floor(diff / 60);
        return zin(ngettext("%(aantal)s min geleden", "%(aantal)s min geleden", minuten), { aantal: minuten });
      }
      if (diff < 86400) {
        var uren = Math.floor(diff / 3600);
        return zin(ngettext("%(aantal)s uur geleden", "%(aantal)s uur geleden", uren), { aantal: uren });
      }
      var days = Math.floor(diff / 86400);
      if (days === 1) return gettext("gisteren");
      if (days < 30) return zin(ngettext("%(aantal)s dagen geleden", "%(aantal)s dagen geleden", days), { aantal: days });
      return date.toLocaleDateString(locale, { day: "numeric", month: "short" });
    },
    _changelogText: function(entry) {
      if (entry.action === "created") return gettext("Aangemaakt");
      if (entry.action === "archived") return gettext("Gearchiveerd");
      if (entry.action === "restored") return gettext("Hersteld");
      if (entry.action === "duplicated") return gettext("Gedupliceerd");
      if (entry.action === "updated" && entry.changes) {
        var keys = Object.keys(entry.changes);
        if (keys.length === 0) return gettext("Bijgewerkt");
        var parts = [];
        for (var i = 0; i < keys.length && i < 2; i++) {
          var change = entry.changes[keys[i]];
          if (change && change.old !== void 0 && change.new !== void 0) {
            parts.push(zin(gettext("%(sleutel)s: %(oud)s \u2192 %(nieuw)s"), { sleutel: keys[i], oud: change.old, nieuw: change.new }));
          } else {
            parts.push(zin(gettext("%(sleutel)s gewijzigd"), { sleutel: keys[i] }));
          }
        }
        if (keys.length > 2) parts.push(zin(gettext("+%(aantal)s meer"), { aantal: keys.length - 2 }));
        return parts.join(", ");
      }
      return gettext("Bijgewerkt");
    },
    _csrfToken: function() {
      var el = document.querySelector("[name=csrfmiddlewaretoken]");
      if (el) return el.value;
      var match = document.cookie.match(/csrftoken=([^;]+)/);
      return match ? match[1] : "";
    }
  };

  // static/js/products-list/index.js
  document.addEventListener("alpine:init", function() {
    Alpine.data("productList", function() {
      var state = initialProductsListState();
      return Object.assign(
        state,
        InitMixin,
        UiMixin,
        SelectionMixin,
        MenuMixin,
        QuickviewMixin,
        KebabMixin,
        BulkMixin,
        CategoriesMixin,
        ProductSortMixin,
        HelpersMixin
      );
    });
  });
})();
