// User-facing visa application SPA.
// Routes: #/, #/new, #/app/<id>, #/app/<id>/review
const view = document.getElementById("view");
let statusPollTimer = null;
let activeAppId = null;  // shared across #/new while uploads + extract run

window.addEventListener("hashchange", route);
window.addEventListener("load", route);

function route() {
  if (statusPollTimer) { clearInterval(statusPollTimer); statusPollTimer = null; }
  const hash = location.hash || "#/";
  if (hash === "#/" || hash === "") return renderDashboard();
  if (hash === "#/new") return renderNew();
  const m = hash.match(/^#\/app\/([\w_-]+)(\/review)?$/);
  if (m) return m[2] ? renderReview(m[1]) : renderStatus(m[1]);
  return renderDashboard();
}

function clone(id) {
  const tpl = document.getElementById(id);
  view.replaceChildren(tpl.content.cloneNode(true));
}

async function fetchJSON(url, opts = {}) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let detail = await r.text();
    try { detail = JSON.parse(detail).detail || detail; } catch (_) { /* keep raw */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return r.json();
}

function relayUrl(path) {
  return `http://${window.location.hostname}:9121${path}`;
}

// ── Field presentation ──────────────────────────────────────────────────────
// Strip recorded-label noise; humanize placeholder names where the captured
// label is empty or looks like a value. Country-specific overrides live in
// FIELD_OVERRIDES and are applied last.
const FIELD_OVERRIDES = {
  vietnam: {
    TTCNNGAYTHANGNAMSINHSTR:           { label: "Date of birth",           section: "Personal" },
    SURNAME:                           { label: "Surname",                 section: "Personal" },
    MIDDLE_AND_GIVEN_NAME:             { label: "Given name(s)",           section: "Personal" },
    PLACE_OF_BIRTH:                    { label: "Place of birth",          section: "Personal" },
    IDENTITY_CARD:                     { label: "Identity card number",    section: "Personal" },
    RELIGION:                          { label: "Religion",                section: "Personal" },

    PASSPORT:                          { label: "Passport number",         section: "Passport" },
    ISSUING_AUTHORITY_PLACE_OF_ISSUE:  { label: "Issuing authority",       section: "Passport" },
    DATE_OF_ISSUE:                     { label: "Date of issue",           section: "Passport" },
    EXPIRY_DATE:                       { label: "Expiry date",             section: "Passport" },

    EMAIL:                             { label: "Email",                   section: "Contact" },
    RE_ENTER_EMAIL:                    { label: "Re-enter email",          section: "Contact" },
    TELEPHONE_NUMBER:                  { label: "Phone number",            section: "Contact" },
    PERMANENT_RESIDENTIAL_ADDRESS:     { label: "Permanent residential address", section: "Contact", wide: true },
    CONTACT_ADDRESS:                   { label: "Contact address",         section: "Contact", wide: true },

    FULL_NAME:                         { label: "Full name",               section: "Emergency contact" },
    RELATIONSHIP:                      { label: "Relationship",            section: "Emergency contact" },
    TELEPHONE_NUMBER_2:                { label: "Phone number",            section: "Emergency contact" },
    CURRENT_RESIDENTIAL_ADDRESS:       { label: "Current residential address", section: "Emergency contact", wide: true },

    GRANT_E_VISA_VALID_FROM:           { label: "Visa valid from",         section: "Trip" },
    TO:                                { label: "Visa valid to",           section: "Trip" },
    INTENDED_BORDER_GATE_OF_ENTRY:     { label: "Entry border gate",       section: "Trip" },
    INTENDED_BORDER_GATE_OF_EXIT:      { label: "Exit border gate",        section: "Trip" },
    PROVINCE_CITY:                     { label: "Province / city (in Vietnam)", section: "Trip" },
    WARD_COMMUNE:                      { label: "Ward / commune (in Vietnam)",  section: "Trip" },
    RESIDENTIAL_ADDRESS_IN_VIET_NAM:   { label: "Residential address in Vietnam", section: "Trip", wide: true },
  },
};

const SECTION_ORDER = ["Personal", "Passport", "Contact", "Emergency contact", "Trip", "Other"];

function humanize(name) {
  return name
    .toLowerCase()
    .replace(/_+/g, " ")
    .replace(/\b\w/g, c => c.toUpperCase());
}

function presentation(field, country) {
  const overrides = (FIELD_OVERRIDES[country] || {})[field.name] || {};
  const captured = (field.label || "").trim().replace(/\xa0/g, " ").replace(/\s*\*\s*$/, "");
  // Reject captured label if it looks like a value (digits with slashes/dashes/spaces only)
  const validCaptured = captured && !/^[\d\/\-\s:]+$/.test(captured);
  const label = overrides.label || (validCaptured ? captured : humanize(field.name));
  const section = overrides.section || "Other";
  const wide = overrides.wide || ["address", "Address"].some(s => label.includes(s));
  return { label, section, wide };
}

function pickInputType(field) {
  const t = (field.type || "").toLowerCase();
  if (t === "email") return "email";
  if (t === "tel" || t === "phone") return "tel";
  if (t === "number") return "number";
  // Workflow doesn't reliably emit type=date; infer from label
  const label = (field.label || "").toLowerCase();
  if (label.includes("date") || label.includes("dob")) return "text"; // keep as text since form expects DD/MM/YYYY
  return "text";
}

// ── Dashboard ────────────────────────────────────────────────────────────────
async function renderDashboard() {
  clone("tpl-dashboard");
  const list = document.getElementById("app-list");
  const empty = document.getElementById("empty-state");
  try {
    const data = await fetchJSON("/api/applications");
    const apps = (data.applications || []).sort((a, b) => b.created_at - a.created_at);
    if (!apps.length) { empty.style.display = "block"; return; }
    for (const a of apps) {
      const card = document.createElement("a");
      card.className = "app-card";
      card.href = `#/app/${a.id}`;
      card.innerHTML = `
        <div class="country">${a.country}</div>
        <div class="app-id">${a.id}</div>
        <div class="timestamp">Started ${new Date(a.created_at * 1000).toLocaleString()}</div>
        <div class="status-row"><span class="badge ${a.status}">${a.status}</span></div>
      `;
      list.appendChild(card);
    }
  } catch (e) {
    list.innerHTML = `<p class="error">Could not load applications: ${e.message}</p>`;
  }
}

// ── New application ─────────────────────────────────────────────────────────
async function renderNew() {
  clone("tpl-new");
  activeAppId = null;
  const countrySelect = document.getElementById("country");
  const errorEl = document.getElementById("new-error");
  const infoEl = document.getElementById("new-info");

  try {
    const data = await fetchJSON(relayUrl("/api/templates"));
    countrySelect.innerHTML = '<option value="">— select —</option>';
    for (const t of (data.templates || [])) {
      const opt = document.createElement("option");
      opt.value = t.country;
      opt.textContent = t.country.charAt(0).toUpperCase() + t.country.slice(1);
      countrySelect.appendChild(opt);
    }
  } catch (e) {
    errorEl.textContent = "Could not load countries: " + e.message;
  }

  // Wire up both drop zones
  for (const kind of ["passport", "photo"]) {
    const drop = document.querySelector(`.drop[data-kind="${kind}"]`);
    const input = document.getElementById(kind);
    drop.addEventListener("click", () => input.click());
    drop.addEventListener("dragover", (ev) => { ev.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (ev) => {
      ev.preventDefault();
      drop.classList.remove("over");
      const file = ev.dataTransfer.files[0];
      if (!file) return;
      input.files = ev.dataTransfer.files;
      handleFile(kind, file);
    });
    input.addEventListener("change", () => {
      const f = input.files[0];
      if (f) handleFile(kind, f);
    });
  }

  async function ensureApp() {
    if (activeAppId) return activeAppId;
    const country = countrySelect.value;
    if (!country) {
      errorEl.textContent = "Pick a destination country first.";
      throw new Error("no country selected");
    }
    errorEl.textContent = "";
    const app = await fetchJSON("/api/applications", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({country}),
    });
    activeAppId = app.id;
    return app.id;
  }

  async function handleFile(kind, file) {
    const drop = document.querySelector(`.drop[data-kind="${kind}"]`);
    const thumb = document.getElementById(`${kind}-thumb`);
    const status = document.getElementById(`${kind}-status`);

    // Local thumbnail preview
    if (file.type.startsWith("image/")) {
      thumb.style.backgroundImage = `url(${URL.createObjectURL(file)})`;
    } else {
      thumb.style.backgroundImage = "";
      thumb.textContent = file.name.split(".").pop().toUpperCase();
    }
    drop.classList.add("has-file");
    status.className = "drop-status busy";
    status.textContent = "Uploading…";

    try {
      const appId = await ensureApp();
      const fd = new FormData();
      fd.append(kind, file);
      await fetchJSON(`/api/applications/${appId}/uploads`, {method: "POST", body: fd});

      if (kind === "passport") {
        status.textContent = "Extracting fields with Gemini…";
        await fetchJSON(`/api/applications/${appId}/extract`, {method: "POST"});
        status.className = "drop-status";
        status.textContent = "Extraction complete";
        infoEl.textContent = "Done — opening review…";
        setTimeout(() => { location.hash = `#/app/${appId}/review`; }, 600);
      } else {
        status.className = "drop-status";
        status.textContent = `Uploaded ${file.name}`;
      }
    } catch (e) {
      status.className = "drop-status error";
      status.textContent = e.message;
      errorEl.textContent = e.message;
    }
  }
}

// ── Review ──────────────────────────────────────────────────────────────────
async function renderReview(appId) {
  clone("tpl-review");
  let app, template;
  try {
    app = await fetchJSON(`/api/applications/${appId}`);
    template = await fetchJSON(relayUrl(`/api/templates/${app.country}`));
  } catch (e) {
    document.getElementById("review-error").textContent = "Could not load application: " + e.message;
    return;
  }

  // Preview pane: thumbnails of uploaded images
  const previews = document.getElementById("preview-imgs");
  previews.innerHTML = "";
  for (const [label, url] of [
    ["Passport", app.passport_path ? `/api/applications/${appId}/files/passport` : null],
    ["Photo",    app.photo_path    ? `/api/applications/${appId}/files/photo`    : null],
  ]) {
    const div = document.createElement("div");
    if (url) {
      div.className = "preview-img";
      div.style.backgroundImage = `url(${url})`;
      div.title = label;
    } else {
      div.className = "preview-img empty";
      div.textContent = `No ${label.toLowerCase()}`;
    }
    previews.appendChild(div);
  }

  // Build the sectioned form
  const form = document.getElementById("review-form");
  form.innerHTML = "";
  const userFields = (template.fields_schema || []).filter(f => f.type !== "file");
  const grouped = {};
  for (const f of userFields) {
    const pres = presentation(f, app.country);
    (grouped[pres.section] ||= []).push({ field: f, ...pres });
  }

  const sortedSections = Object.keys(grouped).sort(
    (a, b) => (SECTION_ORDER.indexOf(a) + 1 || 999) - (SECTION_ORDER.indexOf(b) + 1 || 999)
  );

  let filled = 0, total = 0;
  for (const sectionName of sortedSections) {
    const items = grouped[sectionName];
    const section = document.createElement("div");
    section.className = "section";
    const header = document.createElement("div");
    header.className = "section-header";
    header.innerHTML = `<h2>${sectionName}</h2><span class="count">${items.length} field${items.length === 1 ? "" : "s"}</span>`;
    section.appendChild(header);

    const grid = document.createElement("div");
    grid.className = "section-fields";

    for (const item of items) {
      total += 1;
      const wrap = document.createElement("div");
      wrap.className = "review-field" + (item.wide ? " span-2" : "");
      const labelEl = document.createElement("label");
      labelEl.innerHTML = `${item.label}${item.field.required ? ' <span class="req">*</span>' : ''}`;
      wrap.appendChild(labelEl);

      const seedValue = app.fields?.[item.field.name] ?? "";
      const fromGemini = !!app.extracted?.[item.field.name];
      let input;
      if (item.wide || (item.label && item.label.toLowerCase().includes("address"))) {
        input = document.createElement("textarea");
        input.rows = 2;
      } else {
        input = document.createElement("input");
        input.type = pickInputType(item.field);
      }
      input.name = item.field.name;
      if (item.field.placeholder) input.placeholder = item.field.placeholder;
      if (seedValue) { input.value = seedValue; input.classList.add("prefilled"); filled += 1; }
      wrap.appendChild(input);

      if (fromGemini) {
        const src = document.createElement("div");
        src.className = "source gemini";
        src.textContent = "Filled from passport";
        wrap.appendChild(src);
      }

      grid.appendChild(wrap);
    }
    section.appendChild(grid);
    form.appendChild(section);
  }

  // Coverage stats
  document.getElementById("stat-extracted").textContent = filled;
  document.getElementById("stat-todo").textContent = total - filled;
  document.getElementById("stat-total").textContent = total;

  // Floating submit
  const fab = document.getElementById("btn-submit");
  fab.addEventListener("click", async () => {
    const errorEl = document.getElementById("review-error");
    errorEl.textContent = "";
    fab.classList.add("busy");
    fab.querySelector(".fab-text").textContent = "Submitting…";
    try {
      const overrides = {};
      for (const f of userFields) {
        const el = form.elements[f.name];
        if (el) overrides[f.name] = el.value;
      }
      await fetchJSON(`/api/applications/${appId}/fields`, {
        method: "PATCH",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({fields: overrides}),
      });
      await fetchJSON(`/api/applications/${appId}/submit`, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({}),
      });
      location.hash = `#/app/${appId}`;
    } catch (e) {
      fab.classList.remove("busy");
      fab.querySelector(".fab-text").textContent = "Submit application";
      errorEl.textContent = e.message;
    }
  });
}

