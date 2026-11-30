const $ = (id) => document.getElementById(id);
const labels = {pending: "Pendiente", confirmed: "Confirmada", rejected: "Descartada"};
let token;
let selected = "";
let groups = [];
let rows = new Map();
let counts;
let profiles = [];
const profileKey = "codehunter.searchProfiles.v1";
const reasons = {
  example: "coincide con un ejemplo", format: "formato parecido al ejemplo",
  code_shape: "parece un código", description: "contiene palabras de la descripción",
  context: "contiene palabras de la descripción en la misma línea OCR",
};
let reviewing;
let pollTimer;
let activeUpload;
let hasClip;
const terminal = ["done", "failed", "cancelled"];

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw Error(body.error || "La petición falló.");
  return body;
}

function post(path, body) {
  return api(path, {method: "POST", headers: {
    "Content-Type": "application/json", "X-CodeHunter-Token": token,
  }, body: JSON.stringify(body)});
}

function upload(file, config) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    const {profile, ...options} = config;
    const data = new URLSearchParams({...options, name: file.name});
    request.open("POST", "/jobs/file?" + data);
    request.responseType = "json";
    request.setRequestHeader("X-CodeHunter-Token", token);
    if (profile) request.setRequestHeader("X-CodeHunter-Search-Profile", encodeURIComponent(JSON.stringify(profile)));
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) $("import-status").textContent =
        "Importando archivo · " + Math.round(100 * event.loaded / event.total) + " %";
    };
    request.onload = () => request.status === 202
      ? resolve(request.response) : reject(Error(request.response?.error || "La importación falló."));
    request.onerror = () => reject(Error("Se perdió la conexión con CodeHunter."));
    request.onabort = () => reject(Error("Importación cancelada."));
    activeUpload = request;
    $("cancel-upload").hidden = false;
    request.send(file);
  });
}

function fields() {
  const remote = $("source").value !== "file";
  $("url-fields").hidden = !remote;
  $("file-fields").hidden = remote;
  $("file").required = !remote;
  $("url").required = $("permission").required = remote;
  const pattern = $("kind").value === "pattern";
  $("pattern-field").hidden = !pattern;
  $("pattern").required = pattern;
  $("search-fields").hidden = $("kind").value !== "intelligent";
  const engine = $("engines").value;
  $("detail-field").hidden = engine === "paddle";
  $("level").disabled = engine === "paddle";
  $("workers").disabled = engine !== "vision";
}

async function listJobs(preferred) {
  const jobs = await api("/jobs");
  const select = $("jobs");
  select.replaceChildren();
  if (!jobs.length) select.append(new Option("Aún no hay análisis", ""));
  for (const job of jobs) select.append(new Option(job.name, job.id));
  if (preferred && jobs.some((job) => job.id === preferred)) select.value = preferred;
  setJob(select.value);
}

function setJob(id) {
  clearTimeout(pollTimer);
  selected = id;
  $("results").hidden = true;
  $("progress").hidden = true;
  $("cancel-job").hidden = true;
  $("analysis-status").textContent = "";
  $("filter").value = "";
  $("review-filter").value = "";
  if (id) poll(id);
}

function setProgress(value) {
  const progress = $("progress");
  progress.hidden = false;
  if (value == null) progress.removeAttribute("value");
  else progress.value = Math.min(100, Math.max(0, value));
}

