/* Job Hunter front end. Talks to Python through window.pywebview.api.
   All listing text comes from the internet, so it is always escaped. */
"use strict";

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
let api = null;

const state = {
  view: "region",
  region: "South Africa",
  settings: null,
  busy: [],
  modalJob: null,
};

const SYMBOL = { ZAR: "R", GBP: "£", EUR: "€", PLN: "zł", USD: "$" };
const STATUS_TEXT = {
  new: "New", saved: "Saved", dismissed: "Dismissed", prepared: "Ready to send",
  applied: "Applied", interview: "Interview", offer: "Offer", rejected: "Rejected",
};
const SOURCES = {
  adzuna: ["Adzuna", "https://www.adzuna.com"], reed: ["Reed", "https://www.reed.co.uk"],
  arbeitnow: ["Arbeitnow", "https://www.arbeitnow.com"], arbeitnow_uk: ["Arbeitnow UK", "https://www.arbeitnow.co.uk"],
  remotive: ["Remotive", "https://remotive.com"], jobicy: ["Jobicy", "https://jobicy.com"],
  jsearch: ["Google Jobs", "https://www.openwebninja.com/api/jsearch"], careerjet: ["Careerjet", "https://www.careerjet.co.za"],
  jooble: ["Jooble", "https://za.jooble.org"], himalayas: ["Himalayas", "https://himalayas.app"],
  remoteok: ["Remote OK", "https://remoteok.com"], weworkremotely: ["We Work Remotely", "https://weworkremotely.com"],
  boards: ["company career pages", ""],
};
const KEYED = { jsearch: "has_jsearch", careerjet: "has_careerjet", jooble: "has_jooble", reed: "has_reed", adzuna: "has_adzuna" };
const REGION_TITLE = {
  "South Africa": "South Africa", UK: "United Kingdom", Europe: "Europe", Remote: "Remote worldwide",
};
const TRACKER_TEXT = { saved: "Not sent (back to list)", dismissed: "Remove" };
const KIND_TEXT = {
  interview: "Interview", assessment: "Assessment", offer: "Offer", rejection: "Rejection",
  received: "Received", message: "Message",
};

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(message, isError = false) {
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " error" : "");
  el.textContent = message;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), isError ? 9000 : 5000);
}

async function call(name, ...args) {
  try {
    const result = await api[name](...args);
    if (result && typeof result === "object" && !Array.isArray(result) && result.error) {
      toast(result.error, true);
      return null;
    }
    return result;
  } catch (err) {
    toast(String(err && err.message ? err.message : err), true);
    return null;
  }
}

/* ---------- formatting ---------- */
function money(value, currency) {
  const n = Math.round(value / 100) * 100;
  const sym = SYMBOL[currency] || (currency ? currency + " " : "");
  return sym + " " + n.toLocaleString("en-ZA", { maximumFractionDigits: 0 });
}

function range(min, max, currency, divisor) {
  const a = min ? min / divisor : null;
  const b = max ? max / divisor : null;
  if (a && b && Math.abs(a - b) > 1) return money(a, currency) + " to " + money(b, currency);
  return money(a || b, currency);
}

