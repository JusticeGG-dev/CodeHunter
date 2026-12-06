const $ = (id) => document.getElementById(id);
const labels = {pending: "Pendiente", confirmed: "Confirmada", rejected: "Descartada"};
let token;
let recommendedOCR = null;
let selected = "";
let groups = [];
let rows = new Map();
let counts;
let profiles = [];
const profileKey = "codehunter.searchProfiles.v1";
const preferencesKey = "codehunter.workspacePreferences.v1";
const defaultPreferences = {theme: "system", captions: false};
let preferences = {...defaultPreferences};
const reasons = {
  example: "coincide con un ejemplo", format: "formato parecido al ejemplo",
  code_shape: "parece un código", description: "contiene palabras de la descripción",
  context: "contiene palabras de la descripción en la misma línea OCR",
  negative_context: "la línea contiene una frase que baja la prioridad",
};
let subtitlePage = [];
let speechPage = [];
let visualPage = [];
let visualReference = null;
let relatedSubtitles = new Map();
let speechEngine;
let reviewing;
let pollTimer;
let activeUpload;
let hasClip;
let focused;
let pendingSeek;
let playbackOrigin = 0;
let jobsTimer;
let jobRequest = 0;
let liveRevision = "";
const cancellingJobs = new Set();
const terminal = ["done", "failed", "cancelled"];
const jobStates = {queued: "En cola", analyzing: "Analizando", streaming: "En streaming",
  downloading: "Descargando", resolving: "Resolviendo", importing: "Importando",
  pausing: "Guardando la pausa", paused: "En pausa",
  cancelling: "Cancelando", done: "Completado", failed: "Error", cancelled: "Cancelado"};
const resourceReasons = {manual: "Pausa manual", interrupted: "Trabajo interrumpido", shutdown: "Cierre de Workspace",
  telemetry_unavailable: "Medición no disponible", memory_pressure: "Presión de memoria elevada",
  available_memory: "Memoria disponible insuficiente", tree_rss: "Límite de memoria de CodeHunter",
  swap_growth: "Aumento del intercambio en disco"};
const engineDescriptions = {
  vision: "Usa el lector de texto incluido en macOS. El modo preciso dedica más tiempo a cada lectura.",
  paddle: "Usa PaddleOCR y requiere sus dependencias opcionales. Ejecuta el análisis en el equipo.",
  hybrid: "Combina las lecturas de Apple Vision y PaddleOCR. Puede encontrar más texto y requiere más procesamiento.",
};

function currentView() {
  const view = location.hash.slice(1);
  return ["home", "import", "analysis", "history", "queue", "live", "profiles", "engines-view", "lab", "settings", "integrations"].includes(view) ? view : "home";
}

function focusView() {
  const page = $(currentView());
  page.tabIndex = -1;
  page.focus();
}

