/**
 * actionsMixin - toolbar-acties van het recept-detail 1-scherm:
 * dupliceren en archiveren (Meer-menu). Recept printen staat in printen.js.
 *
 * Dupliceren volgt de redirect_url uit het server-antwoord: de server
 * is single source voor het doel (wijst tijdens Fase 2 naar de sheet
 * tot COMMIT_13 hem omzet naar het detail-scherm).
 */
import { apiPost } from '../shared/fetch.js';
import { confirm, toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';

var actionsMixin = {
    isDuplicating: false,

    duplicateRecipe: async function () {
        if (!this.recipeId || this.isDuplicating) return;
        this.isDuplicating = true;
        try {
            var result = await apiPost(
                '/recipes/api/recipes/' + this.recipeId + '/duplicate/', {}
            );
            if (result.ok && result.data && result.data.redirect_url) {
                toast('success', zin(gettext('“%(naam)s” aangemaakt'), { naam: result.data.name }));
                this._navigate(result.data.redirect_url);
            } else {
                var msg = (result.data && result.data.error) || gettext('Dupliceren mislukt');
                toast('error', msg);
            }
        } catch (err) {
            toast('error', zin(gettext('Dupliceren mislukt: %(fout)s'), { fout: err.message }));
        } finally {
            this.isDuplicating = false;
        }
    },

    confirmArchiveRecipe: function () {
        if (!this.recipeId) return;
        var self = this;
        confirm({
            title: gettext('Recept archiveren'),
            desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt archiveren?'), { naam: this.recipeName }),
            confirmText: gettext('Archiveren'),
            danger: true,
            onConfirm: function () { self._archiveRecipe(); },
        });
    },

    _archiveRecipe: async function () {
        try {
            var result = await apiPost(
                '/recipes/api/recipes/' + this.recipeId + '/archive/', {}
            );
            if (result.ok) {
                // Archiveren is een bewuste exit; de unsaved-guard hoeft
                // niet meer te vuren over een net gearchiveerd recept.
                this.isDirty = false;
                this.prodDirty = false;
                toast('success', zin(gettext('“%(naam)s” gearchiveerd'), { naam: this.recipeName }));
                this._navigate('/recipes/');
            } else {
                var msg = (result.data && result.data.error) || gettext('Archiveren mislukt');
                toast('error', msg);
            }
        } catch (err) {
            toast('error', zin(gettext('Archiveren mislukt: %(fout)s'), { fout: err.message }));
        }
    },

    /** Los uitgebroken zodat de browser-unit-tests navigatie kunnen stubben. */
    _navigate: function (url) {
        window.location.href = url;
    },
};

export { actionsMixin };