function ago(iso) {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  if (isNaN(days)) return "";
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return days + " days ago";
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function since(ts) {
  if (!ts) return null;
  const mins = Math.round((Date.now() / 1000 - ts) / 60);
  if (mins < 1) return "just now";
  if (mins < 60) return mins + " min ago";
  const hrs = Math.round(mins / 60);
  return hrs < 48 ? hrs + " h ago" : Math.round(hrs / 24) + " days ago";
}

function payHtml(job) {
  if (job.salary_min || job.salary_max) {
    const gross = range(job.salary_min, job.salary_max, job.currency, 12);
    const net = (job.net_min || job.net_max) ? range(job.net_min, job.net_max, job.currency, 12) : null;
    const est = job.salary_predicted ? '<span class="tag" title="Adzuna estimated this salary because the advert does not show one">estimate</span> ' : "";
    return `
      <div class="pay-row">${est}Before tax <b>${esc(gross)}</b> /mo</div>
      <div class="pay-row net">After tax <b>${net ? esc(net) : "?"}</b> /mo</div>
      <div class="pay-note">${esc(job.tax_note || "")}</div>`;
  }
  if (job.salary_text) {
    return `<div class="pay-row">Pay <b>${esc(job.salary_text)}</b></div>
            <div class="pay-note">After tax depends on where you are taxed</div>`;
  }
  return '<div class="pay-row">Pay not listed</div>';
}

/* ---------- listings ---------- */
async function loadJobs() {
  const query = $("#search").value.trim();
  const jobs = await call("list_jobs", state.region, $("#list-view").value, query, $("#sort").value);
  if (!jobs) return;
  const list = $("#job-list");
  if (!jobs.length) {
    list.innerHTML = '<div class="empty">No listings here yet.<br>Press the refresh button at the top to search now.</div>';
  } else {
    list.innerHTML = jobs.map(cardHtml).join("");
  }
  const specs = ((state.settings || {}).regions || {})[state.region] || [];
  const st = state.settings || {};
  const names = [...new Set(specs.map(sp => {
    const kind = sp.includes(":") ? sp.split(":")[0] : (sp.length === 2 ? "adzuna" : sp);
    if (KEYED[kind] && !st[KEYED[kind]]) return null;  // waiting for a key, so not searched yet
    if (kind === "boards") return `<a data-goto="settings">company career pages</a>`;
    return SOURCES[kind] ? `<a data-url="${SOURCES[kind][1]}">${SOURCES[kind][0]}</a>` : esc(sp);
  }).filter(Boolean))];
  if (st.read_job_alerts && st.has_gmail) names.push("your job alert emails");
  const rule = ((state.settings || {}).location_rules || {})[state.region];
  const where = rule && rule.enabled
    ? `Showing ${rule.allow_remote !== false ? "remote jobs and " : ""}jobs within ${esc(rule.max_km)} km of ${esc(rule.home || "home")}. `
    : "";
  $("#source-credit").innerHTML = where + (names.length ? "Listings from " + names.join(", ") + ". " : "")
    + "Click a job to see it on the original site. Pay after tax is an estimate.";
}

function cardHtml(j) {
  const fit = j.fit ? `<span class="pill fit-${j.fit}" title="How well this matches your profile">Fit ${j.fit}/5</span>` : "";
  const status = j.status !== "new" ? `<span class="pill status-${esc(j.status)}">${esc(STATUS_TEXT[j.status] || j.status)}</span>` : "";
  const summary = j.summary
    ? `<div class="summary">${esc(j.summary)}</div>`
    : `<div class="summary fallback">${esc(j.summary_fallback || "")}</div>`;
  const saved = j.status === "saved";
  return `
  <div class="card${saved ? " saved" : ""}" data-id="${esc(j.id)}">
    <div>
      <div class="card-title" data-act="open" title="Open where this was posted">${esc(j.title)}</div>
      <div class="meta"><b>${esc(j.company)}</b><span class="dot"></span>${esc(j.location)}
        <span class="dot"></span>${esc(ago(j.created))} ${fit} ${status}</div>
    </div>
    <div class="pay">${payHtml(j)}</div>
    ${summary}
    <div class="actions">
      <button class="btn primary small" data-act="apply">Easy Apply</button>
      <button class="btn small" data-act="open">Open listing</button>
      <div class="spacer"></div>
      ${j.paywalled ? `<span class="tag warn" title="This advert goes to ${esc(j.via_site)}, which charges to apply. Easy Apply will warn you.">Paid site</span>` : ""}
      <span class="muted small">via ${esc(j.source)}${j.via_site && j.via_site !== j.source ? " to " + esc(j.via_site) : ""}</span>
      <button class="icon-btn" data-act="block" title="Hide every job from ${esc(j.company)}">\u2298</button>
      <button class="icon-btn${saved ? " on" : ""}" data-act="save" title="${saved ? "Unsave" : "Save"}">${saved ? "★" : "☆"}</button>
      <button class="icon-btn" data-act="${j.status === "dismissed" ? "restore" : "dismiss"}" title="${j.status === "dismissed" ? "Bring back" : "Not interested"}">${j.status === "dismissed" ? "↺" : "✕"}</button>
    </div>
  </div>`;
}

async function onCardClick(e) {
  const btn = e.target.closest("[data-act]");
  const card = e.target.closest(".card");
  if (!btn || !card) return;
  const id = card.dataset.id;
  const act = btn.dataset.act;
  if (act === "open") call("open_listing", id);
  else if (act === "apply") openApply(id);
  else if (act === "save") { await call("set_status", id, btn.classList.contains("on") ? "new" : "saved"); loadJobs(); refreshCounts(); }
  else if (act === "dismiss") { card.remove(); await call("set_status", id, "dismissed"); refreshCounts(); }
  else if (act === "restore") { card.remove(); await call("set_status", id, "new"); refreshCounts(); }
  else if (act === "block") {
    const company = card.querySelector(".meta b").textContent;
    if (!confirm(`Hide every job from ${company}? You can undo this in Settings.`)) return;
    const res = await call("block_company", company);
    if (res) { state.settings = res; toast(`Hidden all jobs from ${company}`); loadJobs(); refreshCounts(); }
  }
}

/* ---------- Easy Apply ---------- */
async function openApply(id) {
  state.modalJob = null;
  state.checkJob = id;
  $("#modal").classList.remove("hidden");
  $("#m-check").classList.add("hidden");
  $("#m-body").classList.add("hidden");
  $("#m-loading").classList.remove("hidden");
  $("#m-loading-text").textContent = "Checking where the application goes...";
  $("#m-title").textContent = "Checking the link";
  $("#m-company").textContent = "";
  const chk = await call("check_apply", id);
  if (state.checkJob !== id) return;  // closed while checking
  if (chk && chk.ok === false) {
    state.checkSearch = chk.search_url;
    $("#m-title").textContent = "This application may not go through";
    $("#m-check-reason").textContent = chk.reason;
    $("#m-loading").classList.add("hidden");
    $("#m-check").classList.remove("hidden");
    return;  // wait for Continue anyway or Cancel
  }
  if (chk && chk.ok === null) toast(chk.reason + " Carrying on.");
  writeLetter(id);
}

async function writeLetter(id) {
  $("#m-check").classList.add("hidden");
  $("#m-loading").classList.remove("hidden");
  $("#m-loading-text").textContent = "Writing your cover letter...";
  $("#m-title").textContent = "Preparing application";
  const data = await call("draft_letter", id);
  if (!data) { closeModal(); return; }
  state.modalJob = data;
  $("#m-title").textContent = data.job.title;
  $("#m-company").textContent = data.job.company;
  $("#m-letter").value = data.letter;
  $("#m-to").value = data.job.contact_email || "";
  const cvName = data.cv ? data.cv.split(/[\\/]/).pop() : "";
  $("#m-cv").innerHTML = data.cv_exists
    ? `CV attached: <b>${esc(cvName)}</b>`
    : `<span style="color:var(--red)">CV not found. Set it in Settings.</span>`;
  $("#m-loading").classList.add("hidden");
  $("#m-body").classList.remove("hidden");
  updateHowTo();
}

function updateHowTo() {
  const d = state.modalJob;
  if (!d) return;
  const hasTo = $("#m-to").value.trim().length > 3;
  let text;
  if (hasTo && d.can_draft) {
    text = "Prepare will save a Gmail draft with your letter and CV attached, then open your drafts. Check it and press Send.";
  } else if (hasTo && !d.can_draft) {
    text = "Add your Gmail app password in Settings to get drafts made for you. For now Prepare copies the letter and opens the listing.";
  } else {
    text = "Prepare copies the letter, opens the listing and shows your CV file, so you can paste and upload on the company page.";
  }
  $("#m-howto").textContent = text + " Nothing is ever sent for you.";
  $("#m-apply").textContent = hasTo && d.can_draft ? "Make Gmail draft" : "Prepare application";
}

async function doApply() {
  const d = state.modalJob;
  if (!d) return;
  $("#m-apply").disabled = true;
  const res = await call("apply", d.job.id, $("#m-letter").value, $("#m-to").value.trim());
  $("#m-apply").disabled = false;
  if (!res) return;
  toast(res.mode === "draft"
    ? "Draft saved in Gmail. Check it and press Send. Then click I sent it."
    : "Letter copied. Paste it on the company page and upload your CV. Then click I sent it.");
  loadJobs(); refreshCounts();
}

async function markSent() {
  const d = state.modalJob;
  if (!d) return;
  await call("set_status", d.job.id, "applied");
  toast("Marked as applied. The tracker will watch for replies.");
  closeModal();
  loadJobs(); refreshCounts();
}

function closeModal() {
  $("#modal").classList.add("hidden");
  state.modalJob = null;
  state.checkJob = null;
}

/* ---------- tracker ---------- */
async function loadTracker() {
  const data = await call("tracker");
  if (!data) return;
  const list = $("#tracker-list");
  list.innerHTML = data.applications.length
    ? data.applications.map(appHtml).join("")
    : '<div class="empty">No applications yet. Use Easy Apply on a listing and it will show up here.</div>';
  $("#other-list").innerHTML = data.other.length
    ? data.other.map(updateHtml).join("")
    : '<div class="muted small">Nothing yet. Recruiter emails and LinkedIn messages that do not match an application land here.</div>';
  const s = state.settings || {};
  $("#tracker-note").textContent = s.has_gmail
    ? `Gmail is checked every ${s.email_check_minutes} minutes. LinkedIn messages show up through LinkedIn notification emails.`
    : "Add your Gmail address and app password in Settings to turn on the tracker.";
  call("mark_seen").then(refreshCounts);
}

function appHtml(a) {
  const opts = ["prepared", "applied", "interview", "offer", "rejected", "saved", "dismissed"]
    .map(s => `<option value="${s}"${s === a.status ? " selected" : ""}>${TRACKER_TEXT[s] || STATUS_TEXT[s]}</option>`).join("");
  const when = a.applied_at ? "Applied " + ago(a.applied_at) : "Not sent yet";
  const ups = a.updates.length
    ? `<div class="updates">${a.updates.map(updateHtml).join("")}</div>`
    : '<div class="muted small" style="margin-top:6px">No replies yet</div>';
  return `
  <div class="app-card" data-id="${esc(a.id)}">
    <div class="app-head">
      <span class="pill status-${esc(a.status)}">${esc(STATUS_TEXT[a.status])}</span>
      <span class="card-title" data-act="open">${esc(a.title)}</span>
      <span class="muted">${esc(a.company)} &middot; ${esc(a.region)} &middot; ${esc(when)}</span>
      <div class="spacer"></div>
      <select data-act="status">${opts}</select>
    </div>
    ${ups}
  </div>`;
}

function updateHtml(u) {
  const label = u.job_id ? "Not about this job" : "Hide";
  return `
  <div class="update" data-uid="${esc(u.id)}">
    <div class="u-head">
      <span class="pill src-${esc(u.source)}">${u.source === "linkedin" ? "LinkedIn" : "Gmail"}</span>
      <span class="pill k-${esc(u.kind)}">${esc(KIND_TEXT[u.kind] || u.kind)}</span>
      <b>${esc(u.subject)}</b>
      <span class="muted small">${esc(u.sender)} &middot; ${esc(ago(u.received_at))}</span>
      <span class="u-links">
        ${u.gmail_url ? `<button class="link-btn" data-act="open-email" data-url="${esc(u.gmail_url)}" title="Open this email in Gmail">Open email</button>` : ""}
        <button class="link-btn" data-act="ignore-update" title="Hide this email and undo any status change it made">${label}</button>
      </span>
    </div>
    <div class="u-snip">${esc(u.snippet)}</div>
  </div>`;
}

async function onTrackerClick(e) {
  if (e.target.closest('[data-act="open-email"]')) return;  // the page-wide link handler opens it
  const ignore = e.target.closest('[data-act="ignore-update"]');
  if (ignore) {
    const row = ignore.closest(".update");
    if (row && await call("ignore_update", row.dataset.uid)) {
      toast(row.closest(".app-card") ? "Email unlinked. The status went back to what it was." : "Email hidden");
      loadTracker();
    }
    return;
  }
  const card = e.target.closest(".app-card");
  if (!card) return;
  if (e.target.closest('[data-act="open"]')) call("open_listing", card.dataset.id);
}

async function onTrackerChange(e) {
  const sel = e.target.closest('select[data-act="status"]');
  const card = e.target.closest(".app-card");
  if (!sel || !card) return;
  await call("set_status", card.dataset.id, sel.value);
  loadTracker();
}

/* ---------- my info ---------- */
function infoItems(p) {
  return [
    ["Full name", p.name], ["Email", p.email], ["Phone", p.phone], ["Location", p.location],
    ["Citizenship", p.citizenship], ["LinkedIn", p.linkedin, "url"], ["GitHub", p.github, "url"],
    ["Portfolio", p.portfolio, "url"], ["CV (South Africa)", p.cv_sa, "file"],
    ["CV (UK, Europe, remote)", p.cv_uk, "file"], ["Headline", p.headline, "wide"], ["Summary", p.summary, "wide"],
  ].filter(i => i[1]);
}

function loadInfo() {
  const p = (state.settings && state.settings.profile) || {};
  const items = infoItems(p);
  $("#info-grid").innerHTML = items.length ? items.map(([label, value, kind], i) => `
    <div class="info${kind === "wide" ? " wide" : ""}">
      <div class="info-label">${esc(label)}</div>
      <div class="info-value">${esc(kind === "file" ? value.split(/[\\/]/).pop() : value)}</div>
      <div class="info-actions">
        <button class="btn small" data-copy="${i}">Copy${kind === "file" ? " path" : ""}</button>
        ${kind === "url" ? `<button class="btn small" data-openurl="${i}">Open</button>` : ""}
        ${kind === "file" ? `<button class="btn small" data-openfile="${i}">Open CV</button>` : ""}
      </div>
    </div>`).join("") : '<div class="empty">Fill in your profile in Settings first.</div>';
  $("#info-grid").onclick = e => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.copy) { call("copy", items[+b.dataset.copy][1]); toast("Copied"); }
    if (b.dataset.openurl) call("open_url", items[+b.dataset.openurl][1]);
    if (b.dataset.openfile) call("open_file", items[+b.dataset.openfile][1]);
  };
}