async function poll(id) {
  const route = "/jobs/" + id;
  try {
    const job = await api(route);
    if (id !== selected) return;
    let summary = "";
    $("cancel-job").hidden = terminal.includes(job.state) || job.state === "importing";
    $("cancel-job").disabled = job.state === "cancelling";
    switch (job.state) {
      case "queued": summary = "Análisis en cola."; setProgress(null); break;
      case "importing": summary = "Importando vídeo."; setProgress(null); break;
      case "resolving": summary = "Buscando el vídeo con yt-dlp…"; setProgress(null); break;
      case "downloading":
        summary = "Descargando el vídeo autorizado";
        if (job.downloaded) summary += " · " + (job.downloaded / 1048576).toFixed(1) + " MiB";
        setProgress(job.download_total ? 100 * job.downloaded / job.download_total : null);
        break;
      case "streaming":
      case "analyzing":
        summary = (job.state === "streaming" ? "Analizando en streaming · " : "Analizando · ") + (job.analyzed || 0) + " fotogramas analizados · " +
          (job.found || 0) + " apariciones";
        setProgress(job.duration_ms ? Math.min(99, 100 * job.position_ms / job.duration_ms) : null);
        break;
      case "cancelling": summary = "Cancelando…"; setProgress(null); break;
      case "cancelled": summary = "Análisis cancelado."; $("progress").hidden = true; break;
      case "failed": summary = job.error; $("progress").hidden = true; break;
      case "done": {
        const result = await api(route + "/results");
        if (id !== selected) return;
        rows = new Map(result.detections.map((row) => [row.id, row]));
        counts = result.search;
        groups = counts.results;
        const ranked = job.config.kind === "intelligent";
        $("sort-field").hidden = $("relevance-explanation").hidden = !ranked;
        $("sort-results").value = ranked ? "relevance" : "timeline";
        hasClip = job.acquisition !== "stream";
        $("results").hidden = false;
        $("json-export").href = route + "/export.json";
        $("csv-export").href = route + "/export.csv";
        summary = "Análisis completado · " + result.analyzed + " / " + result.decoded +
          " fotogramas analizados";
        if (result.reused_frames) summary += " · " + result.reused_frames + " reutilizados";
        if (result.skipped_frames) summary += " · " + result.skipped_frames + " sin analizar";
        if (result.missing_pts) summary += " · " + result.missing_pts + " sin marca temporal";
        if (result.corrupt_frames) summary += " · " + result.corrupt_frames + " marcados como dañados por FFmpeg";
        if (result.metrics) {
          const m = result.metrics;
          summary += " · " + m.frames_per_second.toFixed(1) + " FPS · " +
            m.seconds.toFixed(1) + " s · RAM pico del proceso " + mib(m.process_peak_rss_bytes) +
            " · " + mib(m.evidence_bytes) + " de evidencia · " +
            mib(m.retained_source_bytes) + " de vídeo guardado";
        }
        setProgress(100);
        renderRows();
        break;
      }
    }
    $("analysis-status").textContent = summary;
    if (!terminal.includes(job.state)) pollTimer = setTimeout(() => poll(id), 450);
  } catch (error) {
    if (id === selected) {
      $("analysis-status").textContent = error.message;
      pollTimer = setTimeout(() => poll(id), 3000);
    }
  }
}

function timecode(ms) {
  if (ms == null) return "Sin marca temporal";
  const seconds = Math.floor(Math.abs(ms) / 1000);
  const hours = Math.floor(seconds / 3600);
  const pad = (value) => String(value).padStart(2, "0");
  return (ms < 0 ? "−" : "") + (hours ? pad(hours) + ":" : "") +
    pad(Math.floor(seconds / 60) % 60) + ":" + pad(seconds % 60) + "." +
    String(Math.abs(ms) % 1000).padStart(3, "0");
}

function mib(bytes) {
  return (bytes / 1048576).toFixed(2) + " MiB";
}

function percent(value) {
  return Math.round(100 * value) + " %";
}

function renderRows() {
  const query = $("filter").value.trim().toLocaleLowerCase();
  const status = $("review-filter").value;
  const ordered = $("sort-results").value === "timeline"
    ? [...groups].sort((a, b) => a.id - b.id) : groups;
  const items = [];
  for (const group of ordered) {
    const all = group.appearance_ids.map((id) => rows.get(id));
    const matches = all.filter((row) => (!status || row.status === status) &&
      [group.text, row.ocr_line, row.corrected_text].some((value) => value.toLocaleLowerCase().includes(query)));
    if (!matches.length) continue;
    const button = document.createElement("button");
    button.className = "detection";
    const text = document.createElement("strong");
    const first = matches[0];
    text.textContent = first.corrected_text ? first.corrected_text + " · OCR: " + group.text : group.text;
    const meta = document.createElement("span");
    const appearances = matches.length === all.length ? all.length : matches.length + " de " + all.length;
    const detail = [timecode(first.first_timestamp_ms),
      appearances + (all.length === 1 ? " aparición" : " apariciones"),
      group.frames + (group.frames === 1 ? " fotograma" : " fotogramas")];
    if (group.relevance != null) detail.push("Relevancia " + percent(group.relevance));
    const best = matches.reduce((confidence, row) => Math.max(confidence, row.confidence), 0);
    detail.push("Confianza OCR máx. " + percent(best));
    if (all.length === 1) detail.push(labels[first.status]);
    meta.textContent = detail.join(" · ");
    button.append(text, meta);
    button.addEventListener("click", () => openReview(group, matches));
    items.push(button);
  }
  if (!counts) return;
  const totals = [items.length + " de " + counts.unique_count + " resultados únicos",
    counts.appearance_count + " apariciones en total"];
  if (counts.hit_frames != null) totals.push(counts.hit_frames + " fotogramas con detecciones");
  $("results-count").textContent = totals.join(" · ");
  const fragment = document.createDocumentFragment();
  for (const item of items) fragment.append(item);
  $("detections").replaceChildren(fragment);
}

