/**
 * Primitivas del DOM compartidas por toda la interfaz.
 */

export const $ = (id) => document.getElementById(id);

export function setBusy(button, busy, label) {
  button.disabled = busy;
  button.textContent = label;
}

export function fillDatalist(id, items) {
  const list = $(id);
  if (!list) return;
  list.textContent = "";
  for (const item of items) {
    const option = document.createElement("option");
    option.value = item.name;
    list.append(option);
  }
}

export function previewRow(list, label, value) {
  if (value === null || value === undefined || value === "") return;
  const term = document.createElement("dt");
  term.textContent = label;
  const detail = document.createElement("dd");
  detail.textContent = value;
  list.append(term, detail);
}
