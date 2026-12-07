/**
 * Etiquetas del formulario de descarga: chips, entrada y sección plegable.
 */

import { state } from "../state.js";
import { $ } from "../ui.js";
import { splitTags, textSpan, uniqueTags } from "../utils.js";

export function renderDownloadTagChips() {
  const box = $("tags-chips");
  box.textContent = "";
  box.hidden = state.downloadTags.length === 0;
  for (const tag of state.downloadTags) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "chip removable";
    chip.title = `Quitar ${tag}`;
    chip.append(textSpan(tag), textSpan("×", "chip-remove"));
    chip.addEventListener("click", () => {
      const key = tag.toLocaleLowerCase("es");
      state.downloadTags = state.downloadTags.filter(
        (item) => item.toLocaleLowerCase("es") !== key
      );
      renderDownloadTagChips();
    });
    box.append(chip);
  }
}

export function commitTagsInput() {
  const input = $("tags-input");
  const values = splitTags(input.value);
  if (values.length === 0) return;
  state.downloadTags = uniqueTags([...state.downloadTags, ...values]);
  input.value = "";
  renderDownloadTagChips();
}

export function toggleTagsSection(force) {
  const section = $("tags-section");
  const open = force === undefined ? section.hidden : Boolean(force);
  section.hidden = !open;
  $("tags-toggle").setAttribute("aria-expanded", String(open));
  $("tags-toggle-icon").textContent = open ? "−" : "+";
  $("tags-toggle-label").textContent = open
    ? "Ocultar etiquetas y género"
    : "Añadir etiquetas y género";
}