function showView() {
  const view = currentView();
  for (const page of document.querySelectorAll("[data-view]")) page.hidden = page.id !== view;
  $("skip-navigation").href = "#" + view;
  for (const link of $("workspace-nav").querySelectorAll("a")) {
    if (link.hash === "#" + view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (view !== "analysis") {
    $("source-player").pause();
    $("review").close();
  }
  fields();
  refreshJobView();
}

async function loadLab() {
  const status = $("lab-status");
  try {
    const reports = await api("/benchmarks");
    const number = new Intl.NumberFormat("es", {maximumFractionDigits: 2});
    const metric = (value, units) => value == null ? "Sin medir" : number.format(value) + units;
    const percent = (value) => metric(value == null ? null : value * 100, " %");
    const fps = (value) => metric(value, " FPS");
    const element = (tag, content, css) => {
      const node = document.createElement(tag);
      if (content != null) node.textContent = content;
      if (css) node.className = css;
      return node;
    };
    function comparison(runs, scope) {
      const comparable = runs.filter((run) => run.scope === scope);
      if (comparable.length < 2) return null;
      const label = scope === "single" ? "Comparar trabajos individuales" : "Comparar mediciones agregadas";
      const disclosure = element("details", null, "benchmark-comparison");
      const scroll = element("div", null, "benchmark-scroll");
      scroll.tabIndex = 0;
      scroll.setAttribute("role", "region");
      scroll.setAttribute("aria-label", label);
      const table = element("table");
      const headers = table.createTHead().insertRow();
      for (const label of ["Configuración", "FPS completos", "Precisión", "Recall", "Pico de RAM", "Primera detección"]) {
        const heading = element("th", label);
        heading.scope = "col";
        headers.append(heading);
      }
      const body = table.createTBody();
      for (const run of comparable) {
        const row = body.insertRow();
        const heading = element("th", run.configuration + (run.experimental ? " · Experimental" : ""));
        heading.scope = "row";
        row.append(heading);
        for (const value of [
          fps(run.end_to_end_fps), percent(run.accuracy?.precision), percent(run.accuracy?.recall),
          metric(run.rss_bytes == null ? null : run.rss_bytes / 1048576, " MiB"),
          metric(run.first_detection_seconds, " s"),
        ]) row.append(element("td", value));
      }
      scroll.append(table);
      disclosure.append(element("summary", label), scroll);
      return disclosure;
    }

    for (const report of reports) {
      const block = element("article", null, "benchmark-report");
      const digest = element("p", null, "hint benchmark-hash");
      digest.append("SHA-256 del corpus ", element("code", report.input_sha256));
      const runs = element("div", null, "benchmark-runs");
      block.append(element("h3", report.corpus), element("p", report.platform, "hint"), digest);
      for (const scope of ["single", "aggregate"]) {
        const table = comparison(report.runs, scope);
        if (table) block.append(table);
      }
      block.append(runs);
      for (const run of report.runs) {
        const card = element("div", null, "benchmark-run");
        const details = element("dl", null, "workspace-details");
        const fields = [
          ["Alcance", run.scope === "aggregate" ? "Agregado · varios trabajos" : "Individual · un trabajo"],
          ["Duración medida", metric(run.run_seconds, " s")],
          ["Vídeo original", fps(run.source_fps)],
          ["Fotogramas analizados", run.analyzed + " de " + run.original_frames],
          ["Procesamiento completo", fps(run.end_to_end_fps)],
          ["Adquisición", fps(run.acquisition_fps)],
          ["Decodificación", fps(run.decode_fps)],
          ["Decodificación y RGB", fps(run.decode_rgb_fps)],
          ["OCR por tiempo de llamada", fps(run.ocr_call_fps)],
          ["Hasta la primera detección", metric(run.first_detection_seconds, " s")],
          ["Tiempo de CPU", metric(run.cpu_seconds, " s")],
          ["Pico de RAM (proceso)", metric(run.rss_bytes == null ? null : run.rss_bytes / 1048576, " MiB")],
          ["Uso de GPU", metric(run.gpu_percent, " %")],
        ];
        for (const [label, value, units] of [
          ["Duración del vídeo", run.source_duration_seconds, " s"], ["Repeticiones", run.repeat_count, ""],
          ["Conversión RGB", run.rgb_seconds, " s"], ["Registro de evidencias", run.evidence_seconds, " s"],
          ["Fotogramas verificados", run.verification_frames, ""],
          ["Verificaciones sin lectura inicial", run.empty_fast_verified, ""],
        ]) {
          if (value != null) fields.push([label, metric(value, units)]);
        }
        if (run.ocr_frames != null) fields.push(
          ["Fotogramas con OCR", number.format(run.ocr_frames)],
          ["Fotogramas reutilizados sin OCR", number.format(run.reused_frames)],
          ["OCR real por tiempo total", fps(run.ocr_wall_fps)],
        );
        if (run.accuracy) fields.push(
          ["Precisión", percent(run.accuracy.precision)],
          ["Recall", percent(run.accuracy.recall)],
          ["Aciertos · falsos positivos · pérdidas", [run.accuracy.tp, run.accuracy.fp, run.accuracy.fn].join(" · ")],
        );
        for (const [label, value] of fields) details.append(element("dt", label), element("dd", value));
        card.append(element("h4", run.configuration + (run.experimental ? " · Experimental" : "")), details);
        runs.append(card);
      }
      $("lab-reports").append(block);
    }
    status.textContent = reports.length ? "" : "Sin informes. Inicia Workspace con --benchmark-report para cargar un JSON local.";
  } catch (error) {
    status.textContent = error.message;
  }
}

async function refreshJobView() {
  clearTimeout(jobsTimer);
  const view = currentView();
  if (!token || !["home", "history", "queue", "live", "settings"].includes(view)) return;
  try {
    if (view === "live") await listLive();
    else if (view === "settings") await loadResources();
    else if (view === "queue") await Promise.all([listJobs(), loadResources()]);
    else await listJobs();
  } catch (error) {
    $(view === "settings" ? "settings-status" : view + "-state").textContent = error.message;
  } finally {
    if (currentView() === view) {
      clearTimeout(jobsTimer);
      jobsTimer = setTimeout(refreshJobView, 2500);
    }
  }
}

async function loadResources() {
  const {current, limits, profile, admission_blocked, reduced_preparation, tree_peak_rss_bytes} = await api("/resources");
  const number = new Intl.NumberFormat("es", {maximumFractionDigits: 1});
  const memory = (bytes) => bytes == null ? "Sin medición" : number.format(Math.round(bytes / 1048576)) + " MiB";
  const pct = (value) => value == null ? "Sin medición" : number.format(value) + " %";
  const profileName = {eco: "Eco", balanced: "Balanced", performance: "Performance",
    custom: "Custom", default: "Predeterminado"};
  const fields = [["Perfil de recursos", profileName[profile] || profile],
    ["Memoria residente de CodeHunter y sus procesos", memory(current?.tree_rss_bytes)],
    ["Pico residente de CodeHunter", memory(tree_peak_rss_bytes)],
    ["Memoria disponible en el equipo", memory(current?.ram_available_bytes)],
    ["Intercambio del sistema", memory(current?.swap_used_bytes)],
    ["CPU del equipo", pct(current?.cpu_percent)],
    ["CPU de CodeHunter (100 % por núcleo)", pct(current?.tree_cpu_percent)],
    ["GPU del equipo", pct(current?.gpu_percent)],
    ["Temperatura CPU", current?.temperature_c == null ? "Sin medición" : number.format(current.temperature_c) + " °C"]];
  if (limits) fields.push(["Límite residente", memory(limits.max_rss_mib * 1048576)]);
  const state = admission_blocked ? resourceReasons[admission_blocked] :
    reduced_preparation ? "Preparación reducida para liberar memoria" :
    current ? "Memoria dentro del presupuesto" : "Medición no disponible";
  fields.push(["Estado de recursos", state]);
  for (const list of document.querySelectorAll("[data-resource-snapshot]")) {
    const entries = fields.flatMap(([label, value]) => {
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = label;
      detail.textContent = value;
      return [term, detail];
    });
    list.replaceChildren(...entries);
  }
}

async function listLive() {
  const sources = await api("/live");
  const states = {waiting: "En espera del primer lote", observed: "Con lotes registrados",
    closed: "Finalizado", unavailable: "Registro no disponible"};
  $("live-state").textContent = sources.length ? "" : "Aún no hay monitores HLS configurados.";
  const revision = JSON.stringify(sources.map(({id, state, next_sequence, last_event}) =>
    [id, state, next_sequence, last_event?.event_id, last_event?.time]));
  if (revision === liveRevision) return;
  liveRevision = revision;
  const list = $("live-list");
  const expanded = new Set(Array.from(list.querySelectorAll("details[open]"), (details) => details.parentElement.dataset.source));
  list.replaceChildren(...sources.map((source) => {
    const row = document.createElement("li");
    row.dataset.source = source.id;
    const label = document.createElement("strong");
    label.textContent = source.id;
    const status = document.createElement("span");
    const event = source.last_event;
    const details = [states[source.state]];
    if (event) details.push(event.decoded_frames + " fotogramas en el último lote",
      "Último lote " + new Date(event.time * 1000).toLocaleTimeString("es"));
    if (source.next_sequence != null) details.push("Próximo segmento " + source.next_sequence);
    status.textContent = details.join(" · ");
    row.append(label, status);
    if (event?.multitrack) {
      const observations = document.createElement("details");
      observations.className = "live-observations";
      observations.open = expanded.has(source.id);
      const summary = document.createElement("summary");
      summary.textContent = "Pistas del último lote";
      const tracks = document.createElement("p");
      const kinds = {video: "Vídeo", audio: "Audio", subtitle: "Subtítulos"};
      tracks.textContent = event.multitrack.tracks.map((track) => {
        const units = track.type === "audio" ? track.samples_per_channel || 0 : track.units;
        const labels = {video: "fotogramas", audio: "muestras por canal", subtitle: "entradas"};
        return kinds[track.type] + " · " + (track.decoded ? units.toLocaleString("es") + " " + labels[track.type] : "Pista sin decodificar");
      }).join(" / ");
      observations.append(summary, tracks);
      if (event.epoch_transition) {
        const transition = document.createElement("p");
        transition.textContent = "Cambio de época " + event.epoch_transition.from + " → " +
          event.epoch_transition.to + " · " + event.epoch_transition.utc;
        observations.append(transition);
      }
      if (event.rendition_cursors) {
        const cursors = document.createElement("p");
        const names = {video: "Vídeo", audio: "Audio", subtitles: "WebVTT"};
        cursors.textContent = "Próximos segmentos por pista · " + Object.entries(names)
          .filter(([kind]) => event.rendition_cursors[kind] != null)
          .map(([kind, name]) => name + " " + event.rendition_cursors[kind]).join(" / ");
        observations.append(cursors);
      }
      for (const cue of event.multitrack.subtitles) {
        const entry = document.createElement("p");
        entry.textContent = cue.text;
        observations.append(entry);
      }
      if (event.recognition) {
        const {ocr, speech} = event.recognition;
        const recognition = document.createElement("p");
        const counts = [];
        if (ocr) counts.push(ocr.frames + " fotogramas con OCR");
        if (speech) counts.push(speech.windows + " ventanas de voz");
        recognition.textContent = "Reconocimiento experimental · " + counts.join(" / ");
        observations.append(recognition);
        const text = [...new Set((ocr?.observations || []).map((item) => item.text))].slice(0, 8);
        const voice = (speech?.observations || []).slice(0, 8);
        for (const candidate of text) {
          const entry = document.createElement("p");
          entry.textContent = "OCR · " + candidate;
          observations.append(entry);
        }
        for (const candidate of voice) {
          const entry = document.createElement("p");
          entry.textContent = "Voz · " + candidate.text +
            (candidate.timing === "outside_audio" ? " · Marca fuera del audio" : " · Marca estimada");
          observations.append(entry);
        }
      }
      row.append(observations);
    }
    return row;
  }));
}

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
  $("search-settings").hidden = $("kind").value !== "intelligent";
  const profile = readProfile();
  const examples = profile.examples.length;
  $("search-summary").textContent = [profile.description,
    examples ? examples + (examples === 1 ? " ejemplo de texto" : " ejemplos de texto") : ""
  ].filter(Boolean).join(" · ") || "Añade una descripción o ejemplos para la búsqueda inteligente.";
  const choice = $("engines").value;
  const engine = choice === "auto" ? recommendedOCR : choice;
  const engineName = $("engines").selectedOptions[0].textContent;
  $("engine-description").textContent = engineDescriptions[engine] ||
    "Instala un motor OCR para analizar vídeo. En Linux y Windows, instala el extra PaddleOCR.";
  $("home-engine").textContent = engineName;
  $("import-engine").textContent = engineName;
  $("detail-field").hidden = engine === "paddle";
  $("level").disabled = engine === "paddle";
  $("workers").disabled = engine !== "vision";
  const streaming = remote && $("acquisition").value === "stream";
  $("auxiliary-tracks").disabled = streaming;
  $("visual-settings").hidden = streaming;
  $("visual-mode").disabled = streaming;
}

async function listJobs(preferred) {
  const request = ++jobRequest;
  const jobs = await api("/jobs");
  if (request !== jobRequest && !preferred) return;
  const select = $("jobs");
  select.replaceChildren();
  if (!jobs.length) select.append(new Option("Aún no hay análisis", ""));
  for (const job of jobs) {
    select.append(new Option(job.name + " · " + (jobStates[job.state] || job.state), job.id));
  }
  const wanted = preferred || selected;
  if (wanted && jobs.some((job) => job.id === wanted)) select.value = wanted;
  if (selected !== select.value) setJob(select.value);
  const history = jobs.filter((job) => terminal.includes(job.state));
  const active = jobs.filter((job) => !terminal.includes(job.state));
  $("home-active").textContent = active.length === 1 ? "1 trabajo activo o en espera" : active.length + " trabajos activos o en espera";
  $("home-completed").textContent = history.length === 1 ? "1 trabajo terminado" : history.length + " trabajos terminados";
  renderJobList("home", jobs.slice(0, 5), "Aún no hay análisis.");
  renderJobList("history", history, "Aún no hay análisis terminados.");
  renderJobList("queue", active.reverse(), "No hay trabajos en cola ni en curso.");
}

function renderJobList(view, jobs, empty) {
  const list = $(view + "-list");
  const notice = $(view + "-state");
  const message = jobs.length ? "" : empty;
  if (notice.textContent !== message) notice.textContent = message;
  const previous = new Map(Array.from(list.children, (row) => [row.dataset.job, row]));
  jobs.forEach((job, index) => {
    let row = previous.get(job.id);
    if (!row) {
      row = document.createElement("li");
      row.dataset.job = job.id;
      const open = document.createElement("button");
      open.type = "button";
      open.className = "open-job";
      open.addEventListener("click", () => {
        $("jobs").value = row.dataset.job;
        if (selected !== row.dataset.job) setJob(row.dataset.job);
        location.hash = "analysis";
      });
      const status = document.createElement("span");
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.textContent = "Cancelar";
      cancel.addEventListener("click", () => cancelQueuedJob(row.dataset.job, cancel));
      const actions = document.createElement("div");
      actions.className = "job-actions";
      const pause = document.createElement("button");
      pause.type = "button";
      pause.addEventListener("click", () => changeJobPause(row.dataset.job, pause));
      const archived = document.createElement("a");
      archived.textContent = "Evidencia guardada";
      actions.append(pause, cancel, archived);
      row.append(open, status, actions);
    }
    previous.delete(job.id);
    const [open, status, actions] = row.children;
    const [pause, cancel, archived] = actions.children;
    open.textContent = job.name;
    const scanned = job.analyzed ? " · " + job.analyzed + " fotogramas analizados" : "";
    const reason = job.state === "paused" && job.pause_reason ? " · " + resourceReasons[job.pause_reason] : "";
    status.textContent = (jobStates[job.state] || job.state) + (view === "queue" ? scanned + reason : "");
    cancel.hidden = view !== "queue" || job.state === "importing";
    cancel.disabled = job.state === "cancelling" || cancellingJobs.has(job.id);
    cancel.setAttribute("aria-label", "Cancelar " + job.name);
    pause.hidden = view !== "queue" || !(job.can_pause || (job.state === "paused" && job.resumable));
    pause.dataset.action = job.state === "paused" ? "resume" : "pause";
    pause.textContent = job.state === "paused" ? "Reanudar" : "Pausar";
    pause.setAttribute("aria-label", pause.textContent + " " + job.name);
    const retained = job.paused_evidence?.filter((item) => item.has_manifest).at(-1);
    archived.hidden = !retained || view !== "queue";
    if (retained) archived.href = "/jobs/" + job.id + "/paused-evidence/" + retained.id + "/partial.json";
    actions.hidden = pause.hidden && cancel.hidden && archived.hidden;
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
  });
  for (const row of previous.values()) row.remove();
}

async function changeJobPause(id, button) {
  const action = button.dataset.action;
  button.disabled = true;
  try {
    await post("/jobs/" + id + "/" + action, {});
    $("queue-feedback").textContent = action === "pause" ? "Pausa solicitada. Se conservará la evidencia escrita."
      : "Trabajo en cola. El vídeo se analizará desde el principio conservando la evidencia anterior.";
    await listJobs();
  } catch (error) {
    $("queue-feedback").textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function cancelQueuedJob(id, button) {
  cancellingJobs.add(id);
  button.disabled = true;
  $("queue-feedback").textContent = "";
  try {
    const result = await post("/jobs/" + id + "/cancel", {});
    if (result.state === "cancelled") $("queue-feedback").textContent = "Trabajo cancelado. Puedes verlo en el historial.";
    else if (result.state === "cancelling") $("queue-feedback").textContent = "Cancelación solicitada.";
    await listJobs();
  } catch (error) {
    $("queue-feedback").textContent = error.message;
    button.disabled = false;
  } finally {
    cancellingJobs.delete(id);
  }
}

function setJob(id) {
  clearTimeout(pollTimer);
  selected = id;
  focused = pendingSeek = null;
  playbackOrigin = 0;
  const player = $("source-player");
  player.pause();
  player.removeAttribute("src");
  player.replaceChildren();
  player.load();
  player.hidden = true;
  $("selected-evidence").hidden = true;
  $("timeline").replaceChildren();
  $("results").hidden = true;
  $("track-results").hidden = true;
  $("visual-results").hidden = true;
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
        summary = job.observing_visual ? "Ejecutando la prueba visual experimental…" :
          job.observing_tracks ? "Examinando audio y subtítulos…" :
          (job.state === "streaming" ? "Analizando en streaming · " : "Analizando · ") + (job.analyzed || 0) + " fotogramas analizados · " +
          (job.found || 0) + " apariciones";
        setProgress(job.duration_ms ? Math.min(99, 100 * job.position_ms / job.duration_ms) : null);
        break;
      case "cancelling": summary = "Cancelando…"; setProgress(null); break;
      case "pausing": summary = "Guardando evidencias de la pausa…"; setProgress(null); break;
      case "paused": summary = "Análisis en pausa · " + (resourceReasons[job.pause_reason] || "Trabajo guardado"); setProgress(null); break;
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
        showWorkspace(job, result, route);
        showTracks(result.multimodal);
        showVisual(result.visual, route);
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

function showTracks(observations = {}) {
  const {audio, subtitles, speech} = observations;
  const issues = {absent: "El vídeo no contiene una pista compatible.",
    unavailable: "Disponible con un archivo o una descarga completa."};
  $("track-results").hidden = !audio && !subtitles && !speech;
  $("track-results").open = false;
  $("audio-result").hidden = !audio;
  if (audio) $("audio-result").textContent = "Audio · " + (audio.state === "done"
    ? audio.sample_rates.join(", ") + " Hz · " + audio.samples_per_channel.toLocaleString("es") + " muestras por canal"
    : issues[audio.state] || audio.error);
  $("subtitle-status").hidden = !subtitles;
  if (subtitles) $("subtitle-status").textContent = "Subtítulos · " + (subtitles.state === "done"
    ? subtitles.cues.length + " entradas" + (subtitles.contextual === false ? " · El cruce con OCR excede el límite del trabajo." : "")
    : issues[subtitles.state] || subtitles.error);
  subtitlePage = subtitles?.cues || [];
  relatedSubtitles = new Map((subtitles?.related || []).map((item) => [item.detection_id, item]));
  $("subtitle-list").replaceChildren();
  appendSubtitles();
  $("speech-status").hidden = !speech;
  $("speech-list").replaceChildren();
  speechPage = speech?.segments || [];
  if (speech) $("speech-status").textContent = "Voz · " + (speech.state === "done"
    ? speech.engine + " · " + speechPage.length + " segmentos · marcas estimadas" +
      (speech.windows == null ? " · Primeros 30 s" : speech.coverage_limited ? " · Primera hora" : "") +
      (speech.link_limit_reached ? " · Se alcanzó el límite de vínculos." : "")
    : speech.error || issues[speech.state]);
  appendSpeech();
}

function appendSpeech() {
  const list = $("speech-list");
  for (const segment of speechPage.slice(list.children.length, list.children.length + 50)) {
    const links = [];
    if (segment.detection_ids?.length) links.push(segment.detection_ids.length + " apariciones OCR coincidentes");
    if (segment.subtitle_indices?.length) links.push(segment.subtitle_indices.length + " subtítulos coincidentes");
    if (segment.relevance != null) links.push("Relevancia " + percent(segment.relevance));
    if (segment.timing === "clamped") links.push("Intervalo ajustado al audio disponible");
    const text = [timecode(segment.start_ms), segment.text, ...links].join(" · ");
    appendTimedItem(list, text, segment.start_ms);
  }
  $("more-speech").hidden = list.children.length === speechPage.length;
}

function appendSubtitles() {
  const list = $("subtitle-list");
  for (const cue of subtitlePage.slice(list.children.length, list.children.length + 50)) {
    const text = timecode(cue.start_ms) + " · " + cue.text +
      (cue.relevance == null ? "" : " · Relevancia " + percent(cue.relevance));
    appendTimedItem(list, text, cue.start_ms);
  }
  $("more-subtitles").hidden = list.children.length === subtitlePage.length;
}

function showVisual(report, route) {
  const panel = $("visual-results");
  panel.hidden = !report;
  panel.open = false;
  $("visual-list").replaceChildren();
  visualPage = (report?.observations || []).map((row) => ({
    ...row, href: route + "/visual/frames/" + row.image,
  }));
  if (report) {
    const mode = report.engine === "image-reference" ? "Similitud del fotograma" : "Detección de objetos";
    $("visual-result-status").textContent = report.state === "failed" ? report.error :
      mode + " · " + report.frames_analyzed + " fotogramas examinados" +
      (report.coverage_limited ? " · Se muestran los primeros 300 fotogramas analizados." : "");
  }
  appendVisual();
}

function appendVisual() {
  const list = $("visual-list");
  for (const row of visualPage.slice(list.children.length, list.children.length + 20)) {
    const objects = row.objects.map((item) =>
      (item.label === "image reference" ? "Similitud" : item.label) + " " + percent(item.score));
    appendTimedItem(list, [timecode(row.timestamp_ms), ...objects].join(" · "), row.timestamp_ms);
    const evidence = document.createElement("a");
    evidence.href = row.href;
    evidence.target = "_blank";
    evidence.rel = "noopener";
    evidence.textContent = "Fotograma original";
    list.lastElementChild.append(" · ", evidence);
  }
  $("more-visual").hidden = list.children.length === visualPage.length;
}

$("more-visual").addEventListener("click", appendVisual);

function appendTimedItem(list, text, timestamp) {
  const item = document.createElement("li");
  if (timestamp == null || !hasClip) item.textContent = text;
  else {
    const position = document.createElement("button");
    position.type = "button";
    position.textContent = text;
    position.addEventListener("click", () => seekAppearance(timestamp));
    item.append(position);
  }
  list.append(item);
}

function showWorkspace(job, result, route) {
  $("workspace-title").textContent = job.name;
  $("source-player").hidden = !hasClip;
  $("player-state").hidden = hasClip;
  $("player-state").textContent = "Este análisis conserva las evidencias del streaming.";
  if (hasClip) {
    const player = $("source-player");
    const [numerator, denominator = "1"] = (result.timeline_origin || "0").split("/");
    const origin = Number(numerator) / Number(denominator);
    playbackOrigin = Number.isFinite(origin) ? origin : 0;
    player.replaceChildren(...(result.playback_caption_tracks || []).map(({stream_index: index, language}, position) => {
      const track = document.createElement("track");
      track.kind = "subtitles";
      track.src = route + "/captions/" + index + ".vtt";
      track.label = language && language !== "und" ? language : "Pista " + (position + 1);
      track.srclang = language || "und";
      track.default = preferences.captions && position === 0;
      return track;
    }));
    player.src = route + "/video";
  }

  const duration = Math.max(result.duration_ms || 0, (result.last_ms || 0) + 1);
  const marks = new Map();
  for (const group of groups) {
    for (const id of group.appearance_ids) {
      const row = rows.get(id);
      if (row.timestamp_ms == null || row.timestamp_ms < 0) continue;
      const position = Math.min(row.timestamp_ms / duration, 1);
      const bucket = Math.min(98, Math.floor(position * 100));
      const mark = marks.get(bucket);
      if (mark) mark.count += 1;
      else marks.set(bucket, {group, row, count: 1});
    }
  }
  const timeline = $("timeline");
  timeline.replaceChildren();
  for (const [bucket, mark] of [...marks].sort((a, b) => a[0] - b[0])) {
    const button = document.createElement("button");
    button.className = "timeline-marker";
    button.type = "button";
    button.dataset.appearance = mark.row.id;
    button.style.left = bucket + 1 + "%";
    button.title = timecode(mark.row.timestamp_ms) + " · " + mark.group.text +
      (mark.count > 1 ? " · " + mark.count + " apariciones" : "");
    button.setAttribute("aria-label", button.title);
    button.addEventListener("click", () => focusAppearance(mark.group,
      mark.group.appearance_ids.map((id) => rows.get(id)), mark.row));
    timeline.append(button);
  }
  timeline.hidden = !marks.size;
}

function seekAppearance(timestamp) {
  const player = $("source-player");
  if (timestamp == null || !player.hasAttribute("src") || player.hidden) return;
  if (!player.readyState) {
    pendingSeek = timestamp;
    return;
  }
  pendingSeek = null;
  const target = Math.max(0, playbackOrigin + timestamp / 1000);
  player.currentTime = Number.isFinite(player.duration) ? Math.min(player.duration, target) : target;
}

function relevanceLabel(group, row) {
  const appearance = counts?.appearance_relevance?.[row.id];
  const score = appearance?.score ?? group.relevance;
  if (score == null) return "";
  const why = (appearance?.reasons ?? group.reasons).map((reason) => reasons[reason] || reason).join(", ");
  const label = appearance ? "Relevancia de esta aparición " : "Relevancia del resultado ";
  return label + percent(score) + (why ? " · " + why : "");
}

function appearanceLabel(row, first = false) {
  const offset = first ? row.first_timestamp_ms : row.timestamp_ms;
  const frame = first ? row.first_frame : row.frame;
  const negative = counts?.appearance_relevance?.[row.id]?.reasons.includes("negative_context");
  return timecode(offset) + " · fotograma " + frame + (negative ? " · contexto negativo" : "");
}

function focusAppearance(group, appearances, row) {
  focused = {group, appearances, row};
  $("selected-evidence").hidden = false;
  $("preview-link").href = $("preview-frame").src = "/jobs/" + selected + "/frames/" + row.image;
  $("preview-title").textContent = row.corrected_text || group.text;
  const detail = [timecode(row.timestamp_ms), "Confianza de lectura " + percent(row.confidence)];
  const relevance = relevanceLabel(group, row);
  if (relevance) detail.push(relevance);
  const context = relatedSubtitles.get(row.id);
  if (context) detail.push("Contexto del subtítulo en este fotograma · " + subtitlePage[context.cue_index].text +
    " · Relevancia con el contexto " + percent(context.relevance));
  $("preview-meta").textContent = detail.join(" · ");
  const choices = $("preview-appearances");
  $("preview-appearance-field").hidden = appearances.length < 2;
  if (choices.options.length !== appearances.length ||
      appearances.some((item, index) => choices.options[index].value !== String(item.id) ||
        choices.options[index].text !== appearanceLabel(item))) {
    choices.replaceChildren(...appearances.map((item) => new Option(appearanceLabel(item), item.id)));
  }
  choices.value = String(row.id);
  for (const marker of $("timeline").children) {
    if (marker.dataset.appearance === String(row.id)) marker.setAttribute("aria-current", "true");
    else marker.removeAttribute("aria-current");
  }
  seekAppearance(row.timestamp_ms);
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
    button.addEventListener("click", () => {
      const scores = counts?.appearance_relevance;
      const bestMatch = scores && $("sort-results").value === "relevance"
        ? matches.reduce((best, row) => (scores[row.id]?.score ?? 0) > (scores[best.id]?.score ?? 0) ? row : best)
        : first;
      focusAppearance(group, matches, bestMatch);
      if (matchMedia("(max-width: 53rem)").matches) {
        $("selected-evidence").scrollIntoView({block: "nearest"});
        $("preview-review").focus({preventScroll: true});
      }
    });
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

function openReview(group, appearances, initial = appearances[0]) {
  reviewing = {group, job: selected};
  $("appearance-field").hidden = appearances.length < 2;
  const options = document.createDocumentFragment();
  for (const row of appearances) {
    options.append(new Option(appearanceLabel(row, true), row.id));
  }
  $("appearances").replaceChildren(options);
  $("appearances").value = String(initial.id);
  showAppearance(initial);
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
  const relevance = relevanceLabel(group, row);
  if (relevance) detail.push(relevance);
  $("review-meta").textContent = detail.join(" · ");
  $("frame").src = $("full-frame").href = base + "/frames/" + row.image;
  $("decision").value = row.status;
  $("correction").value = row.corrected_text;
  $("review-status").textContent = "";
  clearClip();
  $("get-clip").hidden = !hasClip || row.timestamp_ms == null;
  $("get-clip").disabled = false;
}

$("use-visual-reference").addEventListener("click", () => {
  visualReference = reviewing.job + "/frames/" + reviewing.row.image;
  $("visual-reference-mode").disabled = false;
  $("visual-mode").value = "reference";
  $("visual-reference-status").textContent = "Referencia seleccionada · " + timecode(reviewing.row.timestamp_ms);
  $("review").close();
  location.hash = "import";
});

function profileLines(id) {
  return [...new Set($(id).value.split(/\r?\n/).map((text) => text.trim()).filter(Boolean))];
}

function readProfile() {
  const profile = {description: $("description").value.trim(), examples: profileLines("examples")};
  const negative = profileLines("negative-context");
  if (negative.length) profile.negative_context = negative;
  return profile;
}

function checkProfile(profile) {
  if (!profile.description && !profile.examples.length) {
    throw Error("Escribe una descripción o añade un ejemplo de búsqueda.");
  }
  if (profile.examples.length > 12 || profile.examples.some((text) => Array.from(text).length > 80)) {
    throw Error("Usa hasta 12 ejemplos de hasta 80 caracteres cada uno.");
  }
  const negative = profile.negative_context || [];
  if (negative.length > 8 || negative.some((text) => Array.from(text).length > 64)) {
    throw Error("Usa hasta 8 frases de contexto negativo de hasta 64 caracteres.");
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
  $("negative-context").value = (entry.profile.negative_context || []).join("\n");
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
$("acquisition").addEventListener("change", fields);
$("more-subtitles").addEventListener("click", appendSubtitles);
$("more-speech").addEventListener("click", appendSpeech);
$("url").addEventListener("input", () => { $("permission").checked = false; });
$("kind").addEventListener("change", fields);
$("engines").addEventListener("change", fields);
$("use-profile").addEventListener("click", () => {
  try {
    checkProfile(readProfile());
    $("kind").value = "intelligent";
    location.hash = "import";
  } catch (error) {
    $("profile-status").textContent = error.message;
  }
});
$("filter").addEventListener("input", renderRows);
$("review-filter").addEventListener("change", renderRows);
$("sort-results").addEventListener("change", renderRows);
$("source-player").addEventListener("loadedmetadata", () => seekAppearance(pendingSeek));
$("source-player").addEventListener("error", () => {
  if (!$("source-player").hasAttribute("src")) return;
  $("source-player").hidden = true;
  $("player-state").hidden = false;
  $("player-state").textContent = "El navegador no pudo reproducir la fuente. Las evidencias siguen disponibles.";
});
$("preview-appearances").addEventListener("change", (event) => {
  focusAppearance(focused.group, focused.appearances, rows.get(Number(event.target.value)));
});
$("preview-review").addEventListener("click", () => {
  $("source-player").pause();
  openReview(focused.group, focused.appearances, focused.row);
});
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
    if (job === selected) {
      renderRows();
      if (focused?.row === row) $("preview-title").textContent = row.corrected_text || focused.group.text;
    }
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
  config.reuse_cache_mib = Number($("reuse-cache-mib").value);
  if (!$("auxiliary-tracks").disabled) {
    const options = [["read-audio", "audio"], ["read-subtitles", "subtitles"]];
    if (speechEngine) options.push(["read-speech", "speech"]);
    config.modalities = options
      .filter(([id]) => $(id).checked).map(([, modality]) => modality).join(",");
  }
  if (!$("visual-mode").disabled && $("visual-mode").value) {
    config.visual_mode = $("visual-mode").value;
    if (config.visual_mode === "reference") config.visual_reference = visualReference;
  }
  $("start").disabled = true;
  $("import-status").textContent = "Preparando vídeo…";
  try {
    if (!$("confidence").validity.valid) throw Error("En Motores, elige una confianza mínima entre 0 y 100.");
    if (!$("reuse-cache-mib").validity.valid) throw Error("En Motores, elige una caché entre 0 y 256 MiB.");
    if (config.kind === "intelligent") config.profile = checkProfile(readProfile());
    const source = $("source").value;
    const result = source === "file"
      ? await upload($("file").files[0], config)
      : await post("/jobs/url", {...config, url: $("url").value, source_type: source,
        acquisition: $("acquisition").value, authorized: $("permission").checked});
    await listJobs(result.id);
    location.hash = "analysis";
    $("import-status").textContent = "";
  } catch (error) {
    $("import-status").textContent = error.message;
  } finally {
    activeUpload = null;
    $("cancel-upload").hidden = true;
    $("start").disabled = false;
  }
});

function applyPreferences() {
  document.documentElement.dataset.theme = preferences.theme;
  $("theme").value = preferences.theme;
  $("captions-by-default").checked = preferences.captions;
}

function savePreferences(next) {
  preferences = next;
  applyPreferences();
  try {
    localStorage.setItem(preferencesKey, JSON.stringify(next));
    $("settings-status").textContent = "Preferencias guardadas.";
  } catch {
    $("settings-status").textContent = "Las preferencias se aplican hasta cerrar esta pestaña.";
  }
}

try {
  const saved = JSON.parse(localStorage.getItem(preferencesKey) || "{}");
  if (["system", "light", "dark"].includes(saved?.theme)) preferences.theme = saved.theme;
  preferences.captions = saved?.captions === true;
} catch {
  $("settings-status").textContent = "No se pudieron leer las preferencias guardadas.";
}
applyPreferences();
$("theme").addEventListener("change", () => savePreferences({...preferences, theme: $("theme").value}));
$("captions-by-default").addEventListener("change", () =>
  savePreferences({...preferences, captions: $("captions-by-default").checked}));
$("reset-settings").addEventListener("click", () => savePreferences({...defaultPreferences}));
$("sdk-origin").value = location.origin;

$("skip-navigation").addEventListener("click", (event) => {
  event.preventDefault();
  focusView();
});
window.addEventListener("hashchange", () => {
  showView();
  focusView();
});
showView();
try {
  profiles = JSON.parse(localStorage.getItem(profileKey) || "[]");
} catch (error) {
  $("profile-status").textContent = "No se pudieron cargar los perfiles guardados.";
}
renderProfiles();
$("start").disabled = true;
(async () => {
  try {
    const session = await api("/session");
    token = session.token;
    void loadLab();
    $("workspace-version").textContent = session.version;
    $("settings-queue").textContent = session.parallel_jobs === 2 ? "Hasta dos trabajos compatibles." : "Un trabajo a la vez.";
    const budget = session.resource_budget;
    $("settings-budget").textContent = budget.workers + " trabajador(es) OCR · " +
      budget.cache_mib + " MiB de caché exacta para todos los trabajos activos.";
    $("mcp-status").textContent = session.mcp_available ? "Dependencia instalada en este entorno."
      : "Instala el extra mcp para iniciar el servidor local.";
    $("integrations-monitors").textContent = session.monitor_count + " registros configurados.";
    recommendedOCR = session.recommended_ocr || null;
    const names = {vision: "Apple Vision", paddle: "PaddleOCR"};
    if (recommendedOCR) $("automatic-ocr").textContent = "Automático · " + names[recommendedOCR];
    fields();
    speechEngine = session.speech_engine;
    $("visual-objects-mode").disabled = !session.visual_objects;
    $("speech-field").hidden = $("speech-engine-description").hidden = !speechEngine;
    if (speechEngine) $("speech-engine-description").textContent = "Motor de voz local · " + speechEngine;
    $("queue-policy").textContent = session.parallel_jobs === 2
      ? "Pueden coincidir dos trabajos de Vision con un trabajador cada uno. Los demás toman un turno exclusivo."
      : "La aplicación procesa un trabajo a la vez.";
    await listJobs();
    $("start").disabled = false;
    refreshJobView();
  } catch (error) {
    $("import-status").textContent = error.message;
    $("home-state").textContent = error.message;
    $("settings-status").textContent = error.message;
    $("mcp-status").textContent = error.message;
    $("integrations-monitors").textContent = error.message;
  }
})();
