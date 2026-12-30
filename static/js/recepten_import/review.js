/* Recepten-import — controlescherm (lijst-met-vlaggen + poll + bulk-akkoord).
 *
 * Alpine-component (zelfde patroon als onboard.js): polt de parse-status, laadt
 * bij status=review het resultaat uit de review-API, en bevestigt de schone
 * recepten via het confirm-endpoint. Praat alleen met de COMMIT_7-9 endpoints. */
function recipeImportReview(pollUrl, reviewUrl, confirmUrl, editUrl, conventionUrl, linkProductUrl) {
  const FLAG_LABELS = {
    near_match: 'subrecept koppelen',
    undefined_child: 'subrecept koppelen',
    flour_sum: 'controleer bloem',
    total_mismatch: 'controleer totaal',
    experiment: 'experiment - meenemen?',
    ruis: 'is dit een recept?',
  };

  return {
    // Pure weergave-/selectie-helpers + klaar-scherm-methodes (afgesplitst, ADR-0007):
    // ingespreid zodat `this` bindt op de component.
    ...recipeImportHelpers(),
    ...recipeImportDone(),
    ...recipeImportYield(),
    // Koppel-URL als state-veld zodat de klaar-scherm-mixin 'm via this kan gebruiken.
    linkProductUrl: linkProductUrl,
    // Edit-URL idem, voor de opbrengst-mixin (syncPrefilledYields).
    editUrl: editUrl,
    // Klaar-scherm: product-koppel-picker per recept (multi-select) + de gekoppelde namen.
    productPickerFor: null,
    productQuery: '',
    selectedProducts: {}, // recept-id -> array van geselecteerde product-ids
    takeOver: true, // "allergenen en ingredienten overnemen?" (default aan)
    linkedProducts: {},
    linkProductError: '',
    state: 'parsing', // parsing | review | empty | error | done
    recipes: [],
    components: [],
    children: [],
    flags: [],
    candidates: [], // bestaande tenant-recepten voor de koppel-picker (COMMIT_5)
    ingredientCandidates: [], // bestaande tenant-ingredient-namen voor de naam-suggestie-datalist
    selectedName: null,
    // Genormaliseerde namen van de boom-knopen waarvan de ingredienten-tabel openstaat
    // (nesting-COMMIT_3, meerdere tegelijk). De boom-structuur zelf staat altijd open.
    expandedChildren: [],
    pickerOpenFor: null, // genormaliseerde child-naam met de koppel-picker open (COMMIT_5)
    pickerQuery: '',
    // Verplaats-onder-control (nesting-COMMIT_5): welke knoop heeft de picker open + een
    // inline melding (bv. de cyclus-weigering van de backend) bij welke knoop.
    movePickerFor: null,
    moveErrorFor: null,
    moveErrorMsg: '',
    // Selectie van hoofdrecept-regels per recept (COMMIT_4): _index -> array indices.
    selection: {},
    actionErrorFor: null,
    actionErrorMsg: '',
    // Selectie van subrecept-regels per component: node.normalized -> array indices.
    componentSelection: {},
    componentActionErrorFor: null,
    componentActionErrorMsg: '',
    // Inline fout bij een actie op een los sub-recept (verwijderen), per ch.normalized.
    childActionErrorFor: null,
    childActionErrorMsg: '',
    errorMsg: '',
    busy: false,
    // Hernoem-modal (COMMIT_3b): het nieuwe-naam-veld opent in een dialog. Gedeeld door
    // hoofdrecept ('recipe') en component/los sub-recept ('component'); `target` is r resp. node.
    renameModal: { open: false, kind: null, target: null, conflict: false, value: '', error: '', busy: false },
    result: { created: [], created_main: [], blocked: [], products: [], all_done: true },
    proposal: null, // conventie-voorstel uit build_review (eigen_profiel/bibliotheek/gedetecteerd)
    conventionDone: false, // blok verbergen na bevestigen of wegklikken
    // Structuur-suggestie "neem deeg over" (FASE 2): per recept-naam de done-/weggeklikt-staat.
    // Lokaal (sessie): de suggestie blijft serverkant herrekenen, dus de keuze leeft hier.
    doughDone: {},
    doughDismissed: {},
    pollTimer: null,

    start() {
      this.poll();
      this.pollTimer = setInterval(() => this.poll(), 2500);
    },

    stop() {
      if (this.pollTimer) clearInterval(this.pollTimer);
      this.pollTimer = null;
    },

    fail(msg) {
      this.stop();
      this.errorMsg = msg;
      this.state = 'error';
    },

    async poll() {
      try {
        const resp = await fetch(pollUrl);
        if (!resp.ok) return this.fail('Kon de status niet ophalen.');
        const data = await resp.json();
        if (data.status === 'error') return this.fail(data.error_message || 'Onleesbaar bestand.');
        if (data.status === 'confirmed') { this.stop(); this.state = 'done'; return; }
        if (data.status === 'review') { this.stop(); await this.loadReview(); }
        // uploaded / parsing -> blijf pollen
      } catch (e) {
        this.fail('Netwerkfout - probeer de pagina te verversen.');
      }
    },

    async loadReview() {
      const resp = await fetch(reviewUrl);
      if (!resp.ok) return this.fail('Kon het resultaat niet ophalen.');
      const data = await resp.json();
      this.recipes = data.recipes || [];
      this.components = data.components || [];
      this.children = data.children || [];
      this.flags = data.flags || [];
      this.candidates = data.candidates || [];
      this.ingredientCandidates = data.ingredient_candidates || [];
      this.proposal = data.convention_proposal || null;
      this.attachFlags();
      this.state = this.recipes.length ? 'review' : 'empty';
    },

    attachFlags() {
      const byName = {};
      for (const f of this.flags) {
        (byName[f.subject] = byName[f.subject] || []).push(f);
      }
      // _index komt van de server (build_review = de raw_parse-positie, die de
      // zekerheid-eerst-sortering overleeft). Hier alleen de vlag-objecten koppelen
      // voor de labels.
      this.recipes.forEach((r) => {
        r.flags = byName[r.name] || [];
      });
    },

    select(r) {
      this.selectedName = this.selectedName === r.name ? null : r.name;
    },

    toggleChild(ch) {
      // Alleen gedefinieerde childs klappen uit (ongedefinieerd = geen opbouw, T6).
      if (!ch.defined) return;
      const i = this.expandedChildren.indexOf(ch.normalized);
      if (i >= 0) this.expandedChildren.splice(i, 1);
      else this.expandedChildren.push(ch.normalized);
    },

    // Deze knoop is open: z'n eigen ingredienten-detail tonen (de boom-structuur zelf
    // staat altijd open - de guide-lijn toont de hiërarchie, klikken klapt de tabel uit).
    isOpen(ch) {
      return this.expandedChildren.includes(ch.normalized);
    },

    async savePercentage(r, ingredientIndex, value) {
      const pct = parseFloat(value);
      if (!(pct > 0)) return;
      await this.patchEdit({
        action: 'edit_ingredient',
        recipe_index: r._index,
        ingredient_index: ingredientIndex,
        percentage: pct,
      });
    },

    async saveName(r, ingredientIndex, value) {
      // Naam-correctie: leeg/whitespace weert de serializer (nette 400 -> scherm-fout).
      await this.patchEdit({
        action: 'edit_ingredient',
        recipe_index: r._index,
        ingredient_index: ingredientIndex,
        ingredient_name: value,
      });
    },

    async toggleFlour(r, ingredientIndex, checked) {
      // Bloem-toggle (is_flour): herberekent de bloem-/geen-bloem-vlaggen serverkant.
      await this.patchEdit({
        action: 'edit_ingredient',
        recipe_index: r._index,
        ingredient_index: ingredientIndex,
        is_flour: checked,
      });
    },

    // --- Subrecept-regels bewerken (component, geadresseerd op naam i.p.v. recipe_index) ---
    // Spiegelt save*/toggleFlour maar dan op een boom-knoop (component). node.canonical_name
    // is de subrecept-naam; de server zoekt 'm op in raw["components"].

    async saveComponentName(node, ingredientIndex, value) {
      await this.patchEdit({
        action: 'edit_component_ingredient',
        component_name: node.canonical_name,
        ingredient_index: ingredientIndex,
        ingredient_name: value,
      });
    },

    async saveComponentPercentage(node, ingredientIndex, value) {
      const pct = parseFloat(value);
      if (!(pct > 0)) return;
      await this.patchEdit({
        action: 'edit_component_ingredient',
        component_name: node.canonical_name,
        ingredient_index: ingredientIndex,
        percentage: pct,
      });
    },

    async saveComponentGram(node, ingredientIndex, value) {
      const grams = parseFloat(value);
      if (!(grams > 0)) return;
      await this.patchEdit({
        action: 'edit_component_ingredient',
        component_name: node.canonical_name,
        ingredient_index: ingredientIndex,
        amount_grams: grams,
      });
    },

    async toggleComponentFlour(node, ingredientIndex, checked) {
      await this.patchEdit({
        action: 'edit_component_ingredient',
        component_name: node.canonical_name,
        ingredient_index: ingredientIndex,
        is_flour: checked,
      });
    },

    async markComponentSoak(node, ingredientIndex, checked) {
      // Weekwater op een subrecept-regel (spiegelt markSoak); de bakker beslist.
      await this.patchEdit({
        action: 'mark_component_soak',
        component_name: node.canonical_name,
        ingredient_index: ingredientIndex,
        is_soak: checked,
      });
    },

    // --- Subrecept-regels selecteren + groeperen/verwijderen (spiegelt COMMIT_4) ---
    // Eigen selectie-state per component (node.normalized), los van de hoofdrecept-selectie.

    selectedComponentIndices(node) {
      return this.componentSelection[node.normalized] || [];
    },

    selectedComponentCount(node) {
      return this.selectedComponentIndices(node).length;
    },

    isComponentSelected(node, ii) {
      return this.selectedComponentIndices(node).includes(ii);
    },

    toggleComponentSelect(node, ii) {
      const cur = this.componentSelection[node.normalized] || [];
      const i = cur.indexOf(ii);
      if (i >= 0) cur.splice(i, 1);
      else cur.push(ii);
      this.componentSelection[node.normalized] = cur;
    },

    clearComponentSelection(node) {
      delete this.componentSelection[node.normalized];
    },

    componentSelectionLabel(node) {
      const n = this.selectedComponentCount(node);
      return n === 1 ? '1 regel geselecteerd' : `${n} regels geselecteerd`;
    },

    async groupComponentSelected(node) {
      const indices = this.selectedComponentIndices(node);
      if (!indices.length) return;
      const name = window.prompt('Naam voor het nieuwe (geneste) subrecept');
      if (name === null) return; // geannuleerd: geen actie
      await this.patchComponentAction(node, {
        action: 'group_component_to_subrecipe',
        component_name: node.canonical_name,
        ingredient_indices: indices,
        new_component_name: name,
      });
    },

    async deleteComponentSelected(node) {
      const indices = this.selectedComponentIndices(node);
      if (!indices.length) return;
      await this.patchComponentAction(node, {
        action: 'delete_component_ingredients',
        component_name: node.canonical_name,
        ingredient_indices: indices,
      });
    },

    async patchComponentAction(node, payload) {
      // Herstelbare edit: een 400 toont inline bij dit subrecept + laat de selectie staan;
      // succes wist de selectie en herlaadt de review (boom toont het resultaat).
      this.componentActionErrorFor = null;
      this.componentActionErrorMsg = '';
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.componentActionErrorFor = node.normalized;
          this.componentActionErrorMsg = data.error || 'Bewerking kon niet.';
          return;
        }
        this.clearComponentSelection(node);
        await this.loadReview();
      } catch (e) {
        this.componentActionErrorFor = node.normalized;
        this.componentActionErrorMsg = 'Netwerkfout bij bewerken.';
      }
    },

    async saveGram(r, ingredientIndex, value) {
      // Gram-edit: grammen worden de waarheid; de server herrekent % + voordeeg-% en
      // loadReview ververst de consistente set. Leeg/<=0 weert de serializer (COMMIT_2).
      const grams = parseFloat(value);
      if (!(grams > 0)) return;
      await this.patchEdit({
        action: 'edit_ingredient',
        recipe_index: r._index,
        ingredient_index: ingredientIndex,
        amount_grams: grams,
      });
    },

    async resolveChild(child, route) {
      if (!route) return;
      const idx = this.flags.findIndex(
        (f) => f.kind === 'undefined_child' && f.subject === child.canonical_name
      );
      if (idx < 0) return;
      await this.patchEdit({ action: 'resolve_flag', flag_index: idx, resolution: route });
    },

    // --- Matchen tegen bestaande recepten (COMMIT_5) ---

    async linkExisting(childName, recipeId) {
      // Koppel een child aan een bestaand recept (geen dubbele). De mens kiest; nooit auto.
      this.pickerOpenFor = null;
      this.pickerQuery = '';
      await this.patchEdit({
        action: 'link_existing',
        child_name: childName,
        existing_recipe_id: recipeId,
      });
    },

    async takeOverDough(recipe, suggestion) {
      // Maak dit recept een variant van een bestaand deeg: de server slaat de
      // basisdeeg-target op en dropt de gedekte sublagen, zodat confirm een wrapper
      // bouwt i.p.v. een dubbel deeg. De mens kiest; nooit auto.
      const name = recipe.name;
      await this.patchEdit({
        action: 'take_over_dough',
        recipe_index: recipe._index,
        existing_recipe_id: suggestion.recipe_id,
      });
      if (this.state !== 'error') this.doughDone[name] = suggestion.recipe_name;
    },

    dismissDough(recipe) {
      // "Nee, apart houden": suggestie wegklikken, normale flow (apart recept).
      this.doughDismissed[recipe.name] = true;
    },

    fmtPp(value) {
      // Procentpunt met NL-komma voor het verschil-overzicht (54.5 -> "54,5").
      return String(value).replace('.', ',');
    },

    async resolveConflict(recipe, resolution, newName) {
      // Hoofdrecept dat al bestaat: koppelen (= bestaande gebruiken) of hernoemen (= beide
      // houden). 'Nieuw aanmaken' met dezelfde naam kan niet, dus dat bieden we niet aan.
      const payload = {
        action: 'resolve_conflict',
        recipe_index: recipe._index,
        conflict_resolution: resolution,
      };
      if (resolution === 'rename') payload.new_name = (newName || '').trim();
      await this.patchEdit(payload);
    },

    openRenameRecipe(recipe) {
      // Hoofdrecept hernoemen: altijd beschikbaar (potlood naast de naam), niet alleen bij een
      // conflict. De prefill volgt riRenamePrefill - bij een echt conflict " (import)", anders de
      // kale (AI-)naam om bij te schaven.
      const conflict = !!recipe.match_suggestion;
      this.renameModal = {
        open: true, kind: 'recipe', target: recipe, conflict,
        value: riRenamePrefill(recipe.name, recipe, conflict), error: '', busy: false,
      };
    },

    openRenameComponent(node) {
      // Component/los sub-recept hernoemen: zelfde modal, ander adres (component_name).
      const conflict = !!node.match_suggestion;
      this.renameModal = {
        open: true, kind: 'component', target: node, conflict,
        value: riRenamePrefill(node.canonical_name, node, conflict), error: '', busy: false,
      };
    },

    closeRename() {
      this.renameModal.open = false;
    },

    async confirmRename() {
      // Eén bevestig-pad voor beide soorten: de payload verschilt alleen in het adres
      // (recipe_index vs component_name). Een 400 (naam bestaat al) blijft IN de modal staan;
      // succes ververst de review en sluit de modal. Single-source: de server beslist.
      const m = this.renameModal;
      const name = (m.value || '').trim();
      if (!name) { m.error = 'Geef een nieuwe naam.'; return; }
      const payload = m.kind === 'recipe'
        ? {
            action: 'resolve_conflict', recipe_index: m.target._index,
            conflict_resolution: 'rename', new_name: name,
          }
        : {
            action: 'resolve_component_conflict', component_name: m.target.canonical_name,
            conflict_resolution: 'rename', new_name: name,
          };
      m.busy = true;
      m.error = '';
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          m.error = data.error || 'Hernoemen kon niet.';
          return;
        }
        m.open = false;
        await this.loadReview();
      } catch (e) {
        m.error = 'Netwerkfout bij hernoemen.';
      } finally {
        m.busy = false;
      }
    },

    togglePicker(normalized) {
      this.pickerOpenFor = this.pickerOpenFor === normalized ? null : normalized;
      this.pickerQuery = '';
    },

    filteredCandidates() {
      const q = this.pickerQuery.trim().toLowerCase();
      if (!q) return this.candidates;
      return this.candidates.filter((c) => c.name.toLowerCase().includes(q));
    },

    // --- Verplaats onder een andere ouder (nesting-COMMIT_5; POST't de C4-actie) ---

    toggleMovePicker(normalized) {
      this.movePickerFor = this.movePickerFor === normalized ? null : normalized;
      this.moveErrorFor = null;
      this.moveErrorMsg = '';
    },

    // De geldige nieuwe ouders voor deze knoop: het recept (= los aan het hoofddeeg) +
    // de andere boom-knopen, MINUS de knoop zelf en z'n nakomelingen (die laatste zouden
    // een cyclus geven - de UI biedt ze niet aan; de backend weigert ze sowieso).
    moveCandidates(r, node) {
      const tree = r.tree || [];
      const start = tree.indexOf(node);
      const descendants = new Set();
      for (let j = start + 1; j < tree.length && tree[j].depth > node.depth; j++) {
        descendants.add(tree[j].normalized);
      }
      const out = [{ parent_name: r.name, label: r.name + ' (los aan het hoofddeeg)' }];
      for (const n of tree) {
        if (n.normalized === node.normalized || descendants.has(n.normalized)) continue;
        out.push({ parent_name: n.canonical_name, label: n.canonical_name });
      }
      return out;
    },

    async moveUnder(node, newParentName) {
      this.movePickerFor = null;
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            action: 'move_under',
            child_name: node.canonical_name,
            new_parent_name: newParentName,
          }),
        });
        if (!resp.ok) {
          // Cyclus-weigering (of andere 400): toon de backend-melding inline; de boom
          // blijft intact (geen loadReview, geen kapotte optimistic-state).
          const data = await resp.json().catch(() => ({}));
          this.moveErrorFor = node.normalized;
          this.moveErrorMsg = data.error || 'Verplaatsen kon niet.';
          return;
        }
        this.moveErrorFor = null;
        this.moveErrorMsg = '';
        await this.loadReview();
      } catch (e) {
        this.moveErrorFor = node.normalized;
        this.moveErrorMsg = 'Netwerkfout bij verplaatsen.';
      }
    },

    linkedName(recipeId) {
      const hit = this.candidates.find((c) => c.recipe_id === recipeId);
      return hit ? hit.name : 'een bestaand recept';
    },

    // --- Los sub-recept: koppelen onder een recept uit DEZE import + verwijderen ---

    looseMoveCandidates() {
      // De recepten van deze import als mogelijke ouder (move_under promoot zo nodig de
      // platte regel tot component en hangt 'm onder het recept).
      return this.recipes.map((r) => ({ parent_name: r.name, label: r.name }));
    },

    async deleteChild(ch) {
      // Onomkeerbaar binnen de review: haalt het losse stuk overal weg (boom-index, component,
      // links én de platte starter-regel). Bevestigen, want het verdwijnt uit het recept.
      if (!window.confirm("'" + ch.canonical_name + "' helemaal verwijderen uit deze import?")) {
        return;
      }
      this.childActionErrorFor = null;
      this.childActionErrorMsg = '';
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({ action: 'delete_child', child_name: ch.canonical_name }),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.childActionErrorFor = ch.normalized;
          this.childActionErrorMsg = data.error || 'Verwijderen kon niet.';
          return;
        }
        await this.loadReview();
      } catch (e) {
        this.childActionErrorFor = ch.normalized;
        this.childActionErrorMsg = 'Netwerkfout bij verwijderen.';
      }
    },

    async patchEdit(payload) {
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) return this.fail('Bewerking mislukt.');
        await this.loadReview(); // vlaggen opnieuw afleiden
      } catch (e) {
        this.fail('Netwerkfout bij bewerken.');
      }
    },

    isFlagged(r) {
      // `flagged` komt van de server (build_review): naam-conflict of een eigen vlag.
      return !!r.flagged;
    },

    flagLabel(f) {
      return FLAG_LABELS[f.kind] || 'controleer';
    },

    // Zekerheid-eerst: twee secties - te controleren bovenaan, schoon eronder.
    get flaggedRecipes() {
      return this.recipes.filter((r) => this.isFlagged(r));
    },

    get cleanRecipes() {
      return this.recipes.filter((r) => !this.isFlagged(r));
    },

    get cleanCount() {
      return this.recipes.filter((r) => !this.isFlagged(r)).length;
    },

    get flaggedCount() {
      return this.recipes.length - this.cleanCount;
    },

    // Conflict-grendel (C4/C5): de afgeleide grendel-staat in één doorrekening (uit `conflict.js`).
    // Levert { count, barText, linkOps } - de enige bron is de server-status op recepten/knopen.
    get grendel() {
      return riGrendel(this.recipes, this.children);
    },

    async linkAllExisting() {
      // Bulk "Koppel alle bestaande": snapshot de koppel-ops VOORAF (zodat een tussentijdse
      // loadReview de lijst niet verschuift), patch ze sequentieel ZONDER per-call refresh
      // (geen storm), 1x loadReview na afloop. Stopt bij de eerste fout; de rest blijft zichtbaar.
      if (this.busy) return;
      const ops = this.grendel.linkOps;
      if (!ops.length) return;
      this.busy = true;
      try {
        for (const payload of ops) {
          const resp = await fetch(editUrl, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
            body: JSON.stringify(payload),
          });
          if (!resp.ok) break;
        }
        await this.loadReview();
      } finally {
        this.busy = false;
      }
    },

    acceptClean() {
      // Alle recepten die in orde zijn in een keer (bulk-hoofdactie). Een in-orde-recept
      // bereikt per definitie geen conflict (server: unresolved_conflict=false), dus de bulk
      // blijft beschikbaar ook als er elders nog conflicten openstaan. Fail-closed: locked weren.
      const indices = this.recipes
        .filter((r) => !this.isFlagged(r) && !riIsLocked(r))
        .map((r) => r._index);
      if (!indices.length) return;
      return this._confirm(indices);
    },

    acceptOne(r) {
      // Een enkel recept accepteren (de rustige per-recept-uitzondering). Grendel: een recept
      // met een onopgelost (eigen of bereikt) conflict kan niet (fail-closed).
      if (riIsLocked(r)) return;
      return this._confirm([r._index]);
    },

    async confirmConvention() {
      // "Ja, zo reken ik": tenant-profiel opslaan + de geanonimiseerde bibliotheek voeden.
      if (!this.proposal || this.busy) return;
      this.busy = true;
      const data = this.proposal.data || {};
      try {
        const resp = await fetch(conventionUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({
            summary: this.proposal.summary,
            flour_basis: data.flour_basis || '',
            recipe_type: data.recipe_type || '',
          }),
        });
        if (!resp.ok) {
          this.busy = false;
          return this.fail('Onthouden mislukt.');
        }
        this.conventionDone = true;
      } catch (e) {
        this.fail('Netwerkfout bij onthouden.');
      }
      this.busy = false;
    },

    dismissConvention() {
      // "Nee, niet onthouden": blok wegklikken, niets opslaan.
      this.conventionDone = true;
    },

    async markSoak(r, ingredientIndex, checked) {
      // Weekwater-markering: de bakker beslist welk water niet voor het deeg telt.
      await this.patchEdit({
        action: 'mark_soak',
        recipe_index: r._index,
        ingredient_index: ingredientIndex,
        is_soak: checked,
      });
    },

    // --- Regels groeperen/verwijderen (COMMIT_4; selectie-helpers in review_helpers.js) ---

    async groupSelected(r, role) {
      const indices = this.selectedIndices(r);
      if (!indices.length) return;
      // Twee routes (net als de editor): voorbereiding = voordeeg, afwerking = toevoeging
      // (zaden over een brood, een laklaag). De buitendeur valideert naam + rol.
      const isAfwerking = role === 'afwerking';
      const name = window.prompt(
        isAfwerking ? 'Naam voor de toevoeging (bv. zaden, glazuur)' : 'Naam voor het nieuwe subrecept'
      );
      if (name === null) return; // geannuleerd: geen actie
      const payload = {
        action: 'group_to_component',
        recipe_index: r._index,
        ingredient_indices: indices,
        component_name: name,
      };
      if (isAfwerking) payload.component_role = 'afwerking';
      await this.patchAction(r, payload);
    },

    async deleteSelected(r) {
      const indices = this.selectedIndices(r);
      if (!indices.length) return;
      await this.patchAction(r, {
        action: 'delete_ingredients',
        recipe_index: r._index,
        ingredient_indices: indices,
      });
    },

    async patchAction(r, payload) {
      // Herstelbare edit: een 400 toont inline + laat de selectie staan (corrigeren);
      // succes wist de selectie en herlaadt de review (boom toont het resultaat).
      this.actionErrorFor = null;
      this.actionErrorMsg = '';
      try {
        const resp = await fetch(editUrl, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify(payload),
        });
        if (!resp.ok) {
          const data = await resp.json().catch(() => ({}));
          this.actionErrorFor = r._index;
          this.actionErrorMsg = data.error || 'Bewerking kon niet.';
          return;
        }
        this.clearSelection(r);
        await this.loadReview();
      } catch (e) {
        this.actionErrorFor = r._index;
        this.actionErrorMsg = 'Netwerkfout bij bewerken.';
      }
    },

    hydrationLabel(r) {
      const h = r.hydration;
      if (!h) return '';
      return h.has_soak
        ? `Hydratatie — deeg ${h.working}% · totaal ${h.total}%`
        : `Hydratatie ${h.total}%`;
    },


    uncertainReason(ing) {
      // Korte uitleg WAAROM een regel onzeker is (conversie of vage hoeveelheid).
      if (ing.confidence === 'hoog') return '';
      const unit = (ing.unit || '').toLowerCase();
      if (['el', 'tl', 'kop'].includes(unit)) return 'ruwe omrekening van ' + ing.unit;
      return 'controleer deze hoeveelheid';
    },

    async _confirm(indices) {
      if (this.busy || !indices.length) return;
      this.busy = true;
      // Verse poging: een oude blokkade-melding uit een vorige bevestiging wissen, zodat de banner
      // altijd de UITKOMST van DEZE poging toont (en niet stil blijft hangen).
      this.result.blocked = [];
      if (!(await this.syncPrefilledYields(indices))) {
        this.busy = false;
        return this.fail('Opbrengst bevestigen mislukt.');
      }
      try {
        const resp = await fetch(confirmUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this.csrf() },
          body: JSON.stringify({ recipe_indices: indices }),
        });
        if (!resp.ok) {
          this.busy = false;
          return this.fail('Aanmaken mislukt.');
        }
        this.result = await resp.json();
        // Gedeeltelijk bevestigd (stranding-fix): de rest staat nog in het controlescherm, dus
        // terug naar review i.p.v. het klaar-scherm. Pas bij all_done het overzicht tonen.
        if (this.result.all_done) {
          this.state = 'done';
        } else {
          await this.loadReview();
        }
      } catch (e) {
        this.fail('Netwerkfout bij aanmaken.');
      }
      this.busy = false;
    },

    csrf() {
      const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
  };
}
