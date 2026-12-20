const labels = {todo:"To do", in_progress:"In progress", needs_human:"Needs human", pending_sync:"Pending sync",
  saving:"Saving", synced:"Synced", conflict:"Conflict", failed:"Failed", unavailable:"Unavailable",
  blocked:"Blocked", completed:"Completed", cancelled:"Cancelled", request_changes:"Request changes",
  accepted:"Accepted", source:"Source"};
const moneyFormat = new Intl.NumberFormat(undefined, {maximumFractionDigits: 3});
const rateFormat = new Intl.NumberFormat(undefined, {style:"percent",maximumFractionDigits:1});
const formatDate = new Intl.DateTimeFormat(undefined, {month:"short",day:"numeric"});
const formatTime = new Intl.DateTimeFormat(undefined, {year:"numeric",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
const formatDay = new Intl.DateTimeFormat(undefined, {month:"short",day:"numeric",timeZone:"UTC"});

function escape(value) {
  return String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
function icon(name, cls = "") {
  return `<svg aria-hidden="true" class="${cls}"><use href="/icons.svg#${name}"></use></svg>`;
}
function text(value) { return escape(value || "—"); }
// Each connection has a color, shown as a bullet next to its name, like the circles of the logo. The CSP forbids inline
// styles, so colors live in one constructed style sheet keyed by repository ID.
const repoColors = new Map();
let colorSheet;
function setRepoColors(colors = {}) {
  repoColors.clear();
  for (const [repo, color] of Object.entries(colors)) if (/^#[0-9a-f]{6}$/i.test(color)) repoColors.set(repo, color);
  if (typeof CSSStyleSheet !== "function" || !("adoptedStyleSheets" in document)) return;
  if (!colorSheet) {
    colorSheet = new CSSStyleSheet();
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, colorSheet];
  }
  colorSheet.replaceSync([...repoColors].map(([repo, color]) => `[data-repo-color="${CSS.escape(repo)}"]{--repo:${color}}`).join("\n"));
}
function repoColor(repo) { return repoColors.get(repo) || ""; }
function repoDot(repo) { return repo ? `<span class="repo-dot" data-repo-color="${escape(repo)}" aria-hidden="true"></span>` : ""; }
function projectTag(repo, name) { return repoDot(repo) + text(name); }
function humanize(value) {
  if (!value) return "—";
  const key = String(value);
  return labels[key] || key.replaceAll("_", " ").replace(/^./, char => char.toUpperCase());
}
function dateLabel(value, time = false) {
  const date = new Date(value);
  return value && !isNaN(date) ? (time ? formatTime : formatDate).format(date) : "—";
}
const relative = new Intl.RelativeTimeFormat(undefined, {numeric:"auto"});
function ago(value) {
  const minutes = Math.round((new Date(value) - Date.now()) / 60000);
  if (Math.abs(minutes) < 60) return relative.format(minutes,"minute");
  return Math.abs(minutes) < 1440 ? relative.format(Math.round(minutes / 60),"hour") : relative.format(Math.round(minutes / 1440),"day");
}
function num(value) { return value == null ? "—" : moneyFormat.format(value); }
function currency(costs = {}) {
  return Object.entries(costs).map(([unit, value]) => `${unit} ${num(value)}`).join(" · ") || "—";
}
function params(object = {}) {
  return new URLSearchParams(Object.entries(object).filter(([,val]) => val != null && val !== "")).toString();
}
function pageUrl(view, opts) { const query = params(opts); return "/" + (view === "home" ? "" : view) + (query ? "?" + query : ""); }
function pathLink(repo, path, download = false) { return "/api/preview?" + params({repo, path, download: download ? 1 : null}); }
function external(url, label) {
  try {
    const value = new URL(url);
    if (!["http:", "https:"].includes(value.protocol) || value.username || value.password) return "";
    return `<a class="text-link inline wrap" target="_blank" rel="noopener noreferrer" href="${escape(value.href)}">${escape(label)} ${icon("external")}</a>`;
  } catch { return ""; }
}
function badge(value, tone = "") {
  return `<span class="badge ${tone}">${escape(humanize(value))}</span>`;
}
function title(head, description, actions = "", repo = "") {
  return `<header class="page-head"><div><h1>${repoDot(repo)}${escape(head)}</h1>${description ? `<p>${escape(description)}</p>` : ""}</div>
    ${actions ? `<div class="page-head-actions cluster">${actions}</div>` : ""}</header>`;
}
function button(label, action, symbol = "", cls = "", attrs = "") {
  return `<button type="button" class="button ${cls}" data-action="${action}" ${attrs}>${symbol ? icon(symbol) : ""}${escape(label)}</button>`;
}
function attr(key, value) { return `data-${key}="${escape(value)}"`; }
function recordAttrs(repo, id) { return attr("repo", repo) + " " + attr("id", id); }
function recordButton(label, kind, repo, id) {
  return `<button type="button" class="row-link" data-action="open-${kind}" ${recordAttrs(repo,id)}>${text(label)}</button>`;
}
function panel(head, body, actions = "", description = "", repo = "") {
  return `<section class="panel"><header class="panel-head"><div><h2>${repoDot(repo)}${escape(head)}</h2>${description ? `<p>${escape(description)}</p>` : ""}</div>${actions}</header>${body}</section>`;
}
function disclosure(head, body, id) {
  return `<details class="panel disclosure" id="${id}"><summary><strong>${escape(head)}</strong>${icon("chevron")}</summary>${body}</details>`;
}
function empty(heading, description, actions = "") {
  return `<div class="empty"><h3>${escape(heading)}</h3>${description ? `<p>${escape(description)}</p>` : ""}${actions ? `<p>${actions}</p>` : ""}</div>`;
}
function notice(description, tone = "") { return `<p class="notice ${tone}" role="status">${escape(description)}</p>`; }
function facts(entries) {
  return `<dl class="facts">${entries.filter(([,value]) => value).map(([label, value]) => `<dt>${escape(label)}</dt><dd>${value}</dd>`).join("")}</dl>`;
}
function loading() { return '<div class="empty" role="status">Loading…</div>'; }
function viewAnchor(label, view, scope, symbol = "arrow") {
  return `<a class="text-link inline" href="${escape(pageUrl(view, scope))}">${escape(label)} ${icon(symbol)}</a>`;
}
function select(name, label, options, value, visible = false) {
  return `<label class="${visible ? "field" : ""}"><span class="${visible ? "" : "sr-only"}">${escape(label)}</span>
    <select name="${name}" aria-label="${escape(label)}">${options.map(option => {
      const [key, label] = Array.isArray(option) ? option : [option, humanize(option)];
      return `<option value="${escape(key)}"${String(key) === String(value ?? "") ? " selected" : ""}>${escape(label)}</option>`;
    }).join("")}</select></label>`;
}
function field(name, label, type = "text", value = "", attrs = "") {
  return `<label class="field"><span>${escape(label)}</span><input name="${name}" type="${type}" value="${escape(value)}" ${attrs}></label>`;
}
function searchInput(label, value) {
  return `<label class="filter-search">${icon("search")}<span class="sr-only">${escape(label)}</span>
    <input name="q" type="search" placeholder="${escape(label)}" value="${escape(value)}"></label>`;
}
function table(headers, rows, message = "No records in this view.", overview = "") {
  if (!rows.length) return empty("No results", message);
  const region = overview ? ` tabindex="0" role="region" aria-label="${escape(overview)}"` : "";
  return `<div class="table-scroller"${region}><table class="data-table ${overview ? "overview-table" : "stacked-table"}"><thead><tr>${headers.map(label => `<th scope="col">${escape(label)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map((value, i) => `<td${i > 0 ? ` data-label="${escape(headers[i])}"` : ""}>${i > 0 ? `<div>${value}</div>` : value}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
function cardItem({scope, name, meta, symbol, tone = "", attrs = "", action, repo}) {
  const body = `<span class="compact-icon ${tone}">${icon(symbol)}</span><span class="compact-label"><strong>${escape(name)}</strong>
    ${meta ? `<small>${repoDot(repo)}${escape(meta)}</small>` : ""}</span>${icon("chevron", "chevron")}`;
  return `<li>${action ? `<button type="button" class="row-link" data-action="${action}" ${attrs}>${body}</button>` :
    `<a class="row-link" href="${escape(scope)}">${body}</a>`}</li>`;
}
function compactList(rows, heading, description) {
  return rows.length ? `<ul class="compact-list">${rows.join("")}</ul>` : empty(heading, description);
}

export {ago, escape, icon, text, setRepoColors, repoColor, repoDot, projectTag, humanize, dateLabel, num, currency, params, pageUrl, pathLink, external, badge, title, button, attr, recordAttrs, recordButton, panel, disclosure, empty, notice, facts, loading, viewAnchor, select, field, searchInput, table, cardItem, compactList, formatDay, rateFormat};