/* ---------- settings ---------- */
function fillSettings() {
  const s = state.settings;
  if (!s) return;
  $$("[data-p]").forEach(el => { el.value = s.profile[el.dataset.p] || ""; });
  $("#s-keywords").value = (s.search.keywords || []).join("\n");
  $("#s-exclude").value = (s.search.exclude_words || []).join("\n");
  $("#s-companies").value = (s.search.exclude_companies || []).join("\n");
  $("#s-keep").value = s.search.keep_days;
  $("#s-days").value = s.search.max_days_old;
  $("#s-results").value = s.search.results_per_country;
  $("#s-refresh").value = s.job_refresh_hours;
  $("#s-mail").value = s.email_check_minutes;
  $("#s-claude").checked = !!s.use_claude;
  $$("[data-region]").forEach(el => {
    if (el.tagName === "INPUT") el.value = (s.regions[el.dataset.region] || []).join(", ");
  });
  const rule = (s.location_rules || {})["South Africa"] || {};
  $("#loc-on").checked = !!rule.enabled;
  $("#loc-remote").checked = rule.allow_remote !== false;
  $("#loc-km").value = rule.max_km || 60;
  $("#loc-home").textContent = rule.home || "home";
  $("#loc-places").value = (rule.places || []).join("\n");
  $("#gmail-address").value = s.gmail_address || "";
  $("#adzuna-id").value = ""; $("#adzuna-key").value = ""; $("#gmail-pass").value = ""; $("#reed-key").value = "";
  $("#adzuna-id").placeholder = s.has_adzuna ? "Saved" : "Paste App ID";
  $("#adzuna-key").placeholder = s.has_adzuna ? "Saved" : "Paste App Key";
  $("#reed-key").placeholder = s.has_reed ? "Saved" : "Paste Reed API key";
  for (const k of ["jsearch", "careerjet", "jooble"]) {
    $(`#${k}-key`).value = "";
    $(`#${k}-key`).placeholder = s[`has_${k}`] ? "Saved" : "Paste key";
  }
  $("#jsearch-usage").textContent = `Google Jobs searches used this month: ${s.jsearch_used_month || 0} of 200.`;
  $("#s-boards").value = (s.company_boards || []).join("\n");
  $("#s-alerts").checked = s.read_job_alerts !== false;
  $("#s-adzuna-limit").value = s.adzuna_daily_limit;
  $("#adzuna-usage").textContent = `Adzuna calls used: ${s.adzuna_used_today} today, ${s.adzuna_used_total} in total.`;
  $("#gmail-pass").placeholder = s.has_gmail ? "Saved" : "16 letter app password";
  $("#claude-status").textContent = s.claude_ready
    ? "Claude Code found. Summaries and cover letters use your Claude login."
      + (s.unscored ? ` ${s.unscored} listings are still waiting for a summary and fit score.` : " Every listing has a fit score.")
    : "Claude Code was not found, so summaries use the listing text and letters use a simple template.";
}

