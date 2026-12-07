/**
 * Presets de descarga y conversión: listado, guardado y borrado.
 */

import { api } from "../api.js";
import { state } from "../state.js";
import { $, toast } from "../ui.js";

export function renderPresets() {
  for (const kind of ["download", "convert"]) {
    const select = $(`${kind}-preset`);
    if (!select) continue;
    const current = select.value;
    select.textContent = "";
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "Sin preset";
    select.append(empty);
    for (const preset of state.presets[kind] || []) {
      const option = document.createElement("option");
      option.value = String(preset.id);
      option.textContent = preset.name;
      select.append(option);
    }
    if (current && [...select.options].some((option) => option.value === current)) {
      select.value = current;
    }
  }
}

export async function loadPresets() {
  try {
    const data = await api("/api/presets");
    const all = Array.isArray(data.presets) ? data.presets : [];
    state.presets.download = all.filter((preset) => preset.kind === "download");
    state.presets.convert = all.filter((preset) => preset.kind === "convert");
    renderPresets();
  } catch {
    // Los presets son opcionales: un servidor antiguo no debe romper la web.
  }
}

export function selectedPreset(kind) {
  const select = $(`${kind}-preset`);
  const id = select ? Number(select.value) : 0;
  if (!id) return null;
  return (state.presets[kind] || []).find((preset) => preset.id === id) || null;
}

export async function savePreset(kind, settings) {
  const current = selectedPreset(kind);
  const name = window.prompt(
    `Nombre del preset de ${kind === "download" ? "descarga" : "conversión"}:`,
    current ? current.name : ""
  );
  const clean = String(name || "").trim();
  if (!clean) return;
  try {
    await api("/api/presets", {
      method: "POST",
      body: { name: clean, kind, settings },
    });
    await loadPresets();
    const saved = (state.presets[kind] || []).find((preset) => preset.name === clean);
    if (saved) $(`${kind}-preset`).value = String(saved.id);
    toast("Preset guardado.", "success");
  } catch (error) {
    toast(error.message);
  }
}

export async function deleteSelectedPreset(kind) {
  const preset = selectedPreset(kind);
  if (!preset) {
    toast("Selecciona un preset para borrarlo.");
    return;
  }
  if (!window.confirm(`¿Borrar el preset «${preset.name}»?`)) return;
  try {
    await api(`/api/presets/${preset.id}`, { method: "DELETE" });
    await loadPresets();
    toast("Preset borrado.", "success");
  } catch (error) {
    toast(error.message);
  }
}
