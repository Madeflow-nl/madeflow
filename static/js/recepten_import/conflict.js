/* Recepten-import — naamconflict & grendel (pure logica, geen DOM, geen Alpine `this`).
 *
 * De waarheid komt van de server (build_review): per recept `unresolved_conflict` +
 * `conflict_names`, per knoop `match_suggestion`/`linked_recipe_id`/`conflict_resolution`.
 * Dit bestand leidt daar de scherm-afgeleiden uit af (grendel-teller, koppel-ops, labels) als
 * losse, testbare functies. review.js bindt eraan via dunne getters. Eén plek voor de
 * fail-closed-regels, zodat ze niet als verspreide methodes in het god-object verzanden. */

// Heeft dit recept (incl. de bereikbare componenten) nog een onopgelost conflict? Fail-closed:
// alles behalve een expliciete `false` telt als op slot (ontbrekende status = niet accepteren).
function riIsLocked(recipe) {
  return recipe.unresolved_conflict !== false;
}

// De done-tekst van een opgelost conflict (recept OF component, beide dragen conflict_resolution).
function riConflictLabel(node) {
  const res = node.conflict_resolution;
  if (!res) return '';
  if (res === 'link' || res === 'skip') {
    return '✓ Gekoppeld - de bestaande blijft, deze import wordt overgeslagen.';
  }
  if (res.startsWith('rename:')) return '✓ Wordt geïmporteerd als "' + res.slice(7) + '".';
  return '';
}

// De startwaarde voor de hernoem-modal. Een al gekozen rename (re-edit) wint, zodat je verder typt
// op je eigen naam i.p.v. de AI-naam. Bij een echt conflict suffixen we " (import)" zodat hernoemen
// standaard een verse, niet-botsende kopie wordt; een schone naam (geen conflict) prefilt kaal,
// zodat je de AI-naam gewoon kunt bijschaven.
function riRenamePrefill(currentName, node, conflict) {
  const res = node.conflict_resolution;
  if (typeof res === 'string' && res.startsWith('rename:')) return res.slice(7);
  return conflict ? currentName + ' (import)' : currentName;
}

// Verzamel elk onopgelost conflict dat een match_suggestion draagt als een koppel-PATCH, voor de
// bulk "Koppel alle bestaande". Hoofdrecept -> resolve_conflict 'link'; component/los sub-recept ->
// link_existing (NOOIT resolve_conflict, dat zou de parent dangling laten). Gededupt op
// genormaliseerde naam zodat een gedeeld component één keer koppelt. Niet-koppelbaar (geen match)
// blijft eruit en dus zichtbaar onopgelost - nooit stil overgeslagen of fake-opgelost.
function riCollectLinkOps(recipes, children) {
  const ops = [];
  const seen = new Set();
  const addNode = (node) => {
    if (
      node.match_suggestion &&
      !node.linked_recipe_id &&
      !node.conflict_resolution &&
      !seen.has(node.normalized)
    ) {
      seen.add(node.normalized);
      ops.push({
        action: 'link_existing',
        child_name: node.canonical_name,
        existing_recipe_id: node.match_suggestion.recipe_id,
      });
    }
  };
  for (const r of recipes) {
    if (r.match_suggestion && !r.conflict_resolution) {
      ops.push({ action: 'resolve_conflict', recipe_index: r._index, conflict_resolution: 'link' });
    }
    for (const node of r.tree || []) addNode(node);
  }
  for (const node of children) addNode(node);
  return ops;
}

// De afgeleide grendel-staat in één doorrekening: de unieke conflict-namen (een gedeeld component
// telt één keer), de tellertekst, en de koppelbare bulk-ops. review.js bindt hier z'n `grendel`-
// getter aan.
function riGrendel(recipes, children) {
  const names = new Set();
  for (const r of recipes) for (const n of r.conflict_names || []) names.add(n);
  const count = names.size;
  const barText =
    count === 1
      ? '1 naamconflict op te lossen voor je kunt bevestigen'
      : count + ' naamconflicten op te lossen voor je kunt bevestigen';
  return { count, barText, linkOps: riCollectLinkOps(recipes, children) };
}