async function saveSettings() {
  const s = JSON.parse(JSON.stringify(state.settings));
  $$("[data-p]").forEach(el => { s.profile[el.dataset.p] = el.value.trim(); });
  s.search.keywords = $("#s-keywords").value.split("\n").map(x => x.trim()).filter(Boolean);
  s.search.exclude_words = $("#s-exclude").value.split("\n").map(x => x.trim()).filter(Boolean);
  s.search.exclude_companies = $("#s-companies").value.split("\n").map(x => x.trim()).filter(Boolean);
  s.search.keep_days = Math.max(7, +$("#s-keep").value || 45);
  s.search.max_days_old = +$("#s-days").value || 14;
  s.search.results_per_country = Math.min(50, +$("#s-results").value || 50);
  s.job_refresh_hours = +$("#s-refresh").value || 6;
  s.email_check_minutes = Math.max(5, +$("#s-mail").value || 30);
  s.use_claude = $("#s-claude").checked;
  const lim = parseInt($("#s-adzuna-limit").value, 10);
  s.adzuna_daily_limit = isNaN(lim) ? 2 : Math.max(0, lim);
  $$("input[data-region]").forEach(el => {
    s.regions[el.dataset.region] = el.value.split(/[\s,]+/).map(x => x.trim().toLowerCase()).filter(Boolean);
  });
  s.location_rules = s.location_rules || {};
  const rule = s.location_rules["South Africa"] || {};
  rule.enabled = $("#loc-on").checked;
  rule.allow_remote = $("#loc-remote").checked;
  rule.max_km = Math.max(5, +$("#loc-km").value || 60);
  rule.places = $("#loc-places").value.split("\n").map(x => x.trim()).filter(Boolean);
  s.location_rules["South Africa"] = rule;
  s.gmail_address = $("#gmail-address").value.trim();
  s.company_boards = $("#s-boards").value.split("\n").map(x => x.trim()).filter(Boolean);
  s.read_job_alerts = $("#s-alerts").checked;
  const secrets = {
    jsearch_api_key: $("#jsearch-key").value.trim(),
    careerjet_api_key: $("#careerjet-key").value.trim(),
    jooble_api_key: $("#jooble-key").value.trim(),
    adzuna_app_id: $("#adzuna-id").value.trim(),
    adzuna_app_key: $("#adzuna-key").value.trim(),
    reed_api_key: $("#reed-key").value.trim(),
    gmail_app_password: $("#gmail-pass").value.replace(/\s+/g, ""),
  };
  const result = await call("save_settings", s, secrets);
  if (result) {
    state.settings = result;
    fillSettings();
    toast("Settings saved");
  }
}

