// Verlies-standaard modal (C4).
//
// Onderschept het opslaan van het Recepturen-form: alleen als een standaard-waarde
// gewijzigd is EN er afwijkende recepten zijn, opent de modal met per recept het
// verschil (eigen waarde -> nieuwe standaard). "Toepassen" injecteert de aangevinkte
// recept-ids in het form en submit; "Annuleren" sluit zonder op te slaan.
//
// Progressive enhancement: zonder JS submit het form gewoon de defaults (geen modal,
// geen reset) - geen kapotte staat. Backoffice-JS mag modern zijn.

(() => {
  const gettext =
    window.django && typeof django.gettext === "function"
      ? django.gettext
      : (s) => s;
  const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);

  const form = document.getElementById("recepturen-form");
  const modal = document.getElementById("verlies-modal");
  if (!form || !modal) return;

  const prodInput = document.getElementById("default_production_loss");
  const bakeInput = document.getElementById("default_bake_loss");
  if (!prodInput || !bakeInput) return;

  const origProd = prodInput.value;
  const origBake = bakeInput.value;

  const parse = (value) => {
    if (value === null || value === undefined || value === "") return null;
    const n = parseFloat(String(value).replace(",", "."));
    return Number.isNaN(n) ? null : n;
  };

  const fmt = (n) => `${(Math.round(n * 10) / 10).toString().replace(".", ",")}%`;

  function fillDiff() {
    const targets = {
      production: parse(prodInput.value),
      bake: parse(bakeInput.value),
    };
    modal.querySelectorAll(".vm-rec").forEach((row) => {
      const own = {
        production: parse(row.dataset.productionLoss),
        bake: parse(row.dataset.bakeLoss),
      };
      row.querySelectorAll(".vm-diff-item").forEach((item) => {
        const field = item.dataset.field;
        const valueEl = item.querySelector(".vm-diff-value");
        const ownVal = own[field];
        const newVal = targets[field];
        valueEl.replaceChildren();
        if (ownVal === null || newVal === null || ownVal === newVal) {
          const shown = newVal !== null ? newVal : ownVal;
          const span = document.createElement("span");
          span.className = "vm-same";
          span.textContent = zin(gettext("%(waarde)s (ongewijzigd)"), {
            waarde: shown !== null ? fmt(shown) : "-",
          });
          valueEl.appendChild(span);
        } else {
          const oldS = document.createElement("span");
          oldS.className = "vm-old";
          oldS.textContent = fmt(ownVal);
          const arrow = document.createElement("span");
          arrow.className = "vm-arrow";
          arrow.textContent = "→";
          const newS = document.createElement("span");
          newS.className = "vm-new";
          newS.textContent = fmt(newVal);
          valueEl.append(oldS, arrow, newS);
        }
      });
    });
  }

  const openModal = () => {
    fillDiff();
    modal.hidden = false;
  };
  const closeModal = () => {
    modal.hidden = true;
  };

  let confirmed = false;

  form.addEventListener("submit", (event) => {
    if (confirmed) return;
    const changed =
      parse(prodInput.value) !== parse(origProd) ||
      parse(bakeInput.value) !== parse(origBake);
    const hasDeviating = modal.dataset.hasRecipes === "true";
    if (changed && hasDeviating) {
      event.preventDefault();
      openModal();
    }
  });

  document
    .getElementById("verlies-modal-cancel")
    .addEventListener("click", closeModal);

  document
    .getElementById("verlies-modal-apply")
    .addEventListener("click", () => {
      modal.querySelectorAll(".vm-rec").forEach((row) => {
        const check = row.querySelector(".vm-check");
        if (check && check.checked) {
          const hidden = document.createElement("input");
          hidden.type = "hidden";
          hidden.name = "reset_recipe_ids";
          hidden.value = row.dataset.recipeId;
          form.appendChild(hidden);
        }
      });
      confirmed = true;
      closeModal();
      if (form.requestSubmit) {
        form.requestSubmit();
      } else {
        form.submit();
      }
    });
})();