function clearClip() {
  const clip = $("clip");
  clip.pause();
  clip.removeAttribute("src");
  clip.load();
  clip.hidden = true;
}

function openReview(group, appearances) {
  reviewing = {group, job: selected};
  $("appearance-field").hidden = appearances.length < 2;
  const options = document.createDocumentFragment();
  for (const row of appearances) {
    options.append(new Option(timecode(row.first_timestamp_ms) + " · fotograma " + row.first_frame, row.id));
  }
  $("appearances").replaceChildren(options);
  showAppearance(appearances[0]);
  $("review").showModal();
}

function showAppearance(row) {
  reviewing.row = row;
  const {group, job} = reviewing;
  const base = "/jobs/" + job;
  $("review-title").textContent = group.text;
  const detail = [timecode(row.timestamp_ms), "confianza OCR " + percent(row.confidence),
    row.samples + " fotograma(s)", row.ocr_line];
  if (row.ocr_sources) {
    detail.push(row.ocr_sources.map((source) => source.engine + " " + percent(source.confidence)).join(", "));
  }
  if (group.relevance != null) {
    const why = group.reasons.map((reason) => reasons[reason] || reason).join(", ");
    detail.push("relevancia del resultado " + percent(group.relevance) + (why ? " (" + why + ")" : ""));
  }
  $("review-meta").textContent = detail.join(" · ");
  $("frame").src = $("full-frame").href = base + "/frames/" + row.image;
  $("decision").value = row.status;
  $("correction").value = row.corrected_text;
  $("review-status").textContent = "";
  clearClip();
  $("get-clip").hidden = !hasClip || row.timestamp_ms == null;
  $("get-clip").disabled = false;
}

function readProfile() {
  return {
    description: $("description").value.trim(),
    examples: [...new Set($("examples").value.split(/\r?\n/).map((text) => text.trim()).filter(Boolean))],
  };
}

function checkProfile(profile) {
  if (!profile.description && !profile.examples.length) {
    throw Error("Escribe una descripción o añade un ejemplo de búsqueda.");
  }
  if (profile.examples.length > 12 || profile.examples.some((text) => Array.from(text).length > 80)) {
    throw Error("Usa hasta 12 ejemplos de hasta 80 caracteres cada uno.");
  }
  return profile;
}

function renderProfiles(name = "") {
  $("search-profiles").replaceChildren(new Option("Seleccionar perfil", ""),
    ...profiles.map((entry) => new Option(entry.name, entry.name)));
  $("search-profiles").value = name;
  $("delete-profile").disabled = !$("search-profiles").value;
}

function storeProfiles(entries, selectedName, message) {
  localStorage.setItem(profileKey, JSON.stringify(entries));
  profiles = entries;
  renderProfiles(selectedName);
  $("profile-status").textContent = message;
}

$("search-profiles").addEventListener("change", () => {
  const entry = profiles.find((item) => item.name === $("search-profiles").value);
  $("delete-profile").disabled = !entry;
  if (!entry) return;
  $("profile-name").value = entry.name;
  $("description").value = entry.profile.description;
  $("examples").value = entry.profile.examples.join("\n");
  $("profile-status").textContent = "Perfil cargado.";
});

$("save-profile").addEventListener("click", () => {
  try {
    const name = $("profile-name").value.trim();
    if (!name) throw Error("Escribe un nombre para el perfil.");
    const entry = {name, profile: checkProfile(readProfile())};
    const existing = profiles.some((item) => item.name === name);
    if (!existing && profiles.length >= 30) throw Error("El navegador admite hasta 30 perfiles de CodeHunter.");
    const entries = existing ? profiles.map((item) => item.name === name ? entry : item) : [...profiles, entry];
    storeProfiles(entries, name, "Perfil guardado en este navegador.");
  } catch (error) {
    $("profile-status").textContent = error.message;
  }
});

$("delete-profile").addEventListener("click", () => {
  const name = $("search-profiles").value;
  if (!name) return;
  try {
    storeProfiles(profiles.filter((entry) => entry.name !== name), "", "Perfil eliminado.");
    if ($("profile-name").value === name) $("profile-name").value = "";
  } catch (error) {
    $("profile-status").textContent = error.message;
  }
});

