/* ───────────────────────────────────────────
   Category Manager – Alpine.js component
   /recipes/categorieen/
   QuickView pattern with create/edit/delete
   ─────────────────────────────────────────── */

function categoryManager() {
    /* Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands. */
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

    return {
        /* ── State ── */
        categories: [],
        searchQuery: '',
        weetje: null,

        /* QV state */
        qvOpen: false,
        qvData: null,
        qvIndex: -1,
        qvMode: 'detail',
        qvLoading: false,

        /* Create form */
        createForm: { name: '', color: '#9a8d7e', display_order: 0 },

        /* ── Init ── */
        init: function () {
            this.loadCategories();

            // Weetje rotation
            var self = this;
            loadWeetje().then(function (w) { self.weetje = w; });

            // Keyboard shortcuts
            this._keyHandler = function (e) {
                if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'SELECT') return;
                if (self.qvOpen) {
                    if (e.key === 'Escape') { self.closeQuickView(); e.preventDefault(); }
                    if (e.key === 'j' || e.key === 'ArrowDown') { self.qvNav(1); e.preventDefault(); }
                    if (e.key === 'k' || e.key === 'ArrowUp') { self.qvNav(-1); e.preventDefault(); }
                }
            };
            document.addEventListener('keydown', this._keyHandler);
        },

        destroy: function () {
            if (this._keyHandler) {
                document.removeEventListener('keydown', this._keyHandler);
            }
        },

        /* ── CSRF ── */
        _csrf: function () {
            var el = document.querySelector('[name=csrfmiddlewaretoken]');
            if (el) return el.value;
            var m = document.cookie.match(/csrftoken=([^;]+)/);
            return m ? m[1] : '';
        },

        /* ── Data loading ── */
        loadCategories: function () {
            var self = this;
            fetch('/recipes/api/categories/', { credentials: 'same-origin' })
                .then(function (resp) { return resp.json(); })
                .then(function (data) { self.categories = data; })
                .catch(function () {
                    showToast('error', gettext('Categorieën laden mislukt'));
                });
        },

        /* ── Computed: filtered list ── */
        get filteredCategories() {
            var self = this;
            var result = this.categories.slice();
            if (this.searchQuery.trim()) {
                var q = this.searchQuery.toLowerCase();
                result = result.filter(function (c) { return c.name.toLowerCase().includes(q); });
            }
            return result;
        },

        /* ── Computed: QV nav ── */
        get qvHasPrev() { return this.qvIndex > 0; },
        get qvHasNext() { return this.qvIndex < this.filteredCategories.length - 1; },
        get qvCounter() { return zin(gettext('%(nummer)s van %(totaal)s'), { nummer: this.qvIndex + 1, totaal: this.filteredCategories.length }); },

        /* ── Methods: QV open/close/nav ── */
        openQuickView: function (id) {
            var self = this;
            var idx = this.filteredCategories.findIndex(function (c) { return c.id === id; });
            if (idx === -1) return;

            this.qvIndex = idx;
            this.qvMode = 'detail';
            this.qvLoading = true;
            this.qvOpen = true;

            fetch('/recipes/api/categories/' + id + '/detail/', { credentials: 'same-origin' })
                .then(function (resp) { return resp.json(); })
                .then(function (data) {
                    self.qvData = data;
                    self.qvLoading = false;
                })
                .catch(function () {
                    self.qvLoading = false;
                    showToast('error', gettext('Categorie laden mislukt'));
                });
        },

        closeQuickView: function () {
            this.qvOpen = false;
            this.qvData = null;
            this.qvIndex = -1;
            this.qvMode = 'detail';
        },

        qvNav: function (dir) {
            var newIdx = this.qvIndex + dir;
            if (newIdx < 0 || newIdx >= this.filteredCategories.length) return;
            var cat = this.filteredCategories[newIdx];
            this.openQuickView(cat.id);
        },

        /* ── Methods: edit mode ── */
        startEditing: function () {
            this._editBackup = JSON.parse(JSON.stringify(this.qvData));
            this.qvMode = 'edit';
        },

        cancelEditing: function () {
            if (this._editBackup) {
                this.qvData = this._editBackup;
                this._editBackup = null;
            }
            this.qvMode = 'detail';
        },

        /* ── Methods: create mode ── */
        openCreateMode: function () {
            this.createForm = { name: '', color: '#9a8d7e', display_order: 0 };
            this.qvMode = 'create';
            this.qvData = null;
            this.qvIndex = -1;
            this.qvOpen = true;
        },

        /* ── Methods: save (create + update) ── */
        saveCategory: function () {
            if (this.qvMode === 'create') {
                this._saveNew();
            } else {
                this._saveExisting();
            }
        },

        _saveNew: function () {
            var self = this;
            var payload = {
                name: this.createForm.name.trim(),
                color: this.createForm.color,
                display_order: this.createForm.display_order,
            };
            if (!payload.name) {
                showToast('error', gettext('Categorienaam is verplicht'));
                return;
            }

            fetch('/recipes/api/categories/create/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                },
                body: JSON.stringify(payload),
            })
                .then(function (resp) {
                    if (!resp.ok) return resp.json().then(function (d) { throw new Error(d.error || gettext('Fout')); });
                    return resp.json();
                })
                .then(function (data) {
                    data.recipe_count = 0;
                    self.categories.push(data);
                    self._sortCategories();
                    showToast('success', gettext('Categorie aangemaakt'));
                    self.openQuickView(data.id);
                })
                .catch(function (err) {
                    showToast('error', err.message || gettext('Aanmaken mislukt'));
                });
        },

        _saveExisting: function () {
            if (!this.qvData) return;
            var self = this;
            var id = this.qvData.id;

            fetch('/recipes/api/categories/' + id + '/update/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                },
                body: JSON.stringify({
                    name: this.qvData.name,
                    color: this.qvData.color,
                    display_order: this.qvData.display_order,
                }),
            })
                .then(function (resp) {
                    if (!resp.ok) return resp.json().then(function (d) { throw new Error(d.error || gettext('Fout')); });
                    return resp.json();
                })
                .then(function (data) {
                    // Sync table data
                    var idx = self.categories.findIndex(function (c) { return c.id === id; });
                    if (idx !== -1) {
                        var updated = Object.assign({}, self.categories[idx], {
                            name: data.name,
                            color: data.color,
                            display_order: data.display_order,
                        });
                        self.categories.splice(idx, 1, updated);
                    }
                    self._sortCategories();
                    self._editBackup = null;
                    self.qvMode = 'detail';
                    showToast('success', gettext('Categorie opgeslagen'));
                })
                .catch(function (err) {
                    showToast('error', err.message || gettext('Opslaan mislukt'));
                });
        },

        /* ── Methods: delete ── */
        deleteCategory: function () {
            if (!this.qvData) return;
            var self = this;
            var id = this.qvData.id;
            var recipeCount = this.qvData.recipes ? this.qvData.recipes.length : 0;

            if (recipeCount > 0) {
                showConfirm({
                    title: gettext('Kan niet verwijderen'),
                    desc: zin(gettext('Deze categorie is gekoppeld aan %(aantal)s actief(ve) recept(en). Ontkoppel eerst de recepten.'), { aantal: recipeCount }),
                    confirmText: gettext('Begrepen'),
                    onConfirm: function () { /* noop, just dismiss */ },
                });
                return;
            }

            showConfirm({
                title: gettext('Categorie verwijderen'),
                desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt verwijderen?'), { naam: this.qvData.name }),
                confirmText: gettext('Verwijderen'),
                danger: true,
                onConfirm: function () {
                    fetch('/recipes/api/categories/' + id + '/delete/', {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: { 'X-CSRFToken': self._csrf() },
                    })
                        .then(function (resp) {
                            if (resp.status === 409) {
                                return resp.json().then(function (d) { throw new Error(d.error); });
                            }
                            if (!resp.ok) throw new Error(gettext('Verwijderen mislukt'));
                            return resp.json();
                        })
                        .then(function () {
                            var idx = self.categories.findIndex(function (c) { return c.id === id; });
                            if (idx !== -1) self.categories.splice(idx, 1);
                            self.closeQuickView();
                            showToast('success', gettext('Categorie verwijderd'));
                        })
                        .catch(function (err) {
                            showToast('error', err.message || gettext('Verwijderen mislukt'));
                        });
                },
            });
        },

        /* ── Helpers ── */
        _sortCategories: function () {
            this.categories.sort(function (a, b) {
                if (a.display_order !== b.display_order) return a.display_order - b.display_order;
                return a.name.localeCompare(b.name);
            });
        },
    };
}
