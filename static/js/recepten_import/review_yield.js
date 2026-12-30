/* Batch-opbrengst in het controlescherm (COMMIT_7) - mixin op recipeImportReview,
 * zelfde patroon als review_helpers.js/review_done.js: ingespreid zodat `this`
 * bindt op de component. Prefill uit de bron, de bakker bevestigt; de bevestigde
 * waarde gaat als `batch_yield_confirmed` (het COMMIT_6-contract) naar de node. */
function recipeImportYield() {
  return {
    yieldFoundLabel(r) {
      // Wat de bron noemt (parse-prefill): stuks en/of gewicht. Gewicht is alleen
      // informatief; het bevestig-veld is stuks (gram-batches zijn Fase D-voorraad).
      const parts = [];
      if (r.yield_count) parts.push(Math.round(r.yield_count) + ' stuks');
      if (r.yield_grams) {
        parts.push(r.yield_grams >= 1000
          ? (Math.round(r.yield_grams / 100) / 10).toLocaleString('nl-NL') + ' kg'
          : Math.round(r.yield_grams) + ' g');
      }
      return parts.join(' / ');
    },

    yieldValue(r) {
      // Veld-waarde: de bevestigde opbrengst; een EXPLICIETE null (sleutel
      // aanwezig) is de opt-out van de bakker - dan de prefill NIET terugvullen.
      // Alleen een nooit-aangeraakte node toont de prefill uit de bron.
      if ('batch_yield_confirmed' in r) return r.batch_yield_confirmed ?? '';
      return r.yield_count ? Math.round(r.yield_count) : '';
    },

    async saveOpbrengst(r, value) {
      const n = parseInt(value, 10);
      if (value !== '' && !(n >= 1)) return; // input-min vangt dit al; geen halve save
      await this.patchEdit({
        action: 'set_opbrengst',
        recipe_index: r._index,
        batch_yield: value === '' ? null : n,
      });
    },

    async syncPrefilledYields(indices) {
      // "Laat staan bij bevestigen": een prefill die zichtbaar in het veld stond toen
      // de bakker het recept bevestigde telt als bevestigd en wordt eerst gepersisteerd
      // (set_opbrengst, het COMMIT_6-contract). Mislukt dat, dan stopt de bevestiging:
      // fail-closed, geen recept aanmaken met dubbelzinnige batch-staat.
      for (const idx of indices) {
        const r = this.recipes.find((x) => x._index === idx);
        // Sleutel aanwezig = de bakker heeft al gekozen (waarde of expliciete
        // opt-out-null): niets syncen. Alleen een onaangeraakte prefill telt.
        if (!r || 'batch_yield_confirmed' in r || !r.yield_count) continue;
        const resp = await fetch(this.editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            action: 'set_opbrengst',
            recipe_index: r._index,
            batch_yield: Math.round(r.yield_count),
          }),
        });
        if (!resp.ok) return false;
      }
      return true;
    },
  };
}
