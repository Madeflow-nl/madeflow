/**
 * FAQ Settings — Alpine.js component + TipTap editor integration.
 *
 * Loaded only on the FAQ settings tab.
 */

/* global Alpine */

// ---------------------------------------------------------------------------
// CSRF helper (same pattern as rest of codebase)
// ---------------------------------------------------------------------------
function _csrfToken() {
    return (
        document.querySelector('[name=csrfmiddlewaretoken]')?.value ||
        document.cookie.match(/csrftoken=([^;]+)/)?.[1] ||
        ''
    );
}

function _apiFetch(url, opts) {
    var defaults = {
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': _csrfToken(),
        },
    };
    return fetch(url, Object.assign(defaults, opts));
}

// ---------------------------------------------------------------------------
// TipTap loader (ESM from CDN)
// ---------------------------------------------------------------------------
var _tiptapPromise = null;

function _loadTiptap() {
    if (_tiptapPromise) return _tiptapPromise;

    var loadPromise = Promise.all([
        import('https://esm.sh/@tiptap/core@2'),
        import('https://esm.sh/@tiptap/starter-kit@2'),
        import('https://esm.sh/@tiptap/extension-link@2'),
    ]).then(function (modules) {
        return {
            Editor: modules[0].Editor,
            StarterKit: modules[1].default || modules[1].StarterKit,
            Link: modules[2].default || modules[2].Link,
        };
    });

    var timeoutPromise = new Promise(function (_, reject) {
        setTimeout(function () {
            reject(new Error('tiptap CDN load timeout (5s)'));
        }, 5000);
    });

    _tiptapPromise = Promise.race([loadPromise, timeoutPromise]);
    return _tiptapPromise;
}