/* ---------- navigation and status ---------- */
function show(view, region) {
  state.view = view;
  if (region) state.region = region;
  $$(".nav-item").forEach(b => b.classList.toggle("active",
    b.dataset.view === view && (view !== "region" || b.dataset.region === state.region)));
  $$(".view").forEach(v => v.classList.add("hidden"));
  $("#view-" + view).classList.remove("hidden");
  $("#main").scrollTop = 0;
  if (view === "region") {
    $("#region-title").textContent = REGION_TITLE[state.region] || state.region;
    loadJobs();
  } else if (view === "tracker") loadTracker();
  else if (view === "info") loadInfo();
  else if (view === "settings") fillSettings();
}

async function refreshCounts() {
  const st = await call("get_state");
  if (!st) return;
  state.settings = st.settings;
  setBusy(st.busy);
  $$("[data-count]").forEach(el => { el.textContent = st.counts.regions[el.dataset.count] || ""; });
  const badge = $("#tracker-badge");
  badge.textContent = st.counts.unseen;
  badge.classList.toggle("hidden", !st.counts.unseen);
  $("#last-refresh").textContent = "Jobs: " + (since(st.counts.last_refresh) || "not searched yet");
  $("#last-mail").textContent = "Email: " + (st.settings.has_gmail ? (since(st.counts.last_mail_check) || "not checked yet") : "tracker off");
  const hint = $("#setup-hint");
  const missing = [];
  if (!st.settings.has_jsearch) missing.push("a free Google Jobs key");
  if (!st.settings.has_gmail) missing.push("your Gmail app password");
  if (!st.settings.profile.cv_uk && !st.settings.profile.cv_sa) missing.push("your CV files");
  hint.classList.toggle("hidden", !missing.length);
  const list = missing.length > 1 ? missing.slice(0, -1).join(", ") + " and " + missing[missing.length - 1] : missing[0];
  hint.innerHTML = missing.length ? `Setup: add ${esc(list)} in <a data-goto="settings">Settings</a>.` : "";
}