$("reference").addEventListener("change", async () => {
  const input = $("reference");
  const file = input.files[0];
  const options = $("reference-examples");
  const status = $("profile-status");
  options.replaceChildren();
  if (!file) return;
  input.disabled = true;
  status.textContent = "Leyendo texto de la imagen…";
  try {
    if (file.size > 5 * 1024 ** 2) throw Error("Usa una imagen PNG o JPEG de hasta 5 MiB.");
    const query = new URLSearchParams({engines: $("engines").value});
    const result = await api("/search/reference?" + query, {
      method: "POST", headers: {"X-CodeHunter-Token": token}, body: file,
    });
    status.textContent = result.examples.length
      ? "Elige el texto que quieres añadir como ejemplo." : "El OCR no encontró texto para usar como ejemplo.";
    for (const text of result.examples) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = text;
      button.addEventListener("click", () => {
        const profile = readProfile();
        profile.examples = [...new Set([...profile.examples, text])];
        try {
          $("examples").value = checkProfile(profile).examples.join("\n");
          button.disabled = true;
        } catch (error) {
          status.textContent = error.message;
        }
      });
      options.append(button);
    }
  } catch (error) {
    status.textContent = error.message;
  } finally {
    input.value = "";
    input.disabled = false;
  }
});

$("source").addEventListener("change", fields);
$("url").addEventListener("input", () => { $("permission").checked = false; });
$("kind").addEventListener("change", fields);
$("engines").addEventListener("change", fields);
$("filter").addEventListener("input", renderRows);
$("review-filter").addEventListener("change", renderRows);
$("sort-results").addEventListener("change", renderRows);
$("appearances").addEventListener("change", () => showAppearance(rows.get(Number($("appearances").value))));
$("jobs").addEventListener("change", (event) => setJob(event.target.value));
$("close").addEventListener("click", () => $("review").close());
$("review").addEventListener("close", clearClip);
$("get-clip").addEventListener("click", () => {
  const {job, row} = reviewing;
  $("clip").src = "/jobs/" + job + "/clip/" + row.id;
  $("clip").hidden = false;
  $("get-clip").hidden = true;
});
$("cancel-upload").addEventListener("click", () => activeUpload?.abort());
$("cancel-job").addEventListener("click", async () => {
  const id = selected;
  $("cancel-job").disabled = true;
  try {
    const result = await post("/jobs/" + id + "/cancel", {});
    if (id === selected && result.state === "cancelling") $("analysis-status").textContent = "Cancelando…";
  } catch (error) {
    if (id === selected) {
      $("analysis-status").textContent = error.message;
      $("cancel-job").disabled = false;
    }
  }
});
$("clip").addEventListener("error", () => {
  if (!$("clip").hasAttribute("src")) return;
  $("review-status").textContent = "No se pudo cargar el fragmento.";
  $("get-clip").hidden = false;
});
$("review-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const {job, row} = reviewing;
  const changes = {status: $("decision").value, corrected_text: $("correction").value.trim()};
  $("save-review").disabled = true;
  try {
    await post("/jobs/" + job + "/review/" + row.id, changes);
    Object.assign(row, changes);
    if (job === selected) renderRows();
    if (reviewing.row === row) $("review-status").textContent = "Revisión guardada.";
  } catch (error) {
    if (reviewing.row === row) $("review-status").textContent = error.message;
  } finally {
    $("save-review").disabled = false;
  }
});

$("import").addEventListener("submit", async (event) => {
  event.preventDefault();
  const config = Object.fromEntries(["mode", "kind", "level", "confidence", "pattern", "engines"]
    .map((name) => [name, $(name).value]));
  config.confidence = Number(config.confidence) / 100;
  config.workers = $("workers").disabled ? "auto" : $("workers").value;
  config.detail = !$("detail-field").hidden && $("detail").checked;
  config.reuse_identical = $("reuse-identical").checked;
  $("start").disabled = true;
  $("import-status").textContent = "Preparando vídeo…";
  try {
    if (config.kind === "intelligent") config.profile = checkProfile(readProfile());
    const source = $("source").value;
    const result = source === "file"
      ? await upload($("file").files[0], config)
      : await post("/jobs/url", {...config, url: $("url").value, source_type: source,
        acquisition: $("acquisition").value, authorized: $("permission").checked});
    await listJobs(result.id);
    $("import-status").textContent = "";
  } catch (error) {
    $("import-status").textContent = error.message;
  } finally {
    activeUpload = null;
    $("cancel-upload").hidden = true;
    $("start").disabled = false;
  }
});

fields();
try {
  profiles = JSON.parse(localStorage.getItem(profileKey) || "[]");
} catch (error) {
  $("profile-status").textContent = "No se pudieron cargar los perfiles guardados.";
}
renderProfiles();
$("start").disabled = true;
(async () => {
  try {
    token = (await api("/session")).token;
    await listJobs();
    $("start").disabled = false;
  } catch (error) {
    $("import-status").textContent = error.message;
  }
})();