// ── Status ──────────────────────────────────────────────────────────────────
async function renderStatus(appId) {
  clone("tpl-status");
  const summary = document.getElementById("status-summary");
  const live = document.getElementById("status-live");
  const fields = document.getElementById("status-fields");

  async function refresh() {
    try {
      const app = await fetchJSON(`/api/applications/${appId}`);
      summary.innerHTML = "";
      const rows = [
        ["ID", app.id],
        ["Country", app.country],
        ["Status", `<span class="badge ${app.status}">${app.status}</span>`],
        ["Created", new Date(app.created_at * 1000).toLocaleString()],
        ["Updated", new Date(app.updated_at * 1000).toLocaleString()],
        ["Relay session", app.relay_session_id || "—"],
        ...(app.error_message ? [["Error", `<span class="error">${app.error_message}</span>`]] : []),
      ];
      for (const [k, v] of rows) {
        const dt = document.createElement("dt"); dt.textContent = k;
        const dd = document.createElement("dd"); dd.innerHTML = v;
        summary.appendChild(dt); summary.appendChild(dd);
      }
      live.textContent = app.live_status
        ? JSON.stringify(app.live_status, null, 2)
        : "(no live status — replay not started or already finished)";
      fields.textContent = JSON.stringify(app.fields, null, 2);
      if (app.status === "done" || app.status === "failed") {
        if (statusPollTimer) { clearInterval(statusPollTimer); statusPollTimer = null; }
      }
    } catch (e) {
      summary.innerHTML = `<dt>Error</dt><dd class="error">${e.message}</dd>`;
    }
  }

  await refresh();
  statusPollTimer = setInterval(refresh, 2000);
}
