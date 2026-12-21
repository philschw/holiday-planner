// Small progressive enhancements; every page also works without JavaScript.

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (e) => {
    if (!window.confirm(form.dataset.confirm)) e.preventDefault();
  });
});

// Item form: nights only apply to stops, from/to only to legs.
const itemForm = document.getElementById("item-form");
if (itemForm) {
  const sync = () => {
    const kind = itemForm.querySelector("input[name=kind]:checked")?.value;
    itemForm.querySelectorAll(".stop-only").forEach((el) => (el.hidden = kind !== "stop"));
    itemForm.querySelectorAll(".leg-only").forEach((el) => (el.hidden = kind !== "leg"));
  };
  itemForm.addEventListener("change", sync);
  sync();
}

// Option form: extra sub-line rows and a live option total.
const optionForm = document.getElementById("option-form");
if (optionForm) {
  const parse = (text) => {
    let s = (text || "").replace(/['’\s]/g, "").replace(/^(CHF|EUR|€)/i, "");
    if (s.includes(",") && !s.includes(".") && /,\d{1,2}$/.test(s)) s = s.replace(",", ".");
    const v = parseFloat(s.replace(/,/g, ""));
    return Number.isFinite(v) ? v : 0;
  };
  const fmt = (v) => {
    const opts = Number.isInteger(v) ? {} : { minimumFractionDigits: 2, maximumFractionDigits: 2 };
    return v.toLocaleString("de-CH", opts);
  };
  const out = document.getElementById("option-total");
  const update = () => {
    let total = 0;
    optionForm.querySelectorAll("input.amt").forEach((input) => {
      const row = input.closest(".subrow");
      const removed = row?.querySelector("input[type=checkbox]")?.checked;
      if (!removed) total += parse(input.value);
    });
    out.textContent = fmt(Math.round(total * 100) / 100);
  };
  optionForm.addEventListener("input", update);
  optionForm.addEventListener("change", update);
  update();

  document.getElementById("add-subline").addEventListener("click", () => {
    const rows = optionForm.querySelectorAll(".subrow.new");
    const clone = rows[rows.length - 1].cloneNode(true);
    clone.querySelectorAll("input").forEach((i) => (i.value = ""));
    rows[rows.length - 1].after(clone);
    clone.querySelector("input").focus();
  });
}

// Packing list: tick items without reloading the page.
document.querySelectorAll("form[data-tick]").forEach((form) => {
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const li = form.closest("li");
    const button = form.querySelector("button");
    try {
      const res = await fetch(form.action, { method: "POST", headers: { "X-Requested-With": "fetch" } });
      if (!res.ok) throw new Error(res.status);
      const data = await res.json();
      li.classList.toggle("done", data.checked);
      button.setAttribute("aria-pressed", String(data.checked));
      document.getElementById("pack-done").textContent = data.done;
      document.getElementById("pack-total").textContent = data.total;
      document.getElementById("pack-bar").style.width = (data.total ? (100 * data.done) / data.total : 0) + "%";
    } catch {
      form.submit(); // fall back to a normal post
    }
  });
});

// Packing category pickers: show the text box only for "New category…".
document.querySelectorAll("[data-catpick]").forEach((pick) => {
  const select = pick.querySelector("select");
  const input = pick.querySelector("input");
  const sync = () => {
    const isNew = select.value === "__new__";
    input.hidden = !isNew;
    input.required = isNew;
    if (!isNew) input.value = "";
  };
  select.addEventListener("change", () => {
    sync();
    if (select.value === "__new__") input.focus();
  });
  sync();
});