function setBusy(list) {
  state.busy = list || [];
  const busy = state.busy.length > 0;
  $("#status-dot").classList.toggle("busy", busy);
  $("#refresh-btn").classList.toggle("spinning", state.busy.includes("refresh"));
  if (!busy) $("#status-text").textContent = "Ready";
}

window.onEvent = (kind, payload) => {
  if (kind === "busy") setBusy(payload);
  else if (kind === "progress") $("#status-text").textContent = payload;
  else if (kind === "error") toast(payload, true);
  else if (kind === "jobs_changed") {
    if (payload && payload.new) toast(payload.new + " new listings found");
    (payload && payload.problems || []).forEach(p => toast(p, true));
    (payload && payload.notes || []).forEach(n => toast(n));
    if (state.view === "region") loadJobs();
    refreshCounts();
  } else if (kind === "updates") {
    if (payload && payload.length) toast(payload.length + " new application update" + (payload.length > 1 ? "s" : ""));
    if (state.view === "tracker") loadTracker();
    refreshCounts();
  } else if (kind === "counts") refreshCounts();
};

window.onHotkeySet = key => {
  $("#hotkey-btn").classList.remove("capturing");
  $("#hotkey-label").textContent = key;
};

window.onShown = () => { refreshCounts(); if (state.view === "region") loadJobs(); };