// ---------------------------------------------------------------------------
// Alpine component
// ---------------------------------------------------------------------------
document.addEventListener('alpine:init', function () {
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_m, k) { return waarden[k]; }); };
    Alpine.data('faqManager', function () {
        return {
            // State
            items: [],
            loading: true,
            editing: false,
            editingId: null,
            saving: false,
            errorMsg: '',
            form: { question: '', answer: '', is_active: true, show_on_order_page: false },
            showFaq: false,

            // TipTap
            _editor: null,
            editorReady: false,
            editorFallback: false,
            editorActive: { bold: false, italic: false, bulletList: false, orderedList: false, link: false },

            // ----- Toggle -----
            async loadToggle() {
                try {
                    var res = await _apiFetch('/settings/api/faq/toggle/');
                    var data = await res.json();
                    this.showFaq = data.show_faq;
                } catch (_e) {
                    /* silent */
                }
            },

            async toggleShowFaq() {
                var newValue = !this.showFaq;
                this.showFaq = newValue;
                try {
                    await _apiFetch('/settings/api/faq/toggle/', {
                        method: 'POST',
                        body: JSON.stringify({ show_faq: newValue }),
                    });
                } catch (_e) {
                    this.showFaq = !newValue;
                }
            },

            // ----- Data loading -----
            async loadItems() {
                this.loading = true;
                try {
                    var res = await _apiFetch('/settings/api/faq/');
                    var data = await res.json();
                    this.items = data.items || [];
                } catch (_e) {
                    this.errorMsg = gettext('Kon FAQ items niet laden.');
                } finally {
                    this.loading = false;
                }
            },

            // ----- Editor -----
            async _initEditor(content) {
                var self = this;
                // Destroy previous instance
                if (this._editor) {
                    this._editor.destroy();
                    this._editor = null;
                }
                this.editorReady = false;
                this.editorFallback = false;

                try {
                    var tiptap = await _loadTiptap();
                    // Wait a tick for the DOM element to appear
                    await new Promise(function (r) { return requestAnimationFrame(r); });

                    var el = document.getElementById('faq-tiptap-editor');
                    if (!el) return;

                    self._editor = new tiptap.Editor({
                        element: el,
                        extensions: [
                            tiptap.StarterKit.configure({ heading: { levels: [3] } }),
                            tiptap.Link.configure({ openOnClick: false }),
                        ],
                        content: content || '',
                        onTransaction: function () {
                            self._syncActive();
                        },
                    });
                    self.editorReady = true;
                } catch (e) {
                    // TipTap load failed of timeout — fall back to plain textarea.
                    // Toolbar blijft verstopt, maar fallback-textarea is volledig
                    // bruikbaar voor invoer en wordt door _getEditorContent() gelezen.
                    console.warn('FAQ tiptap-editor unavailable, fallback to textarea:', e && e.message);
                    self._fallbackTextarea(content);
                }
            },

            _fallbackTextarea(content) {
                var el = document.getElementById('faq-tiptap-editor');
                if (!el) return;
                el.innerHTML = '';
                var ta = document.createElement('textarea');
                ta.className = 'form-textarea';
                ta.rows = 6;
                ta.value = content || '';
                ta.id = 'faq-fallback-textarea';
                el.appendChild(ta);
                this.editorFallback = true;
            },

            _syncActive() {
                if (!this._editor) return;
                this.editorActive = {
                    bold: this._editor.isActive('bold'),
                    italic: this._editor.isActive('italic'),
                    bulletList: this._editor.isActive('bulletList'),
                    orderedList: this._editor.isActive('orderedList'),
                    link: this._editor.isActive('link'),
                };
            },

            _getEditorContent() {
                if (this._editor) return this._editor.getHTML();
                var ta = document.getElementById('faq-fallback-textarea');
                return ta ? ta.value : '';
            },

            editorCmd(command) {
                if (!this._editor) return;
                this._editor.chain().focus()[command]().run();
            },

            editorToggleLink() {
                if (!this._editor) return;
                if (this._editor.isActive('link')) {
                    this._editor.chain().focus().unsetLink().run();
                    return;
                }
                var url = prompt(gettext('URL invoeren:'), 'https://');
                if (url) {
                    this._editor.chain().focus().setLink({ href: url }).run();
                }
            },

            // ----- CRUD -----
            startCreate() {
                this.editingId = null;
                this.form = { question: '', answer: '', is_active: true, show_on_order_page: false };
                this.editing = true;
                this.errorMsg = '';
                this._initEditor('');
            },

            startEdit(item) {
                this.editingId = item.id;
                this.form = {
                    question: item.question,
                    answer: item.answer,
                    is_active: item.is_active,
                    show_on_order_page: item.show_on_order_page || false,
                };
                this.editing = true;
                this.errorMsg = '';
                this._initEditor(item.answer);
            },

            cancelEdit() {
                this.editing = false;
                this.editingId = null;
                this.errorMsg = '';
                if (this._editor) {
                    this._editor.destroy();
                    this._editor = null;
                    this.editorReady = false;
                }
            },

            async saveItem() {
                this.errorMsg = '';
                var question = (this.form.question || '').trim();
                if (!question) {
                    this.errorMsg = gettext('Vraag is verplicht.');
                    return;
                }

                var answer = this._getEditorContent();
                this.saving = true;

                try {
                    var url, method;
                    if (this.editingId) {
                        url = '/settings/api/faq/' + this.editingId + '/';
                        method = 'PUT';
                    } else {
                        url = '/settings/api/faq/create/';
                        method = 'POST';
                    }

                    var res = await _apiFetch(url, {
                        method: method,
                        body: JSON.stringify({
                            question: question,
                            answer: answer,
                            is_active: this.form.is_active,
                            show_on_order_page: this.form.show_on_order_page,
                        }),
                    });

                    if (!res.ok) {
                        var err = await res.json();
                        this.errorMsg = err.error || gettext('Opslaan mislukt.');
                        return;
                    }

                    this.cancelEdit();
                    await this.loadItems();
                } catch (_e) {
                    this.errorMsg = gettext('Netwerkfout bij opslaan.');
                } finally {
                    this.saving = false;
                }
            },

            confirmDelete(item) {
                var self = this;
                if (typeof showConfirm === 'function') {
                    showConfirm({
                        title: gettext('Vraag verwijderen'),
                        desc: zin(gettext('Weet je zeker dat je "%(vraag)s" wilt verwijderen?'), { vraag: item.question }),
                        confirmText: gettext('Verwijderen'),
                        danger: true,
                        onConfirm: function () {
                            self._doDelete(item.id);
                        },
                    });
                } else if (confirm(zin(gettext('Weet je zeker dat je "%(vraag)s" wilt verwijderen?'), { vraag: item.question }))) {
                    self._doDelete(item.id);
                }
            },

            async _doDelete(id) {
                try {
                    await _apiFetch('/settings/api/faq/' + id + '/delete/', { method: 'DELETE' });
                    await this.loadItems();
                } catch (_e) {
                    this.errorMsg = gettext('Verwijderen mislukt.');
                }
            },

            // ----- Reorder -----
            async moveUp(index) {
                if (index <= 0) return;
                this._swapAndSave(index, index - 1);
            },

            async moveDown(index) {
                if (index >= this.items.length - 1) return;
                this._swapAndSave(index, index + 1);
            },

            async _swapAndSave(a, b) {
                // Swap in local array
                var tmp = this.items[a];
                this.items[a] = this.items[b];
                this.items[b] = tmp;

                // Send new order to server
                var ids = this.items.map(function (i) { return i.id; });
                try {
                    await _apiFetch('/settings/api/faq/reorder/', {
                        method: 'POST',
                        body: JSON.stringify({ ids: ids }),
                    });
                } catch (_e) {
                    // Revert on failure
                    await this.loadItems();
                }
            },
        };
    });
});