/* ---------- start ---------- */
function bind() {
  $$(".nav-item").forEach(b => b.addEventListener("click", () => show(b.dataset.view, b.dataset.region)));
  $("#job-list").addEventListener("click", onCardClick);
  $("#tracker-list").addEventListener("click", onTrackerClick);
  $("#tracker-list").addEventListener("change", onTrackerChange);
  $("#other-list").addEventListener("click", onTrackerClick);
  $("#m-continue").addEventListener("click", () => state.checkJob && writeLetter(state.checkJob));
  $("#m-cancel").addEventListener("click", closeModal);
  $("#m-find").addEventListener("click", () => state.checkSearch && call("open_url", state.checkSearch));
  let timer;
  $("#search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(loadJobs, 250); });
  $("#list-view").addEventListener("change", loadJobs);
  $("#sort").addEventListener("change", loadJobs);
  $("#refresh-btn").addEventListener("click", async () => {
    const started = await call("refresh");
    toast(started ? "Searching for new jobs" : "Already searching");
  });
  $("#hide-btn").addEventListener("click", () => call("hide_window"));
  $("#hotkey-btn").addEventListener("click", () => {
    $("#hotkey-btn").classList.add("capturing");
    $("#hotkey-label").textContent = "Press new keys...";
    call("start_hotkey_capture");
  });
  $("#check-mail-btn").addEventListener("click", async () => {
    const s = state.settings || {};
    if (!s.has_gmail) { toast("Add your Gmail app password in Settings first", true); return; }
    await call("check_mail");
    toast("Checking Gmail");
  });
  $("#save-settings").addEventListener("click", saveSettings);
  $("#test-gmail").addEventListener("click", async () => {
    $("#gmail-result").textContent = "Testing...";
    await saveSettings();
    const r = await call("test_gmail");
    $("#gmail-result").textContent = r === "ok" ? "Connected" : (r || "Failed");
  });
  $("#data-folder").addEventListener("click", e => { e.preventDefault(); call("open_data_folder"); });
  $$("[data-browse]").forEach(b => b.addEventListener("click", async e => {
    e.preventDefault();
    const path = await call("pick_file");
    if (path) $(`[data-p="${b.dataset.browse}"]`).value = path;
  }));
  document.addEventListener("click", e => {
    const link = e.target.closest("[data-url]");
    if (link) { e.preventDefault(); call("open_url", link.dataset.url); }
    const go = e.target.closest("[data-goto]");
    if (go) { e.preventDefault(); show(go.dataset.goto); }
  });
  $("#m-close").addEventListener("click", closeModal);
  $("#m-to").addEventListener("input", updateHowTo);
  $("#m-copy").addEventListener("click", () => { call("copy", $("#m-letter").value); toast("Letter copied"); });
  $("#m-open").addEventListener("click", () => state.modalJob && call("open_listing", state.modalJob.job.id));
  $("#m-apply").addEventListener("click", doApply);
  $("#m-sent").addEventListener("click", markSent);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      if (!$("#modal").classList.contains("hidden")) closeModal();
      else call("hide_window");
    }
    if (e.key === "f" && e.ctrlKey && state.view === "region") { e.preventDefault(); $("#search").focus(); }
  });
}

async function init() {
  api = window.pywebview.api;
  bind();
  const st = await call("get_state");
  if (st) {
    state.settings = st.settings;
    $("#hotkey-label").textContent = st.hotkey;
  }
  await refreshCounts();
  show("region", "South Africa");
  setInterval(refreshCounts, 60000);
}

window.addEventListener("pywebviewready", init);
