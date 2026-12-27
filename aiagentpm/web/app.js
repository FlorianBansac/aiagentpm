import {improvementPanel, ideaForm, setupMeasures} from "./improve.js";
import {monitorSync} from "./sync.js";
import * as notify from "./notify.js";
import {escape, icon, text, setRepoColors, repoColor, repoDot, projectTag, humanize, dateLabel, num, currency, params, pageUrl, pathLink, external, badge, title, button, attr, recordAttrs, recordButton, panel, disclosure, empty, notice, facts, loading, viewAnchor, select, field, searchInput, table, cardItem, compactList, formatDay, rateFormat} from "./ui.js";
import {recordingGuides, recordingPrompt, repairPrompt, setupPrompt} from "./instructions.js";
import {attentionBar, checkPanel, rejectedNote, reportPanel, reminders, reviewText, storagePanel, trackingView, activityTable, personalActions, rememberDraft, restoreDraft, clearDraft} from "./oversight.js";
import {renderMarkdown} from "./markdown.js";

const $ = (selector, root = document) => root.querySelector(selector);
const content = $("#content");
const drawer = $("#detail");
const detail = $("#detail-content");
const searchDialog = $("#search-dialog");
const views = {activity:"Activity", tracking:"Monitoring health", goals:"Goals", home: "Home", projects: "Projects", project: "Projects", agents: "Agents", agent: "Agents",
  tools: "Tools & access", skills: "Skills", artifacts: "Artifacts", performance: "Self-improvement & performance", settings: "Settings"};
const sections = {
  projects:["projects","goals"],
  agents:["agents","tools"],
  settings:["settings","tracking"]
};
function parentPage(name) {
  if (name==="project") return "projects";
  if (name==="agent") return "agents";
  return Object.keys(sections).find(key=>sections[key].includes(name)) || name;
}
function sectionLinks(name) {
  const pages = sections[parentPage(name)];
  if (!pages?.includes(name)) return "";
  return `<nav class="subnav" aria-label="Workspace sections">${pages.map(key=>
    `<a href="${pageUrl(key)}" ${key===name?'aria-current="page"':""}>${escape(views[key])}</a>`).join("")}</nav>`;
}
const state = {csrf: "", facets: {}, projects: [], agentOptions: [], palette: [], filters: new Map(), route: {}, render: 0, writes: new Map()};
const pageSizes = [20, 50, 100];
const performanceFilters = ["from","to","agent","model","workflow","channel"];
const listSizes = new Map();
const listPages = new Map();
const localLists = new Map();
const toolRecords = new Map();
const goalRecords = new Map();
const projectRecords = new Map();
function repoName(repo) {
  return repo.url ? repo.url.replace("https://github.com/","").replace(/\.git$/,"") : repo.path.split(/[\\/]/).at(-1);
}
function repositoryLink(repo) {
  return external(repo.url,"GitHub repository") || `<span class="wrap" title="${escape(repo.path)}">Local checkout · ${text(repoName(repo))}</span>`;
}
async function request(name, opts = {}, body) {
  const endpoint = "/api/" + name + (Object.keys(opts).length ? "?" + params(opts) : "");
  const response = await fetch(endpoint, body === undefined ? undefined : {method: "POST",
    headers: {"Content-Type": "application/json", "X-AiagentPM-CSRF": state.csrf}, body: JSON.stringify(body)});
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "The request failed.");
  return payload;
}
let feedbackTimer;
function feedback(message, error = false) {
  $("#feedback").innerHTML = `<div class="${error ? "error" : ""}">${escape(message)}</div>`;
  clearTimeout(feedbackTimer);
  feedbackTimer = setTimeout(() => { $("#feedback").textContent = ""; }, error ? 8000 : 4500);
}
function errorBox(error) { return notice(error.message || "This view could not load. Refresh to retry.", "error"); }

function route() {
  const candidate = location.pathname.slice(1);
  const name = Object.hasOwn(views, candidate) ? candidate : "home";
  return {name, opts: Object.fromEntries(new URLSearchParams(location.search))};
}
function keyForRoute(page = state.route) {
  if (["activity","home","agents","artifacts","goals","tools","skills"].includes(page.name)) return page.name+"?"+params(page.opts);
  const scope = [page.name, page.opts?.repo, page.opts?.tab, page.opts?.id].join("/");
  if (page.name !== "project" || page.opts.tab !== "results") return scope;
  const query = params(Object.fromEntries(performanceFilters.map(key => [key,page.opts[key]])));
  return query ? scope + "?" + query : scope;
}
function filterState() {
  const key = keyForRoute();
  if (!state.filters.has(key)) {
    const opts=state.route.opts;
    const initial = ["activity","home","agents","artifacts","goals","tools","skills"].includes(state.route.name) ?
      Object.fromEntries(["repo","status","human","overdue","health","mode","important","agent","group","q","pinned"].filter(k=>opts[k]).map(k=>[k,opts[k]])) : {};
    state.filters.set(key,initial);
  }
  return state.filters.get(key);
}
function projectName(repo) { return state.projects.find(p=>p.repo===repo)?.name || repo; }
function repositoryOptions() {
  return state.projects.map(project => [project.repo, project.name]);
}
function agentOptions() { return state.agentOptions.map(agent => [agent.id, agent.name]); }
function filterRepo(filters) { return select("repo", "Project", [["", "All projects"], ...repositoryOptions()], filters.repo); }

function banner(data) {
  if (!data.repositories.length) return panel("Connect a repository",
    `<div class="panel-content">${empty("Your workspace is empty", "Connect a local checkout or a GitHub repository to see tasks, agents, and artifacts.",
    viewAnchor("Open repository settings", "settings"))}</div>`);
  if (!data.projects.length) return panel("Repository setup",
    `<div class="panel-content">${empty("No project definitions indexed", "Sync a repository containing .aiagentpm/project.md, or check diagnostics for the files to repair.",
    viewAnchor("View diagnostics", "settings"))}</div>`);
  return "";
}
function stat(label, value, symbol, tone = "") {
  return `<article class="kpi"><span class="kpi-icon ${tone}">${icon(symbol)}</span><div><strong>${num(value)}</strong><small>${escape(label)}</small></div></article>`;
}
function pendingNote({unsynced:count, proposals}) {
  if (!count) return "";
  const rows = proposals.map(p=>`<div class="reminder">
    ${badge(p.status,p.status==="failed" || p.status==="conflict" ? "red" : "amber")}
    ${p.name ? recordButton(p.name,"task",p.repo,p.task_id) : text(p.task_id)}
    <small>${projectTag(p.repo,projectName(p.repo))}</small></div>`);
  return `<div class="notice warning sync-notice">${num(count)} ${count === 1 ? "decision" : "decisions"} awaiting sync.
    ${viewAnchor("Review pending decisions","settings")}${rows.join("")}</div>`;
}
function artifactCard(artifacts) {
  const rows = artifacts.map(artifact => cardItem({name:artifact.title,
    meta:[artifact.project_name, humanize(artifact.kind)].filter(Boolean).join(" · "),
    symbol:"file", action:"open-artifact", attrs:recordAttrs(artifact.repo, artifact.id), repo:artifact.repo}));
  return panel("Important artifacts", compactList(rows, "No important artifacts yet", "Review-ready and flagged outputs appear here."),
    viewAnchor("All artifacts", "artifacts"));
}
function workspaceUpdates(data) {
  return `<div id="home-updates" class="stack" ${data.artifacts.length || data.reports.length?"":"hidden"}>${reportPanel(data.reports)}
    ${data.artifacts.length?artifactCard(data.artifacts):""}</div>`;
}
function defaultTaskStatus(repo,filters) {
  return repo || filters.human || filters.overdue || filters.pinned ? "open" : "attention";
}
function taskPanel(repo) {
  const filters = filterState();
  const dateFields = [["created", "Created"], ["due", "Due"], ["handoff", "Handoff"]];
  const chips = [["human","Needs me"],["overdue","Overdue"],["pinned","Bookmarks"]].filter(([key])=>filters[key]);
  return `<section class="panel" aria-label="Tasks">
    ${!repo ? `<header class="panel-head"><h2>Tasks</h2>${viewAnchor("All open tasks","home",{status:"open"})}</header>` : ""}
    ${chips.length ? `<div class="chip-row">${chips.map(([,label])=>badge(label,"green")).join("")}${button("Reset","clear-filters","close")}</div>` : ""}
    <form id="task-filters" class="filters" role="search" ${attr("route",keyForRoute())}>
      ${repo ? "" : filterRepo(filters)}
      ${select("status", "Task status", [...(repo ? [] : [["attention","Needs me or blocked"]]),["open","Open tasks"], ["all","All statuses"], ...state.facets.task_statuses], filters.status || defaultTaskStatus(repo,filters))}
      ${searchInput("Search tasks", filters.q)}
      ${select("sort", "Sort tasks", [["", "Recommended"], ["priority","Priority first"], ["due","Due date"], ["handoff","Handoff date"], ["created","Creation date"], ["updated","Last updated"]], filters.sort)}
      <details class="advanced" ${filters.advanced ? "open" : ""}><summary>${icon("filter")} More filters ${icon("down")}</summary>
        <div class="advanced-grid">
          ${select("priority", "Priority", [["", "All priorities"], "P0", "P1", "P2", "P3"], filters.priority, true)}
          ${select("kind", "Task type", [["","All types"], ...state.facets.task_kinds], filters.kind, true)}
          ${select("agent", "Agent", [["","All agents"], ...agentOptions()], filters.agent, true)}
          ${dateFields.map(([key,label]) => field(key + "_from", label + " from", "date", filters[key + "_from"]) +
            field(key + "_to", label + " through", "date", filters[key + "_to"])).join("")}
          <label class="field-check"><input type="checkbox" name="overdue" value="1" ${filters.overdue ? "checked" : ""}> Overdue only</label>
          <label class="field-check"><input type="checkbox" name="human" value="1" ${filters.human ? "checked" : ""}> Human action</label>
          <label class="field-check"><input type="checkbox" name="pinned" value="1" ${filters.pinned ? "checked" : ""}> Bookmarked</label>
          ${button("Clear filters", "clear-filters")}
        </div>
      </details>
    </form>
    <div id="task-list" aria-live="polite">${loading()}</div></section>`;
}
function dueDate(task) {
  const when = task.due_at || task.handoff_at;
  const overdue = task.due_at && new Date(task.due_at) < new Date() && !["completed","cancelled"].includes(task.status);
  const today = when && new Date(when).toDateString() === new Date().toDateString();
  return `<div class="task-due${overdue ? " overdue" : ""}">
    ${overdue ? '<strong>Overdue</strong> ' : ""}
    <time ${when ? `datetime="${escape(when)}" title="${escape(dateLabel(when, true))}"` : ""}>${today && !overdue ? "Today" : escape(dateLabel(when))}</time></div>`;
}
function taskRow(task) {
  const write = (task.writes || [])[0];
  const isDone = ["completed","cancelled"].includes(task.status);
  const statuses = [
    task.human_action ? badge("Human action", "human") : badge(task.status, task.status === "blocked" ? "amber" : ""),
    task.pending_follow_up ? badge("Unconfirmed","amber") : "",
    write ? badge(write.status, write.status === "failed" || write.status === "conflict" ? "red" : "amber") : ""
  ].filter(Boolean);
  return `<div class="task-row" role="listitem">
    <label class="complete-cell"><span class="sr-only">${isDone ? "Reopen" : "Complete"} ${escape(task.title)}</span>
      <input type="checkbox" data-action="toggle-task" ${recordAttrs(task.repo, task.id)}
        ${attr("human", task.human_action)} ${task.pending_follow_up ? "disabled" : ""} ${isDone ? "checked" : ""}></label>
    <div class="task-main"><button type="button" class="task-link" data-action="open-task" ${recordAttrs(task.repo, task.id)}>${escape(task.title)}</button>
      <small class="task-context">${[task.personal?.pinned ? "★" : "",task.agent_name,
        humanize(task.action_type || task.kind),task.artifact_count ? num(task.artifact_count)+" linked" : ""].filter(Boolean).map(escape).join(" · ")}</small></div>
    <div class="task-project"><a href="${escape(pageUrl("project", {repo:task.repo}))}">${projectTag(task.repo,task.project_name)}</a></div>
    <div class="task-status"><span class="sr-only">Status</span>${statuses.join("")}</div>
    <div class="task-priority">${badge(task.priority, task.priority.toLowerCase())}</div>${dueDate(task)}</div>`;
}
function pageOptions(id, scope) {
  return {page:listPages.get(scope)?.get(id) || 1, limit:listSizes.get(id) || pageSizes[0]};
}
function setPage(id, scope, page) {
  if (!listPages.has(scope)) listPages.set(scope, new Map());
  listPages.get(scope).set(id, page);
}
function lastPage(total, limit) {
  return Math.max(1, Math.ceil(total / limit));
}
function paginatedBody(label, result, body) {
  const {page, limit, total} = result;
  if (total <= pageSizes[0]) return body;
  const first = total ? (page - 1) * limit + 1 : 0;
  const last = Math.min(page * limit, total);
  const range = num(first) + (first === last ? "" : "–" + num(last));
  return `<div class="list-pagination">
    <label>Items per page <select name="page-size" aria-label="Items per page for ${escape(label)}">
      ${pageSizes.map(size => `<option ${size === limit ? "selected" : ""}>${size}</option>`).join("")}</select></label>
    <div class="cluster"><span aria-live="polite">${range} of ${num(total)}</span>
      ${page > 1 ? button("Previous", "page", "", "", attr("page", page - 1)) : ""}
      ${page < lastPage(total, limit) ? button("Next", "page", "", "", attr("page", page + 1)) : ""}</div>
    </div>${body}`;
}
function listContainer(id, scope, body) {
  return `<div id="list-${id}" class="paginated-list" tabindex="-1" ${attr("list",id)} ${attr("scope",scope)}>${body}</div>`;
}
function pagedList(id, label, items, renderItems, scope = keyForRoute()) {
  if (!items.length) return renderItems(items);
  const draw = () => {
    const {page, limit} = pageOptions(id, scope);
    const current = Math.min(page, lastPage(items.length, limit));
    if (current !== page) setPage(id, scope, current);
    const start = (current - 1) * limit;
    return paginatedBody(label, {page:current, limit, total:items.length}, renderItems(items.slice(start, start + limit)));
  };
  localLists.set(id, {scope, draw});
  return listContainer(id, scope, draw());
}
function pagedTable(id, label, headers, rows, message, overview = false) {
  return pagedList(id, label, rows, visible => table(headers, visible, message, overview ? humanize(label) : ""));
}
async function requestPage(id, scope, filters) {
  const options = pageOptions(id, scope);
  const result = await request(id, {...filters, ...options});
  const corrected = lastPage(result.total, options.limit);
  return options.page > corrected ? request(id, {...filters, ...options, page:corrected}) : result;
}
let listingVersion = 0;
async function updateTaskList(repo) {
  const target = $("#task-list");
  if (!target) return;
  const sequence = ++listingVersion;
  const scope = keyForRoute();
  const marker = state.render;
  const filters = filterState();
  const opts = {...filters, repo:repo || filters.repo, offset:new Date().getTimezoneOffset()};
  delete opts.advanced;
  if ((opts.status || defaultTaskStatus(repo,filters)) === "attention") {
    delete opts.status;
    opts.attention = 1;
  }
  try {
    const result = await requestPage("tasks", scope, opts);
    if (marker !== state.render || sequence !== listingVersion || !target.isConnected) return;
    setPage("tasks", scope, result.page);
    const rows = result.items;
    const body = rows.length ? `<div class="task-header" aria-hidden="true"><span></span><span>Task</span>
        <span>Project</span><span>Status</span><span>Priority</span><span>Due / handoff</span></div><div role="list">${rows.map(taskRow).join("")}</div>` :
        opts.attention && !filters.q && !filters.priority && !filters.kind && !filters.agent ?
        empty("No matching requests or blockers","Open tasks continue independently.") :
        empty(filters.human ? "No pending human actions" : "No tasks to show", "Adjust the filters or choose another project.");
    target.innerHTML = listContainer("tasks", scope, paginatedBody("tasks", result, body));
  } catch (error) {
    if (marker === state.render && sequence === listingVersion && target.isConnected) target.innerHTML = errorBox(error);
  }
}
const HOME_GOALS = 3;
function goalLine(goal, repo, key) {
  goalRecords.set(repo + "/" + key,goal);
  const late = goal.due_at && Date.parse(goal.due_at) < Date.now();
  const facts = [goal.due_at ? (late ? "was due " : "due ") + dateLabel(goal.due_at) : "",goal.owner || ""].filter(Boolean);
  return `<li>${recordButton(goal.title,"goal",repo,key)}
    ${goal.status==="proposed" ? badge("proposed") : ""}${late ? badge("Past due","amber") : ""}
    ${goal.progress_percent != null ? `<span class="goal-meter"><progress max="100" value="${goal.progress_percent}" aria-label="Progress toward ${escape(goal.title)}"></progress>${num(goal.progress_percent)}%</span>` : ""}
    ${facts.length ? `<small class="muted">${facts.map(escape).join(" · ")}</small>` : ""}</li>`;
}
function goalsPanel(projects) {
  if (!projects.length) return "";
  const active = projects.filter(project => project.items.length);
  const quiet = projects.filter(project => !project.items.length);
  const rows = active.map(project => `<li class="report goal-project">
    <div class="report-head"><span>${repoDot(project.repo)}${viewAnchor(project.name,"project",{repo:project.repo,tab:"goals"},"chevron")}</span>
      ${project.achieved ? `<small class="muted">${num(project.achieved)} achieved</small>` : ""}</div>
    <ul class="goal-items">${project.items.slice(0,HOME_GOALS).map((goal,index) => goalLine(goal,project.repo,goal.id || "_home-"+index)).join("")}</ul>
    ${project.items.length > HOME_GOALS ? viewAnchor(num(project.items.length-HOME_GOALS)+" more","project",{repo:project.repo,tab:"goals"}) : ""}</li>`);
  const none = quiet.length ? `<p class="small muted goal-none">No active goals in ${quiet.map(project =>
    `<a class="text-link" href="${escape(pageUrl("project",{repo:project.repo,tab:"goals"}))}">${projectTag(project.repo,project.name)}</a>`).join(", ")}.</p>` : "";
  return panel("Goals",`<ul class="report-list">${rows.join("")}</ul>${none}`,viewAnchor("All goals","goals"),
    "Open goals from each project file.");
}
const homeNotes = data => attentionBar(data)+checkPanel(data.checks)+githubPanel(data.github)+pendingNote(data)+rejectedNote(data.rejected,projectName)+reminders(data.review,projectName);
let homeTimer;
const CHECKS = {failing:["Checks failing","red"], pending:["Checks running","amber"], passing:["Checks passed","green"], unknown:["Checks unavailable",""], none:["No conclusive checks",""]};
function githubPanel(items = []) {
  if (!items.length) return "";
  const rows = items.flatMap(item => [
    ...item.runs.map(run => ({rank:0, html:`<li class="report"><div class="report-head"><span>${projectTag(item.repo,projectName(item.repo))}</span>${badge("CI failing","red")}</div>
      <p>${external(run.url,run.name+" on "+run.branch) || escape(run.name)}</p></li>`})),
    ...item.pulls.map(pull => {
      const [label,tone] = CHECKS[pull.checks] || [];
      return {rank:pull.checks === "failing" ? 1 : 2, html:`<li class="report"><div class="report-head"><span>${projectTag(item.repo,projectName(item.repo))}</span>${label ? badge(label,tone) : ""}</div>
        <p>${external(pull.url,"#"+pull.number+" "+pull.title) || escape(pull.title)}</p><small class="muted">${escape(pull.author)}</small></li>`};
    }),
    ...(item.error ? [{rank:-1, html:`<li class="report"><p class="small muted">${projectTag(item.repo,projectName(item.repo))} ${escape(item.error)}</p></li>`}] : [])
  ]).sort((a,b) => a.rank-b.rank);
  const more = rows.length-12;
  return `<div id="github-activity">${panel("Pull requests and CI",`<ul class="report-list">${rows.slice(0,12).map(row => row.html).join("")}</ul>${more > 0 ? `<p class="panel-content small muted">${num(more)} more in each project’s status.</p>` : ""}`,"",
    "Open pull requests and failing workflows on GitHub.")}</div>`;
}
function githubFacts(item) {
  if (!item.github_url) return [];
  const data = item.github;
  if (!data) return [["Pull requests and CI",'<span class="muted">Not checked yet</span>']];
  const pulls = (data.pulls || []).map(pull => {
    const [label,tone] = CHECKS[pull.checks] || [];
    return `<li>${external(pull.url,"#"+pull.number+" "+pull.title) || escape(pull.title)} ${pull.draft ? badge("Draft") : ""} ${label ? badge(label,tone) : ""}</li>`;
  });
  const runs = (data.runs || []).map(run => `<li>${external(run.url,run.name+" on "+run.branch) || escape(run.name)} ${badge("CI failing","red")}</li>`);
  const none = data.error ? "Unavailable" : "None open";
  return [
    ["Pull requests",pulls.length ? `<ul class="fact-list">${pulls.join("")}</ul>` : `<span class="muted">${none}</span>`],
    ["CI",runs.length ? `<ul class="fact-list">${runs.join("")}</ul>` : `<span class="muted">${data.error ? "Unavailable" : "No failing workflows"}</span>`],
    ...(data.error ? [["GitHub access",escape(data.error)]] : [])];
}
function branchFact(item) {
  const online = item.github?.branches, local = item.local_branches;
  const parts = [local == null ? "" : escape(num(local)+" local"),
    online == null ? "" : external(item.github_url+"/branches",num(online)+" on GitHub")].filter(Boolean);
  return ["Branches",parts.join(" · ")];
}
async function openSetup(repo,instructions = false,preview = null) {
  const marker = ++renderDetail;
  activeDetail = null;
  detail.innerHTML = drawerHead("Set up repository") + `<div class="drawer-body">${loading()}</div>`;
  displayDialog();
  const body = () => $(".drawer-body",detail);
  try {
    const plan = preview || await request("setup",{repo,instructions:instructions ? 1 : 0});
    if (marker !== renderDetail) return;
    if (!plan.needed) { body().innerHTML = notice("This repository is already set up."); return; }
    body().innerHTML = `<form id="setup-form" class="forms" data-repo="${escape(repo)}" data-digest="${escape(plan.digest)}">
      <p class="wide"><strong>${escape(plan.name)}</strong></p>
      <p class="wide">${plan.found.length ? "Found "+escape(plan.found.join(", "))+". " : ""}These changes go to the ${escape(plan.target)}. Existing files are not overwritten.</p>
      ${plan.files.map(file => `<details class="wide"><summary>${file.action === "append" ? "Add a line to " : "Create "}<code>${escape(file.path)}</code></summary><pre>${escape(file.content)}</pre></details>`).join("")}
      <label class="field-check wide"><input type="checkbox" name="instructions" ${instructions ? "checked" : ""}> Also ask agents to record their work, with one line in AGENTS.md</label>
      ${plan.note ? `<p class="wide small">${escape(plan.note)}</p>` : ""}
      ${plan.public ? `<label class="field-check wide"><input type="checkbox" name="allow_public" required> This repository may be public. Anyone who can read it will see these files.</label>` : ""}
      <div class="cluster wide"><button type="submit" class="button primary">${icon("check")} Set up</button>
        <span id="action-feedback" class="muted small" role="status"></span></div></form>`;
  } catch (error) { if (marker === renderDetail) body().innerHTML = errorBox(error); }
}
function scheduleAttention(data) {
  clearTimeout(homeTimer);
  if (!data.next_refresh) return;
  const delay = Date.parse(data.next_refresh) - Date.parse(data.review.now);
  homeTimer = setTimeout(async () => {
    if (state.route.name!=="home") return;
    try {
      await refreshHomeSummary();
      if (state.route.name==="home") await updateTaskList();
    } catch (error) { feedback(error.message,true); }
  },Math.min(2147483647,Math.max(1000,delay+200)));
}
async function home() {
  const marker = state.render;
  const data = await request("home");
  if (marker !== state.render) return;
  state.projects = data.projects;
  scheduleAttention(data);
  content.innerHTML = title(views.home) +
    (banner(data) || `<div id="home-pending">${homeNotes(data)}</div>
      <div class="stack"><div class="home-row">${taskPanel()}<div id="home-goals">${goalsPanel(data.goals)}</div></div>
      ${workspaceUpdates(data)}</div>`);
  await updateTaskList();
}
async function refreshHomeSummary() {
  const target = $("#home-updates");
  if (!target) return;
  const data = await request("home");
  if (!target.isConnected) return;
  scheduleAttention(data);
  $("#home-pending").innerHTML = homeNotes(data);
  $("#home-goals").innerHTML = goalsPanel(data.goals);
  target.outerHTML = workspaceUpdates(data);
}

function projectList(items) {
  return table(["Project","Open tasks","Human actions","Agents","Scheduled agents","Agent issues","Important artifacts","Recent activity","Sync status","Last sync"],
    items.map(project => [
      `<a class="row-link" href="${escape(pageUrl("project",{repo:project.repo}))}">${projectTag(project.repo,project.name)}</a>`,
      num(project.open_tasks),num(project.human_tasks),num(project.agents),num(project.scheduled_agents),
      num(project.agent_issues),num(project.important_artifacts),dateLabel(project.recent_activity,true),
      repositoryStatus(project.repository),dateLabel(project.repository.synced_at,true)
    ]),undefined,"Project overview");
}
function repositorySetup(setup) {
  if (!setup.length) return "";
  return panel("Connected repositories needing attention", pagedList("setup", "repositories needing attention", setup, items => `<ul class="setup-list">${items.map(repo => {
    const needsSetup = ["missing_project","invalid_project"].includes(repo.setup_state);
    const repair = repo.setup_state === "invalid_project";
    const syncIssue = repo.setup_state === "unavailable";
    const status = {
      missing_project:"Setup required", invalid_project:"Project file invalid", unavailable:"Sync issue"
    }[repo.setup_state] || "Waiting for first sync";
    const description = {
      missing_project:"Missing .aiagentpm/project.md.",
      invalid_project:"Sync works, but .aiagentpm/project.md has an error, so this project's agents, tasks and goals are hidden until it is fixed.",
      unavailable:"Open Settings for the sync error and check repository access."
    }[repo.setup_state] || "Run the first sync to check this repository's configuration.";
    const nextStep = repair ?
      "Give this prompt to your project agent. It fixes only the listed problems; then sync this repository." :
      repo.kind === "github" ?
      "Have your project agent prepare the setup. Merge the files into the tracked branch, then sync this repository." :
      "Have your project agent set up the files in this checkout, then sync this repository.";
    const problems = repo.problems?.length ? `<ul class="setup-problems">${repo.problems.map(problem => `<li><code>${text(problem)}</code></li>`).join("")}</ul>` : "";
    return `<li class="setup-record">
      <div class="setup-record-head"><div class="stack">
        <div class="cluster"><h3 class="wrap">${text(repo.name)}</h3>${badge(status,syncIssue ? "red" : "amber")}</div>
        <p>${escape(description)}${repo.kind === "github" && repo.branch ? ` Tracked branch <code>${text(repo.branch)}</code>.` : ""}</p>
        ${problems}
      </div><div class="cluster">
        ${syncIssue || repair ? viewAnchor("View diagnostics","settings") : ""}
        ${needsSetup && !repair ? button("Set up","setup-repo","plus","primary",attr("repo",repo.id)) : ""}
        ${button("Sync repository","sync-repo","refresh","",attr("repo",repo.id))}
      </div></div>
      ${needsSetup ? `<details class="setup-instructions"${repair ? " open" : ""}><summary>What to tell your project agent</summary>
          <p>${nextStep}</p><div class="cluster">${button("Copy agent prompt","copy-setup","copy")}</div>
          <pre>${escape(repair ? repairPrompt(repo) : setupPrompt(repo))}</pre></details>` : ""}
    </li>`;
  }).join("")}</ul>`));
}
function projectDirectory(data) {
  const setup = repositorySetup(data.setup);
  const projects = data.projects.length ? `<div class="panel">${pagedList("projects", "projects", data.projects, projectList)}</div>` :
    data.configured_count ? panel("Projects",empty("No projects match this search","Clear the search to see configured projects.")) :
    !setup ? panel("Repositories",empty("No repositories connected","Connect a repository to set up your first project.",
      viewAnchor("Repository settings","settings"))) : "";
  return `<div class="stack">${setup}${projects}</div>`;
}
async function projects(marker) {
  const filters = filterState();
  content.innerHTML = title("Projects", "",
    button("Agent instructions","show-instructions","file") + `<a class="button primary" href="/settings">${icon("plus")} Connect repository</a>`) +
    `<form class="filters" id="view-filters" ${attr("route",keyForRoute())}>${searchInput("Search projects", filters.q)}
      ${select("sort","Sort projects",[["name","Name"],["open_tasks","Open tasks"],["human_tasks","Human actions"],["agents","Agents"],["recent_activity","Recent activity"]],filters.sort || "name")}
    </form><div id="view-data">${loading()}</div>`;
  await updateView(marker);
}
const projectTabs = {overview:"Overview", goals:"Goals", tasks:"Tasks", agents:"Agents", tools:"Tools & access", artifacts:"Artifacts", results:"Results", settings:"Settings"};
async function project(marker, opts) {
  const item = await request("project", {repo:opts.repo});
  if (marker !== state.render) return;
  projectRecords.set(item.repo,item);
  // "resources" is the earlier name of the settings tab. Keep old links working.
  const tab = opts.tab === "resources" ? "settings" : Object.hasOwn(projectTabs, opts.tab) ? opts.tab : "overview";
  content.innerHTML = title(item.name, tab === "overview" ? item.description : "",
    viewAnchor("All projects", "projects"), item.repo) +
    `<nav class="subnav" aria-label="Project sections">${Object.entries(projectTabs).map(([key, name]) =>
      `<a href="${escape(pageUrl("project", {repo:opts.repo, tab:key}))}" ${key === tab ? 'aria-current="page"' : ""}>${name}</a>`).join("")}</nav>
      <div id="project-data"></div>`;
  const target = $("#project-data");
  if (tab === "tasks") { target.innerHTML = taskPanel(opts.repo); await updateTaskList(opts.repo); return; }
  if (tab === "agents") { agentsView(target, opts.repo); await updateView(marker); return; }
  if (tab === "tools") { toolsView(target, opts.repo); await updateView(marker); return; }
  if (tab === "artifacts") { artifactsView(target, opts.repo); await updateView(marker); return; }
  if (tab === "results") { performanceView(target, opts.repo); await updateView(marker); return; }
  if (tab === "goals" || tab === "overview") {
    const data = await request("goals",{repo:opts.repo});
    if (marker !== state.render) return;
    if (tab === "goals") {
      target.innerHTML = panel("Project goals",goalList(data.items,item.repo));
      return;
    }
    const summary = item.summary;
    target.innerHTML = `<div class="stack">${panel("Project status",`<div class="panel-content status-columns"><div>${facts([
      ["Open tasks",viewAnchor(num(summary.open_tasks),"project",{repo:item.repo,tab:"tasks"})],
      ["Human actions",viewAnchor(num(summary.human_tasks),"home",{repo:item.repo,human:1})],
      ["Recent changes",viewAnchor("View timeline","activity",{repo:item.repo,mode:"timeline"})],
      branchFact(item),
      ...githubFacts(item),
      ["Agents",`${num(summary.agents)} · ${num(summary.scheduled_agents)} scheduled`],
      ["Agent issues",viewAnchor(num(summary.agent_issues),"agents",{repo:item.repo,health:"issues"})],
      ["Important artifacts",viewAnchor(num(summary.important_artifacts),"artifacts",{repo:item.repo,important:1})],
      ["Recent activity",dateLabel(summary.recent_activity,true)]])}</div>${quickLinks(item)}</div>`)}
      ${panel("Goals",goalList(data.items.slice(0,3),item.repo,true),
        viewAnchor("All goals","project",{repo:item.repo,tab:"goals"}))}</div>`;
    return;
  }
  target.innerHTML = `<div class="stack">` + panel("Resources", `<div class="panel-content stack">${facts([
    ["Repository", repositoryLink(item.repository)],
    ["Website", external(item.website, "Open website")],
    ["Dev server", devServer(item.repository.profile)], ["Links", profileLinks(item.repository.profile)],
    ["Time zone", text(item.timezone)], ["Last sync", dateLabel(item.repository.synced_at, true)]])}
    ${descriptionContext(item)}
    ${item.resources?.length ? pagedList("resources","project resources",item.resources, items =>
      `<div class="stack">${items.map(resource => targetLink(resource,item.repo)).join("")}</div>`) : ""}</div>`) +
    profileForm(item) + `</div>`;
  if (opts.edit === "links") {
    $("#profile-form").scrollIntoView({block:"start"});
    $('#profile-form input[name="port"]').focus({preventScroll:true});
  }
}
// The overview's second column: GitHub, the dev server and saved links, with a shortcut to change them.
function quickLinks(item) {
  const profile = item.repository.profile || {};
  const saved = profile.links || [];
  const own = [devServer(profile), ...saved.map(link => external(link.url,link.label))].filter(Boolean);
  const known = item.github_url && !saved.some(link => link.url.replace(/\/$/,"") === item.github_url);
  const links = [known ? external(item.github_url,"GitHub") : "", ...own].filter(Boolean);
  const edit = pageUrl("project",{repo:item.repo,tab:"settings",edit:"links"});
  return `<section class="quick-links" aria-labelledby="quick-links-title"><h3 id="quick-links-title">Links</h3>
    ${links.length ? `<ul>${links.map(link => `<li>${link}</li>`).join("")}</ul>` : ""}
    ${own.length ? `<a class="text-link inline" href="${escape(edit)}">Edit links ${icon("arrow")}</a>` :
    `<a class="button wrap" href="${escape(edit)}">${icon("plus")}Add server port, websites, social profiles and other links</a>`}</section>`;
}
// Display preferences and links stay in this installation. They are never written to the repository.
const LINK_LABELS = ["Website","Production","Staging","Documentation","Status page","Analytics","App store","GitHub","X","LinkedIn",
  "Bluesky","Mastodon","YouTube","Instagram","TikTok","Facebook","Discord","Newsletter"];
function devServer(profile = {}) {
  return profile.port ? external(`http://localhost:${profile.port}/`,`localhost:${profile.port}`) : "";
}
function profileLinks(profile = {}) {
  const links = (profile.links || []).map(link => external(link.url,link.label)).filter(Boolean);
  return links.length ? `<span class="link-list">${links.join("")}</span>` : "";
}
function linkRow(link = {}) {
  return `<div class="link-row">${field("link_label","Label","text",link.label || "",'list="link-labels" maxlength="80" placeholder="Website, X, LinkedIn…"')}
    ${field("link_url","Address","url",link.url || "",'maxlength="2048" placeholder="https://"')}
    <button type="button" class="icon-button" data-action="remove-profile-link" aria-label="Remove link">${icon("close")}</button></div>`;
}
function markSwatch() {
  const value = $("#profile-color").value.toLowerCase();
  document.querySelectorAll(".swatch").forEach(swatch => swatch.setAttribute("aria-pressed",String(swatch.dataset.color === value)));
}
function profileForm(item) {
  const profile = item.repository.profile || {};
  const color = repoColor(item.repo) || item.repository.color || state.palette[0] || "#3ee0ff";
  const swatches = state.palette.map(value => `<button type="button" class="swatch" data-action="pick-color" data-color="${escape(value)}"
    data-repo-color="swatch-${escape(value.slice(1))}" aria-label="Use ${escape(value)}" aria-pressed="${value === color}"></button>`).join("");
  const custom = profile.name || "";
  return panel("Name, color and links",`<form id="profile-form" class="panel-content profile-form" ${attr("repo",item.repo)}>
    <div class="field profile-name"><label for="profile-name">Display name</label>
      <input id="profile-name" name="name" type="text" maxlength="120" value="${escape(custom)}" placeholder="${escape(item.source_name)}" aria-describedby="profile-name-help">
      <small id="profile-name-help" class="muted">From .aiagentpm/project.md: ${text(item.source_name)}. Leave empty to use it.</small></div>
    <div class="profile-grid">
      <div class="field"><label for="profile-color">Color</label><div class="color-field">
        <input id="profile-color" name="color" type="color" value="${escape(color)}">
        <div class="swatches" role="group" aria-label="Logo colors">${swatches}</div></div></div>
      ${field("port","Local dev server port","number",profile.port ?? "",'min="1" max="65535" step="1" inputmode="numeric" placeholder="3000"')}
    </div>
    <fieldset class="link-fieldset"><legend>Websites, social profiles and other links</legend>
      <div id="profile-links" class="stack">${(profile.links || []).map(linkRow).join("")}</div>
      ${button("Add link","add-profile-link","plus")}</fieldset>
    <datalist id="link-labels">${LINK_LABELS.map(label => `<option value="${escape(label)}"></option>`).join("")}</datalist>
    <div class="cluster"><button type="submit" class="button primary">Save</button><span id="action-feedback" class="small muted" role="status"></span></div>
  </form>`,"","Saved only in this aiagent.pm installation. Nothing is written to the repository.");
}

function descriptionContext(item) {
  const cached = item.github_metadata || {};
  const source = item.description_source === "project" ? ".aiagentpm/project.md" : item.description_source === "github" ? "GitHub About" : "Unknown";
  return `<div class="description-context"><div class="small muted">Description source: ${escape(source)}${item.repository.url ?
    ` · GitHub last refreshed: ${cached.fetched_at ? escape(dateLabel(cached.fetched_at,true)) : "Never"}` : ""}</div>
    ${item.repository.url ? button("Refresh GitHub description","refresh-metadata","refresh","",attr("repo",item.repo)) : ""}
    ${cached.error ? `<p class="small muted">${escape(cached.error)}${cached.fetched_at ? " The last saved description is retained." : ""}</p>` : ""}</div>`;
}
function goalList(items, repo, summary = false) {
  if (!items.length) return empty("No goals recorded","Project goals appear here when documented in the project file.");
  const rows = items.map((goal,index) => {
    const id = goal.id || "_legacy-" + index;
    goalRecords.set(repo + "/" + id,goal);
    return [recordButton(goal.title,"goal",repo,id),badge(goal.status),
      goal.progress_percent == null ? "—" : `${num(goal.progress_percent)}%`,text(goal.owner),dateLabel(goal.due_at)];
  });
  const draw = visible => table(["Goal","Status","Progress","Owner","Target date"],visible,undefined,"Project goals");
  return summary ? draw(rows) : pagedList("goals","project goals",rows,draw);
}
function goalDetail(goal, repo) {
  const progress = goal.progress_percent;
  const links = kind => goal[kind + "s"].map(record => record.missing ?
    `<span class="muted wrap">${text(record.id)} · Not indexed</span>` : button(record.title,"open-" + kind,"","",recordAttrs(repo,record.id))).join("");
  return drawerHead(goal.title,projectRecords.get(repo)?.name) + `<div class="drawer-body stack">
    <div class="cluster">${badge(goal.status)}</div>
    ${goal.description ? `<p class="wrap">${text(goal.description)}</p>` : ""}
    ${goal.success_criteria ? `<section><h3>Success criteria</h3><p class="wrap">${text(goal.success_criteria)}</p></section>` : ""}
    ${progress != null ? `<div class="goal-progress"><progress max="100" value="${progress}" aria-label="Progress toward ${escape(goal.title)}"></progress><strong>${num(progress)}%</strong></div>` :
      '<p class="muted">Progress unknown.</p>'}
    ${goal.target_met === true ? '<p class="small">Target met in recorded data.</p>' : ""}
    ${facts([["Owner",text(goal.owner || "Unknown")],["Target date",goal.due_at ? escape(dateLabel(goal.due_at,true)) : "Unknown"],
      ["Metric",goal.metric_details ? text(goal.metric_details.label) : ""],
      ["Recorded value",goal.metric_details ? `${num(goal.current_value)} ${text(goal.metric_details.unit)}` : ""],
      ["Target",goal.target != null ? escape((goal.comparison === "at_most" ? "At most " : "At least ") + num(goal.target)) : ""],
      ["Baseline",goal.baseline != null ? num(goal.baseline) : ""],
      ["Last observation",goal.metric_details ? (goal.observed_at ? escape(dateLabel(goal.observed_at,true)) : "Unknown") : ""]])}
    ${goal.tasks?.length ? `<section><h3>Linked tasks</h3><div class="cluster">${links("task")}</div></section>` : ""}
    ${goal.artifacts?.length ? `<section><h3>Linked artifacts</h3><div class="cluster">${links("artifact")}</div></section>` : ""}
    ${goal.evidence?.length ? `<section><h3>Evidence</h3><div class="stack">${goal.evidence.map(target => targetLink(target,repo)).join("")}</div></section>` : ""}
    <p class="small muted">${goal.legacy ? "Tracking details are unknown." : "The project lead records the status. Progress uses all indexed observations."}</p></div>`;
}


function agentsView(target, repo) {
  const filters = filterState();
  target.innerHTML = (repo ? "" : title("Agents")) +
    `<section class="panel"><header class="panel-head"><h2>Agent directory</h2></header>
    <form id="view-filters" class="filters" ${attr("route",keyForRoute())}>${repo ? "" : filterRepo(filters)}${select("platform","Platform",[["","All platforms"],...state.facets.platforms.map(v => [v,v])],filters.platform)}
      ${select("health","Reporting status",[["","All reporting states"],["issues","Agents to check"],...Object.entries(state.facets.health)],filters.health)}
      ${select("group","Team or swarm",[["","All teams and swarms"],...state.facets.groups.map(g=>[g,g])],filters.group)}
      ${searchInput("Search agents",filters.q)}</form><div id="view-data">${loading()}</div></section>`;
}
function cronLabel(schedule = {}) {
  const modes = Array.isArray(schedule.modes) ? schedule.modes.filter(mode=>mode?.cron) : [];
  return [schedule.timezone,schedule.cron,...modes.map(mode=>[mode.name,mode.cron].filter(Boolean).join(": "))].filter(Boolean).join(" · ");
}
function reportingBadge(health) {
  return badge(state.facets.health[health], health === "failed" ? "red" : health === "missed" ? "amber" : health === "normal" ? "green" : "");
}
function agentRuntime(agent) {
  return text([agent.platform,agent.manager,agent.execution && humanize(agent.execution)].filter(Boolean).join(" · "));
}
function agentList(agents) {
  const rows = agents.flatMap(agent => agent.assignments.map(a => {
    const runtime = [a.platform,a.execution === "local" ? "Local" : ""].filter(Boolean).join(" · ");
    const trigger = a.schedule?.type === "scheduled" ? "Scheduled" : "Manual";
    return [`<a class="row-link" href="${escape(pageUrl("agent",{id:agent.id,repo:a.repo}))}">${text(agent.name)}</a>`,
      projectTag(a.repo,a.project_name),text(runtime),dateLabel(a.latest_run?.indexed_time,true),trigger,reportingBadge(a.health)];
  }));
  return pagedTable("agents","agent directory",["Agent","Project","Runtime","Last run","Trigger","Reporting"],rows,
    "Register agents in the project’s .aiagentpm/agents.md or adjust your filters.",true);
}
async function agentDetail(marker, opts) {
  const item = await request("agent",{id:opts.id});
  if (marker !== state.render) return;
  const accessTab = opts.tab === "access";
  const tabs = `<nav class="subnav" aria-label="Agent sections">${[["activity","Activity"],["access","Access"]].map(([tab,label]) =>
    `<a href="${escape(pageUrl("agent",{id:item.id,tab}))}" ${accessTab === (tab === "access") ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>`;
  if (accessTab) {
    content.innerHTML = title(item.name,"Tools and access recorded for this agent",viewAnchor("All agents","agents")) + tabs + '<div id="agent-access"></div>';
    toolsView($("#agent-access"),undefined,item.id);
    await updateView(marker);
    return;
  }
  const selected = item.assignments.find(a => a.repo === opts.repo);
  const assignments = selected ? [selected,...item.assignments.filter(a => a !== selected)] : item.assignments;
  content.innerHTML = title(item.name,item.platform,viewAnchor("All agents","agents")) +
    tabs +
    (item.identity_conflict ? notice("Repository assignments disagree on this agent’s global identity. Review diagnostics.", "warning") : "") +
    `<div class="kpis">${stat("Project assignments",item.assignments.length,"folder")}
      ${stat("Open human actions",item.human_tasks,"people","green")}${stat("Reported runs",item.usage.runs,"bot")}
      ${stat("Reported tokens",item.usage.total_tokens,"chart")}</div>` +
    panel("Assignments",pagedList("assignments","assignments",assignments, items => `<div class="panel-content stack">${items.map(a => `<details class="panel disclosure" ${a === selected || assignments.length === 1 ? "open" : ""}>
      <summary><strong class="wrap">${projectTag(a.repo,a.project_name)}</strong>${reportingBadge(a.health)}${icon("chevron")}</summary>
      <div class="panel-content stack"><div class="cluster">${viewAnchor("Open project","project",{repo:a.repo})}</div>
      ${facts([["Human actions",num(a.human_tasks)],
        ["Status",a.status && a.status !== "active" ? badge(a.status) : ""],
        ["Continues work from",a.succeeds?.length ? text(a.succeeds.join(", ")) : ""],
        ["Agent brief",button("Preview brief","brief","file","",recordAttrs(a.repo,a.id)) + external(a.brief_url,"Open published brief")],
        ["Teams",a.teams?.length ? text(a.teams.join(", ")) : ""],["Swarms",a.swarms?.length ? text(a.swarms.join(", ")) : ""],
        ["Next steps",a.latest_run?.next_steps ? text(a.latest_run.next_steps) : ""],
        ["Role",text(a.role)],["Runtime",agentRuntime(a)],
        ["Skills",a.skills?.length ? text(a.skills.join(", ")) : ""],
        ["Schedule",text(a.schedule?.description || humanize(a.schedule?.type || "manual"))],
        ["Interval / grace",a.schedule?.expected_interval_hours ? escape(a.schedule.expected_interval_hours + " h / " + (a.schedule.grace_minutes || 0) + " min") : ""],
        ["Time zone / cron",escape(cronLabel(a.schedule))],
        ["Last reported",dateLabel(a.latest_run?.indexed_time,true)],["Last success",dateLabel(a.last_success?.indexed_time,true)],
        [a.report_basis==="history" ? "Flagged if silent until" : "Next expected",dateLabel(a.next_report,true)],["Latest report",a.latest_run ? button(a.latest_run.summary || "Open latest run","open-run","","wrap",recordAttrs(a.repo,a.latest_run.id)) : "—"],
        ["Latest artifact",a.latest_artifact ? button(a.latest_artifact.title,"open-artifact","","wrap",recordAttrs(a.repo,a.latest_artifact.id)) : "—"],
        ["Location",external(a.location?.url,"Open agent location") || text(a.location?.description || a.location?.identifier)],
        ["Paths",Array.isArray(a.paths) ? text(a.paths.join(", ")) : ""]])}</div></details>`).join("")}</div>`)) +
    `<div class="section-gap">${panel("Recent activity",pagedTable("activity","recent activity",["Record","Project","Type","Reported","Status"],
      item.activity.map(record => [recordButton(record.title || record.summary || record.id,record.type,record.repo,record.id),
        projectTag(record.repo,record.project_name),escape(humanize(record.type)),dateLabel(record.indexed_time,true),record.status ? badge(record.status) : "—"]),
      "There are no runs, artifacts, or tasks attributed to this agent.",true))}</div>
    <div class="section-gap">${disclosure("Reported usage",`<div class="panel-content">${facts([["Costs",escape(currency(item.usage.costs))],
      ["Input tokens",num(item.usage.input_tokens)],["Output tokens",num(item.usage.output_tokens)],
      ["Cached input",num(item.usage.cached_input_tokens)],["Reasoning tokens",num(item.usage.reasoning_tokens)],
      ["Cost coverage",escape((item.usage.coverage.cost || 0) + " of " + item.usage.runs + " reported runs")]])}</div>`,"agent-usage")}</div>`;
}
function toolsView(target, repo, agent) {
  const filters = filterState();
  target.innerHTML = (repo || agent ? "" : title("Tools & access", "See which tools agents can use and where their credentials are stored.")) +
    `<section class="panel"><header class="panel-head"><h2>Tool inventory</h2></header>
    <form id="view-filters" class="filters" ${attr("route",keyForRoute())}>${repo ? "" : filterRepo(filters)}
      ${agent ? "" : select("agent","Agent",[["","All agents"],...agentOptions()],filters.agent)}${searchInput("Search tools, accounts, or credential locations",filters.q)}</form>
    <div id="view-data">${loading()}</div></section>`;
}
function toolsList(items) {
  if (!items.length) return empty("No tools recorded","Check the project inventory or adjust the filters.");
  items.forEach(item => toolRecords.set(item.repo + "/" + item.id,item));
  return pagedTable("tools","tools",["Tool","Project","Type","Environment","Account"],items.map(item => [
    recordButton(item.name,"tool",item.repo,item.id),projectTag(item.repo,item.project_name),escape(humanize(item.kind)),
    text(item.environment),text(item.account)
  ]),undefined,true);
}
function skillsView(target) {
  const filters = filterState();
  target.innerHTML = title("Skills", "Skill files, described by their own front matter or the project skill registry, and the agents that reference them. Monitoring health shows missing files and descriptions.") +
    `<section class="panel"><header class="panel-head"><h2>Skill library</h2></header>
    <form id="view-filters" class="filters" ${attr("route",keyForRoute())}>${filterRepo(filters)}
      ${select("agent","Agent",[["","All agents"],...agentOptions()],filters.agent)}${searchInput("Search skills",filters.q)}</form>
    <div id="view-data">${loading()}</div></section>`;
}
function skillsList(items) {
  if (!items.length) return empty("No skills recorded","Skills appear when their SKILL.md front matter or the project skill registry describes them. Adjust the filters.");
  return pagedTable("skills","skills",["Skill","Project","Used by","Description"],items.map(item => [
    button(item.name,"preview","","row-link wrap",attr("repo",item.repo)+" "+attr("path",item.path)),
    projectTag(item.repo,item.project_name),
    item.shared ? badge("All agents") : item.agents.map(agent => `<a class="text-link inline" href="${escape(pageUrl("agent",{id:agent.id,repo:item.repo}))}">${escape(agent.name)}</a>`).join(", "),
    text(item.description)
  ]),undefined,true);
}
function artifactsView(target, repo) {
  const filters = filterState();
  target.innerHTML = (repo ? "" : title("Artifacts")) +
    `<section class="panel"><header class="panel-head"><h2>Artifact directory</h2>
      </header><form class="filters" id="view-filters" ${attr("route",keyForRoute())}>
    ${repo ? "" : filterRepo(filters)}${select("kind","Artifact type",[["","All types"],...state.facets.artifact_kinds],filters.kind)}
    ${searchInput("Search artifacts",filters.q)}
    <details class="advanced" ${filters.advanced ? "open" : ""}><summary>${icon("filter")} More filters ${icon("down")}</summary>
      <div class="advanced-grid">${select("status","Artifact status",[["","All statuses"],...state.facets.artifact_statuses],filters.status,true)}
      ${select("agent","Agent",[["","All agents"],...agentOptions()],filters.agent,true)}
      ${field("created_from","Created from","date",filters.created_from)}
      ${field("created_to","Created through","date",filters.created_to)}
      <label class="field-check"><input type="checkbox" name="important" value="1" ${filters.important ? "checked" : ""}> Important only</label>
      ${button("Clear filters","clear-filters")}</div></details></form><div id="view-data">${loading()}</div></section>`;
}
function artifactList(items) {
  return table(["Artifact","Project","Type","Agent","Date","Status"],items.map(a => [
    recordButton(a.title,"artifact",a.repo,a.id),projectTag(a.repo,a.project_name),escape(humanize(a.kind)),text(a.agent_name),
    dateLabel(a.created_at || a.indexed_time),a.status || a.important ? badge(a.status || "important",
      a.status === "needs_review" ? "amber" : a.status === "accepted" ? "green" : "") : "—"
  ]),"Adjust the filters to find other artifacts.","Artifact directory");
}
function performanceView(target, repo) {
  const scope = keyForRoute();
  if (repo && !state.filters.has(scope)) {
    const {opts} = state.route;
    state.filters.set(scope,{...Object.fromEntries(performanceFilters.map(key => [key,opts[key]])),
      advanced:Boolean(opts.model || opts.workflow || opts.channel)});
  }
  const filters = filterState();
  if (!repo && state.route.opts.repo && !filters.repo) filters.repo = state.route.opts.repo;
  const location = repo || filters.repo;
  target.innerHTML = (repo ? "" : title(views.performance, "Test an idea, measure the result and choose what to share with your agents.",
    button("Add idea","add-idea","plus","primary")+`<a id="report-link" class="button" href="/api/report?${params({repo:location})}">${icon("download")} Export HTML</a>`)) +
    `<form id="view-filters" class="filters" ${attr("route",keyForRoute())}>${repo ? "" : filterRepo(filters)}
      ${field("from","From","date",filters.from)}${field("to","Through","date",filters.to)}
      ${select("agent","Agent",[["","All agents"],...agentOptions()],filters.agent,true)}
      <details class="advanced" ${filters.advanced ? "open" : ""}><summary>${icon("filter")} Attribution filters ${icon("down")}</summary>
        <div class="advanced-grid">${field("model","Model","text",filters.model)}${field("workflow","Workflow","text",filters.workflow)}
        ${field("channel","Channel","text",filters.channel)}${button("Clear filters","clear-filters")}</div></details>
    </form><div id="view-data">${loading()}</div>`;
}
function trendChart(rows) {
  if (!rows.length) return empty("No recorded activity", "Reported runs and completions will appear here.");
  const active = rows.slice(-29);
  const start = new Date(active[0].date + "T00:00:00Z");
  const end = new Date(active.at(-1).date + "T00:00:00Z");
  const amount = Math.max(1,(end - start) / 86400000);
  const max = Math.max(1,...active.flatMap(x => [x.runs || 0,x.tasks_completed || 0]));
  const x = when => 36 + ((new Date(when + "T00:00:00Z") - start) / 86400000) * 528 / amount;
  const y = value => 127 - value * 96 / max;
  const datasets = [["runs","run-series","Reported runs"],["tasks_completed","done-series","Completed tasks"]];
  return `<div class="chart"><div class="chart-legend cluster"><span class="inline"><i class="dot slate"></i> Reported runs</span>
    <span class="inline"><i class="dot green"></i> Completed tasks</span></div>
    <svg viewBox="0 0 595 157" role="img" aria-label="Daily reported runs and completed tasks">
      ${[0,max / 2,max].map(tick => `<line class="axis" x1="36" x2="564" y1="${y(tick)}" y2="${y(tick)}"></line>
        <text x="24" y="${y(tick) + 4}" font-size="11" text-anchor="end">${num(tick)}</text>`).join("")}
      ${datasets.map(([key,cls,label]) => `<polyline class="${cls}" points="${active.map(point => x(point.date)+","+y(point[key] || 0)).join(" ")}"></polyline>
        ${active.map(point => `<circle class="${cls}" cx="${x(point.date)}" cy="${y(point[key] || 0)}" r="3.2"><title>${point.date} · ${label} ${num(point[key] || 0)}</title></circle>`).join("")}`).join("")}
      <text x="35" y="149" font-size="11">${formatDay.format(start)}</text>
      ${active.length > 1 ? `<text x="565" y="149" font-size="11" text-anchor="end">${formatDay.format(end)}</text>` : ""}
    </svg></div>`;
}
function bar(label, value, max, suffix = "", repo = "") {
  return `<div class="bar-row"><span>${repoDot(repo)}${escape(label)}</span>
    ${value == null ? '<span class="muted">Unavailable</span>' : `<progress value="${Math.max(0, value)}" max="${Math.max(1,max)}" aria-label="${escape(label)}"></progress>`}
    <span>${num(value)}${suffix ? " " + escape(suffix) : ""}</span></div>`;
}
function outcomePanels(projects) {
  const items = projects.flatMap(project => {
    const metrics = [...project.metrics].sort((a,b) => Number(b.preferred) - Number(a.preferred));
    const metricCard = metrics.length ? panel(project.name + " outcomes", `<div class="panel-content metric-grid">${metrics.map(m =>
      `<article class="outcome"><small>${text(m.label)}</small><strong>${m.value == null ? "—" : m.aggregation === "rate" ? rateFormat.format(m.value) : num(m.value)}</strong>
        <p class="small">${m.value == null ? "Unavailable" : text(m.unit)} · ${num(m.samples)} observations</p>
        <p class="small">${m.unattributed ? num(m.unattributed) + " unattributed · " : ""}${escape(Object.entries(m.quality).map(([key,n]) => n + " " + humanize(key).toLowerCase()).join(" · "))}</p></article>`).join("")}</div>`,"","",project.repo) : "";
    return [metricCard, ...project.funnels.map(f => panel(f.label, `<div class="chart">${f.stages.map(s => bar(s.label,s.value,Math.max(1,...f.stages.map(x => x.value || 0)),
      s.rate == null ? "" : "(" + rateFormat.format(s.rate) + ")")).join("")}
      ${f.incomplete ? notice("Some stages or conversions have insufficient evidence.", "warning") : ""}</div>`))].filter(Boolean);
  });
  return items.length ? `<div class="stack">${items.join("")}</div>` : panel("Project outcomes",
    empty("No configured outcomes", "Define metrics and funnels in the project configuration to track results."));
}
function performanceResults(data, repo, filters) {
  if (!data.projects.length) return panel("Performance",empty("No project data", "Connect a repository to start comparing recorded outcomes."));
  const max = Math.max(1,...data.projects.map(p => p.tasks_completed));
  const drilldown = Object.fromEntries(performanceFilters.map(key => [key,filters[key]]));
  const summary = repo ? outcomePanels(data.projects) : panel("Project comparison",pagedTable("comparison","project comparison",
    ["Project","Tasks completed","Open handoffs","Reported cost","Cost coverage"],data.projects.map(p => [
    `<a class="row-link" href="${escape(pageUrl("project",{repo:p.repo,tab:"results",...drilldown}))}">${projectTag(p.repo,p.name)}</a>`,
    num(p.tasks_completed),num(p.human_tasks),
    escape(currency(p.usage.costs)),p.runs ? `${num(p.usage.coverage.cost || 0)} of ${num(p.runs)} runs` : "—"
  ]),undefined,true));
  const project = data.projects[0];
  const outcomes = repo ? disclosure("Operating metrics",`<div class="panel-content">${facts([
    ["Agents",`${num(project.agents)} · ${num(project.scheduled_agents)} scheduled`],
    ["Reported runs",num(project.runs)],["Failed runs",num(project.failures)],["Missed reports",num(project.missed)],
    ["Tasks created",num(project.tasks_created)],["Tasks completed",num(project.tasks_completed)],["Open handoffs",num(project.human_tasks)],
    ["Artifacts",num(project.artifacts) + (Object.keys(project.artifact_types).length ?
      ` · ${escape(Object.entries(project.artifact_types).map(([key,n]) => num(n) + " " + humanize(key).toLowerCase()).join(" · "))}` : "")],
    ["Reported tokens",num(project.usage.total_tokens)],["Reported cost",escape(currency(project.usage.costs))],
    ["Cost coverage",`${num(project.usage.coverage.cost || 0)} of ${num(project.runs)} runs`],["Human minutes",num(project.human_minutes)]])}
    <p class="small muted">Roster, missed reports, and open handoffs reflect the current state.</p></div>`,"performance-operating") :
    disclosure("Project outcomes",`<div class="panel-content">${outcomePanels(data.projects)}</div>`,"performance-outcomes");
  const costs = disclosure("Cost breakdown",data.usage.breakdown.length ? pagedTable("costs","cost breakdown",["Model / tool","Cost basis","Total"],
    data.usage.breakdown.map(b => [text(b.model),escape(humanize(b.source)),escape(b.currency + " " + num(b.value))])) :
    empty("Reported cost unavailable","The indexed runs contain no cost figures."),"performance-costs");
  const productivity = disclosure("Agent outcomes",pagedTable("agent-outcomes","agent outcomes",["Agent","Runs","Accepted outputs","Tasks completed","Open handoffs","Reported cost","Human min.","USD per accepted"],
    data.agents.map(a => [viewAnchor(a.name,"agent",{id:a.id},"chevron"),num(a.runs),num(a.accepted_artifacts),
      num(a.tasks_completed),num(a.human_tasks),escape(currency(a.usage.costs)),num(a.human_minutes),num(a.cost_per_accepted)]),
      "No attributed activity in this view."),"performance-agents");
  const activity = disclosure("Activity trends",`<div class="panel-content chart-grid">
    ${panel("Activity trend",trendChart(data.trend),"","Most recent recorded days")}
    ${panel("Tasks completed",`<div class="chart">${data.projects.map(p => bar(p.name,p.tasks_completed,max,"",p.repo)).join("")}</div>`)}
    </div>`,"performance-trends");
  return `<div class="stack">${summary}${outcomes}${activity}${costs}${productivity}</div>`;
}
async function oversight(marker, name) {
  const filters = filterState();
  if (name === "tracking") {
    const data = await request("tracking");
    if (marker === state.render) content.innerHTML = title(views.tracking,"Coverage of observed work across repositories. Discovered contributors remain unregistered.")+trackingView(data,projectName,pagedTable);
    return;
  }
  const options = [["changes","Since review"],["files","All indexed files"],["timeline","Timeline"],["decisions","Decision history"],["bookmarks","Bookmarks"]];
  content.innerHTML = title(views[name],name==="activity" ? "File times show when the index observed a change. The timeline uses reported times." : "Progress and supporting evidence across repositories.") +
    `<form id="view-filters" class="filters" ${attr("route",keyForRoute())}>${filterRepo(filters)}
    ${name==="activity" ? select("mode","Activity type",options,filters.mode || "changes") : select("focus","Goal filter",[["","All goals"],["late","Past due"],["proposed","Proposed"],["unknown","Unmeasured"]],filters.focus)}
    ${searchInput(name==="activity"?"Search activity":"Search goals",filters.q)}</form><div id="view-data"></div>`;
  await updateView(marker);
}
let viewVersion = 0;
async function updateView(marker = state.render) {
  const {name,opts} = state.route;
  const target = $("#view-data");
  if (!target) return;
  const version = ++viewVersion;
  const scope = keyForRoute();
  const view = name === "agent" && opts.tab === "access" ? "tools" : name === "project" ? opts.tab === "results" ? "performance" : opts.tab : name;
  const filters = {...filterState()};
  delete filters.advanced;
  if (name === "project") filters.repo = opts.repo;
  if (name === "agent" && opts.tab === "access") filters.agent = opts.id;
  filters.offset = new Date().getTimezoneOffset();
  if (view === "projects") filters.include_setup = 1;
  if (name==="performance") filters.improve = 1;
  try {
    const data = await (["artifacts","activity"].includes(view) ? requestPage(view,scope,filters) : request(view==="goals"?"all-goals":view,filters));
    if (marker !== state.render || version !== viewVersion || !target.isConnected) return;
    if (view === "activity") {
      setPage("activity",scope,data.page);
      const review = data.review;
      const changes = (!filters.mode || filters.mode==="changes") && !filters.q;
      const controls = changes && review.until ?
        button(filters.repo?"Mark project reviewed":"Mark all files reviewed","mark-reviewed","check","",
          attr("through",review.until)+" "+attr("repo",filters.repo || "")) : "";
      const files = ["changes","files"].includes(filters.mode || "changes");
      target.innerHTML = panel(num(data.total)+(files ? data.total===1?" file":" files" : data.total===1?" record":" records"),listContainer("activity",scope,paginatedBody("activity",data,activityTable(data.items,projectName))),controls,
        changes ? reviewText(review) : "");
    }
    if (view === "goals") {
      const sections = data.map(project=>{
        const items = project.items.filter(goal=>
          (!filters.q || (goal.title+" "+(goal.owner||"")).toLowerCase().includes(filters.q.toLowerCase())) &&
          (!filters.focus || (filters.focus==="late" && goal.due_at && new Date(goal.due_at)<new Date() && !["achieved","cancelled"].includes(goal.status)) ||
            (filters.focus==="proposed" && goal.status==="proposed") || (filters.focus==="unknown" && goal.current_value==null)));
        return items.length ? panel(project.name,goalList(items,project.repo,true),viewAnchor("Project goals","project",{repo:project.repo,tab:"goals"}),"",project.repo) : "";
      }).join("");
      target.innerHTML = `<div class="stack">${sections || empty("No matching goals","Check project goals or adjust your filters.")}</div>`;
    }
    if (view === "projects") {
      $("#view-filters").hidden = data.configured_count === 0;
      target.innerHTML = projectDirectory(data);
    }
    if (view === "agents") target.innerHTML = agentList(data.items);
    if (view === "tools") target.innerHTML = toolsList(data.items);
    if (view === "skills") target.innerHTML = skillsList(data.items);
    if (view === "artifacts") {
      setPage("artifacts", scope, data.page);
      target.innerHTML = listContainer("artifacts", scope, paginatedBody("artifacts", data, artifactList(data.items)));
    }
    if (view === "performance") {
      const openSections = [...target.querySelectorAll(".disclosure[open]")].map(section => section.id);
      const improve = name==="performance" ? improvementPanel(data,projectName,pagedList) : "";
      target.innerHTML = improve + performanceResults(data,name === "project" ? opts.repo : undefined,filters);
      for (const id of openSections) {
        const section = document.getElementById(id);
        if (section) section.open = true;
      }
      const link = $("#report-link");
      if (link) link.href = "/api/report?" + params(filters);
    }
  } catch (error) {
    if (marker === state.render && version === viewVersion && target.isConnected) target.innerHTML = errorBox(error);
  }
}
function repositoryStatus(repo) {
  return badge(repo.status,repo.status === "unavailable" ? "red" : repo.status === "synced" ? "green" : "");
}
function settingsPage(data) {
  const repos = data.repositories.map(repo => [
    `<strong class="wrap" title="${escape(repo.path)}">${projectTag(repo.id,repoName(repo))}</strong>
      <small>${text(repo.branch || (repo.kind === "local" ? "Local working tree" : "Default branch"))}</small>`,
    repositoryStatus(repo) + (repo.url && repo.kind !== "local" ? " " + badge(repo.visibility || "Visibility unknown",repo.visibility === "public" ? "amber" : "") : "") +
      (repo.error ? `<small>${text(repo.error)}</small>` : ""),
    escape(dateLabel(repo.synced_at,true)),
    `<div class="cluster">${button("Sync","sync-repo","refresh","",attr("repo",repo.id))}
      ${repo.kind === "local" ? "" : button(repo.write_enabled ? "Disable write-back" : "Enable write-back","write-preference","","",
        attr("repo",repo.id)+" "+attr("enabled",!repo.write_enabled))}
      ${repo.kind !== "local" && repo.write_enabled && !repo.public_writes && !["private","internal"].includes(repo.visibility) ?
        button("Allow public writes","public-writes","","",attr("repo",repo.id)) : ""}
      ${repo.write_enabled ? button(repo.auto_briefs?"Stop publishing briefs":"Enable brief publication","brief-preference","","",attr("repo",repo.id)+" "+attr("enabled",!repo.auto_briefs)) : ""}
      ${repo.brief_error ? notice(repo.brief_error,"warning") : ""}
      ${button("Disconnect","remove-repo","","danger",attr("repo",repo.id))}</div>`
  ]);
  const issues = data.issues.map(issue => [`<strong>${text(issue.code)}</strong><small>${text(issue.record_id)}</small>`,
    repoDot(issue.repo)+text(issue.repo ? projectName(issue.repo)+" · "+issue.path : issue.path) + (issue.line > 0 ? " · line " + issue.line : ""),text(issue.message)]);
  const history = data.history.map(event => [projectTag(event.repo,event.repo),escape(dateLabel(event.at,true)),badge(event.status,event.status === "unavailable" ? "red" : "green"),
    num(event.changed),text(event.error)]);
  return title("Settings") +
    `<div class="stack">${panel("Appearance",`<div class="panel-content">
      <label class="theme-setting"><span>Dark mode</span>
        <input class="sr-only" type="checkbox" role="switch" id="dark-mode" ${document.documentElement.dataset.theme === "dark" ? "checked" : ""}>
        <span class="switch-track" aria-hidden="true"></span>
      </label></div>`)}
    ${panel("Notifications",`<div class="panel-content"><label class="field-check"><input type="checkbox" id="notifications" ${notify.enabled() ? "checked" : ""} ${notify.supported() ? "" : "disabled"}> Show desktop notifications</label>
      <p class="small muted">For new requests, blocked tasks, agents to check, pull requests and failing CI. A dashboard tab must stay open.</p></div>`)}
    ${panel("Connect repository",`<div class="panel-content"><form id="connect-form" class="setting-form">
      ${field("location","Local path or GitHub repository","text","","required maxlength=2048 placeholder='owner/repository or local path'")}
      ${field("branch","GitHub branch (optional)","text","","maxlength=180")}
      <label class="field-check"><input type="checkbox" name="write_enabled"> Authorize GitHub decision commits</label>
      <button class="button primary" type="submit">${icon("plus")} Connect</button></form></div>`)}
    ${panel("Repository connections",pagedTable("repositories","repository connections",["Repository","Status","Last sync","Actions"],repos,"No repositories are connected."))}
    ${panel("Synchronization",`<div class="panel-content"><form id="interval-form" class="setting-form">
      ${field("interval","Background interval in seconds (0 disables)","number",data.periodic_seconds,"required min=0 max=86400")}
      <button class="button" type="submit">Save interval</button></form></div>`)}
    ${data.pending.length ? panel("Pending decisions",pagedTable("pending","pending decisions",["Task","State","Details","Action"],data.pending.map(write => [
      `<button class="row-link" data-action="open-task" ${recordAttrs(write.repo,write.task_id)}>${text(write.task_id)}</button>`,
      badge(write.status,write.status === "conflict" || write.status === "failed" ? "red" : "amber"),
      text(write.error || "Saved locally. Waiting for sync."),
      retryButtons(write)]))) : ""}
    ${storagePanel(data.storage)}
    ${disclosure("Diagnostics",`<div class="panel-content stack">
    ${panel("Protocol diagnostics",pagedTable("issues","protocol diagnostics",["Code","Location","Resolution"],issues,"No protocol issues reported."),"",data.fts ? "SQLite full-text search enabled" : "SQLite fallback search enabled")}
    ${panel("Recent sync history",pagedTable("sync-history","sync history",["Repository","Attempt","Result","Files changed","Details"],history,"Run a sync to populate history."))}
    ${panel("Connector diagnostics",pagedTable("connectors","connector diagnostics",["Connector","Last attempt","State","Observations","Details"],
      Object.entries(data.connectors || {}).map(([name,result]) => [text(name.toUpperCase()),escape(dateLabel(result.at,true)),
        badge(result.status,result.status === "failed" ? "red" : ""),num(result.records),text(result.error)]),
      "Connector import results appear here after an import attempt."))}</div>`,"settings-diagnostics")}
    </div>`;
}


function targetLink(target, repo) {
  const label = target.label || target.title || target.path || humanize(target.type);
  return `<div class="cluster wrap">${target.path ? button(label,"preview","file","",attr("repo",repo)+" "+attr("path",target.path)) :
    external(target.url,label) || `<span>${text(label)}</span>`}
    ${target.description || target.instructions || target.identifier || target.location ?
      `<small class="muted">${[target.description,target.instructions,target.identifier,
        typeof target.location === "string" ? target.location : ""].filter(Boolean).map(escape).join(" · ")}</small>` : ""}</div>`;
}
function sourceLinks(record) {
  const source = record.source || {};
  if (!source.path) return "";
  if (source.path.toLowerCase().endsWith(".jsonl")) return `<small class="muted wrap">Run log · ${text(source.path)} · line ${num(source.line)}</small>`;
  return `<div class="cluster">${button("Open source","preview","file","",attr("repo",record.repo)+" "+attr("path",source.path))}
    ${external(source.url,"Open on GitHub")} <small class="muted wrap">${text(source.path)}${source.line ? " · line " + source.line : ""}</small></div>`;
}
function drawerHead(title, subtitle = "", repo = "") {
  return `<header class="drawer-head"><div>${subtitle ? `<div class="small muted">${repoDot(repo)}${escape(subtitle)}</div>` : ""}<h2 id="drawer-title">${escape(title)}</h2></div>
    <button type="button" class="icon-button" aria-label="Close details" data-action="close-detail">${icon("close")}</button></header>`;
}
function retryButtons(write) {
  const attrs = attr("id",write.id);
  if (write.status === "saving") return '<span class="small muted">Saving…</span>';
  return `<div class="cluster">${button("Retry","retry","refresh","",attrs)}
    ${write.status === "conflict" ? button("Apply after review","retry-confirm","","",attrs) : ""}</div>`;
}
function actionOptions(task) {
  const group = {publish:["publish","Mark published"],outreach:["contact","Record contact"],contact:["contact","Record contact"],
    approval:["approve","Approve"],review:["approve","Approve"],decision:["complete","Resolve decision"]};
  if (["completed","cancelled"].includes(task.status)) return [["reopen","Reopen task"],["record","Record decision"]];
  const primary = group[task.action_type] || ["complete","Mark complete"];
  const options = [primary,...(["approval","review","decision"].includes(task.action_type) ?
    [["reject","Reject"],["request_changes","Request changes"]] : []),["start","Mark in progress"]];
  if (primary[0] !== "record") options.push(["record","Record note without changing status"]);
  return options;
}
function decisionForm(task) {
  const actions = actionOptions(task);
  return `<form id="decision-form" class="forms" ${recordAttrs(task.repo,task.id)}>
    ${select("action","Action",actions,actions[0][0],true)}
    ${field("human_minutes","Human minutes (optional)","number","","min=0 step=any")}
    <label class="field wide"><span>Response</span><textarea name="response" rows="3" maxlength="20000"
      placeholder="Record the outcome or instructions"></textarea></label>
    <p id="follow-up-hint" class="small muted wide" ${actions[0][0] === "request_changes" ? "" : "hidden"}>This closes the review and opens a follow-up task titled with your first line.</p>
    ${field("result_url",task.action_type === "publish" ? "Published URL (optional)" : "Result URL (optional)","url")}
    ${field("follow_up_at","Follow-up (optional)","datetime-local")}
    <div class="cluster wide"><button type="submit" class="button primary">${icon("check")} Save action</button>
      <span id="action-feedback" class="muted small" role="status"></span></div></form>`;
}
function decisionHistory(task, scope) {
  const items = task.decisions || [];
  return items.length ? pagedList("decisions","decision history",items, visible => visible.map(item => `<article class="decision"><div class="cluster"><strong>${escape(humanize(item.action))}</strong>
    <span class="muted small">${escape(dateLabel(item.resolved_at,true))}</span>
    ${task.writes?.some(w=>w.id===item.id) ? badge("Unconfirmed","amber") :
      item.resolution_source === "local_ui" ? '<span class="muted small">Local dashboard action</span>' : ""}</div>
    ${item.response ? `<p>${text(item.response)}</p>` : ""}
    <div class="cluster">${item.follow_up_task?.id ? button("Open follow-up","open-task","link","",recordAttrs(task.repo,item.follow_up_task.id)) : ""}
    ${external(item.result_url,"Open result")}
    ${item.human_minutes != null ? `<span class="small muted">${num(item.human_minutes)} min</span>` : ""}
    ${item.follow_up_at ? `<span class="small muted">Follow-up ${escape(dateLabel(item.follow_up_at,true))}</span>` : ""}</div></article>`).join(""),scope)
    : '<p class="muted small">No decisions recorded.</p>';
}
function taskDetail(task) {
  const writes = task.writes || [];
  const status = state.writes.get(task.id + "|" + task.repo) || task.last_write;
  const agent = state.agentOptions.find(a => a.id === task.agent_id);
  const scope = JSON.stringify(["task",task.repo,task.id]);
  const links = [
    task.pending_follow_up ? "" : sourceLinks(task),
    ...(task.reports || []).map(report => button(report.path,"preview","file","",attr("repo",task.repo)+" "+attr("path",report.path))),
    ...(task.links || []).map(target => targetLink(target,task.repo)),
    ...(task.action_targets || []).map(target => targetLink(target,task.repo)),
    ...(task.artifacts || []).map(a => button(a.title,"open-artifact","file","",recordAttrs(a.repo,a.id))),
    task.source_run_id ? button("Open source run","open-run","bot","",recordAttrs(task.repo,task.source_run_id)) : "",
    ...(task.related_tasks || []).map(t => button(t.title,"open-task","link","",recordAttrs(t.repo,t.id)))
  ].filter(Boolean);
  return drawerHead(task.title,[task.project_name,task.id].filter(Boolean).join(" · "),task.repo) + `<div class="drawer-body stack">
    <div class="cluster">${badge(task.status,task.status === "completed" ? "green" : task.status === "blocked" ? "amber" : "")}
      ${badge(task.priority,task.priority.toLowerCase())}${badge(task.kind)}${task.human_action ? badge("Human action","human") : ""}
      ${status?.status === "synced" && !writes.length ? badge("synced","green") : ""}</div>
    ${personalActions(task,toLocalInput)}
    ${writes.map(item => `<div class="stack">${notice(humanize(item.status) + ". " + (item.error || "Your response is saved locally."),item.status === "failed" || item.status === "conflict" ? "error" : "warning")}
      ${retryButtons(item)}</div>`).join("")}
    ${status?.error && !writes.length ? notice(status.error,"error") : ""}
    <section>${task.description ? `<p class="wrap">${text(task.description)}</p>` : ""}
      ${facts([["Agent",agent ? viewAnchor(agent.name,"agent",{id:agent.id},"chevron") : text(task.agent_name)],
        ["Created",dateLabel(task.created_at,true)],["Due",dateLabel(task.due_at,true)],["Handed off",dateLabel(task.handoff_at,true)],
        ["Completed",task.completed_at ? dateLabel(task.completed_at,true) : ""],["Updated",task.updated_at ? dateLabel(task.updated_at,true) : ""],
        ["Action",task.action_type ? escape(humanize(task.action_type)) : ""]])}</section>
    ${task.instructions ? panel("Human instructions",`<div class="panel-content"><p>${text(task.instructions)}</p></div>`) : ""}
    ${task.prepared_text ? panel("Prepared text",`<div class="panel-content"><pre id="prepared">${text(task.prepared_text)}</pre></div>`,button("Copy","copy","copy")) : ""}
    ${panel("Source and links",`<div class="panel-content">${pagedList("task-links","task sources and links",links,
      items => `<div class="stack">${items.join("")}</div>`,scope)}</div>`)}
    ${task.pending_follow_up ? notice("This follow-up is local until the original review syncs. Open the linked review to check its status.","warning") : `
    ${panel("Record an action",`<div class="panel-content">${decisionForm(task)}</div>`)}
    <details class="panel"><summary class="panel-head"><h2>Change priority or due date</h2></summary><div class="panel-content">
      <form id="edit-form" class="forms" ${recordAttrs(task.repo,task.id)}>${select("priority","Priority",["P0","P1","P2","P3"],task.priority,true)}
        ${field("due_at","Due date","datetime-local",toLocalInput(task.due_at))}
        <div class="wide"><button type="submit" class="button">Save changes</button></div></form></div></details>
    `}
    ${panel("Decision history",`<div class="panel-content">${decisionHistory(task,scope)}</div>`)}</div>`;
}
function artifactDetail(record) {
  const tasks = new Map((record.tasks || []).map(task => [task.id,task]));
  return drawerHead(record.title,[record.project_name,humanize(record.kind)].filter(Boolean).join(" · "),record.repo) +
    `<div class="drawer-body stack"><div class="cluster">${badge(record.status)}${record.important ? badge("Important","green") : ""}</div>
      ${personalActions(record,toLocalInput)}
      ${record.description ? `<p class="wrap">${text(record.description)}</p>` : ""}
      ${facts([["Agent",record.agent_id ? viewAnchor(record.agent_name || record.agent_id,"agent",{id:record.agent_id},"chevron") : ""],
        [record.created_at ? "Created" : "Reported",dateLabel(record.created_at || record.indexed_time,true)],
        ["File",record.path ? text(record.path) : ""]])}
      <div class="cluster">${record.path ? button("Preview file","preview","file","primary",attr("repo",record.repo)+" "+attr("path",record.path)) : ""}
        ${external(record.url,"Open artifact")}${record.source_run_id ? button("Open run","open-run","bot","",recordAttrs(record.repo,record.source_run_id)) : ""}</div>
      ${sourceLinks(record)}
      ${record.task_ids?.length ? panel("Linked tasks",pagedList("linked-tasks","linked tasks",record.task_ids,
        ids => `<div class="panel-content cluster">${ids.map(id => {
          const task = tasks.get(id);
          return task ? button(task.title,"open-task","link","",recordAttrs(task.repo,id)) :
            `<span class="muted wrap">${text(id)} · Not indexed</span>`;
        }).join("")}</div>`,
        JSON.stringify(["artifact",record.repo,record.id]))) : ""}</div>`;
}
function runDetail(record) {
  return drawerHead(record.summary || record.id,[record.project_name,"Run"].filter(Boolean).join(" · "),record.repo) +
    `<div class="drawer-body stack"><div class="cluster">${badge(record.status,["failed","error"].includes(record.status) ? "red" : "green")}</div>
      ${facts([["Agent",record.agent_id ? viewAnchor(record.agent_name || record.agent_id,"agent",{id:record.agent_id},"chevron") : ""],
        ["Started",dateLabel(record.started_at,true)],["Completed",dateLabel(record.completed_at,true)],["Model",text(record.model)],
        ["Input tokens",num(record.usage?.input_tokens)],["Output tokens",num(record.usage?.output_tokens)],
        ["Cost",record.usage?.cost_usd == null ? "—" : "USD "+num(record.usage.cost_usd)],
        ["Cost basis",text(humanize(record.usage?.cost_source))]])}${sourceLinks(record)}</div>`;
}
function toolDetail(item) {
  const agent = state.route.name === "agent" ? state.route.opts.id : filterState().agent;
  const credentials = item.credentials || [];
  const grants = (item.access || []).filter(grant => !agent || grant.agent_id === agent);
  return drawerHead(item.name,[item.project_name,humanize(item.kind)].filter(Boolean).join(" · "),item.repo) +
    `<div class="drawer-body stack">
      ${facts([["Account",text(item.account || "Unknown")],["Environment",text(item.environment || "Unknown")],
        ["Description",item.description ? text(item.description) : ""],["Manage access",external(item.url,"Open provider / runtime")]])}
      <section class="stack"><h3>Credential storage</h3>
        ${credentials.length ? `<div class="credential-locations stack">${credentials.map(c =>
          `<div><strong>${text(c.label || c.id)}</strong>${facts([["Stored in",text(c.storage)],["Reference",text(c.reference)]])}</div>`).join("")}</div>` :
          '<p class="muted">Unknown — no credential references recorded.</p>'}</section>
      <section class="stack"><h3>Agent access</h3>
        ${grants.length ? grants.map(grant => `<div class="assignment">
          <h4>${grant.registered ? viewAnchor(grant.agent_name,"agent",{id:grant.agent_id,tab:"access"}) : text(grant.agent_id)}</h4>
          ${grant.registered ? "" : '<small class="muted">Agent not registered in this project</small>'}
          ${facts([["Runtime / configured in",text(grant.runtime)],
            ["Allowed actions",text(grant.permissions?.join(", ") || "Unknown")],
            ["Credentials",text(grant.credential_ids?.map(id => credentials.find(c => c.id === id)?.label || id).join(", ") || "Unknown")],
            ["Verification",badge(grant.verification || "unknown")],
            ["Last verified",grant.last_verified_at ? escape(dateLabel(grant.last_verified_at,true)) : "Unknown"]])}
        </div>`).join("") : '<p class="muted">Unknown — no agent access recorded.</p>'}</section>
      ${sourceLinks(item)}</div>`;
}
let renderDetail = 0;
let activeDetail;
function displayDialog() { if (!drawer.open) drawer.showModal(); }
function openInstructions() {
  activeDetail = null;
  const marker = ++renderDetail;
  const topics = [["setup","Repository setup"],...Object.entries(recordingGuides).map(([key,g])=>[key,g.title])];
  detail.innerHTML = drawerHead("Agent instructions","Project setup") + `<div class="drawer-body stack">
    <p>Optional examples for setting up a project or filling gaps in its records. Agents can keep working without these prompts.</p>
    ${select("project","Project",[["","Generic example"],...repositoryOptions()],"",true)}
    ${select("guide","Topic",topics,"setup",true)}
    <div id="guide-record"></div>
    <div class="cluster">${button("Copy instructions","copy-instructions","copy","primary")}
      <span id="instruction-status" class="small muted" role="status"></span></div>
    <pre class="instruction-guide"></pre></div>`;
  displayDialog();
  const fields = $("#guide-record",drawer);
  const prompt = $(".instruction-guide",drawer);
  const copy = $('[data-action="copy-instructions"]',drawer);
  let version = 0;
  async function update() {
    const ticket = ++version;
    const repo = $('[name="project"]',drawer).value;
    const topic = $('[name="guide"]',drawer).value;
    fields.replaceChildren();
    copy.disabled = true;
    prompt.textContent = "";
    $("#instruction-status",drawer).textContent = "";
    try {
      const project = repo ? await request("project",{repo}) : null;
      const info = project?.repository;
      const records = repo && ["goals","tools"].includes(topic) ?
        (await request(topic,{repo})).items.filter(r=>r.id) : [];
      if (marker!==renderDetail || ticket!==version) return;
      if (records.length) fields.innerHTML = select("record",topic==="goals"?"Goal":"Tool",
        [["","New example"],...records.map(r=>[r.id,r.title || r.name])],"",true);
      function show() {
        const match = records.find(r=>r.id===$("select",fields)?.value);
        prompt.textContent = topic==="setup" ? setupPrompt({
          name:info ? repoName(info) : project?.name,branch:info?.branch,kind:info?.kind
        },project) : recordingPrompt(topic,project,match);
        $("#instruction-status",drawer).textContent = "";
        copy.disabled = false;
      }
      if (records.length) $("select",fields).onchange = show;
      show();
    } catch (error) {
      if (ticket===version) prompt.textContent = error.message;
    }
  }
  for (const field of drawer.querySelectorAll("select")) field.onchange = update;
  update();
}
async function openRecord(kind, repo, id, options = {}) {
  const marker = ++renderDetail;
  if (kind === "tool" || kind === "goal") {
    const item = (kind === "goal" ? goalRecords : toolRecords).get(repo + "/" + id);
    if (!item) throw new Error("This item is no longer in the list.");
    activeDetail = {kind, repo, id};
    detail.innerHTML = kind === "goal" ? goalDetail(item,repo) : toolDetail(item);
    displayDialog();
    drawer.scrollTop = 0;
    $(".drawer-head button",drawer).focus();
    return;
  }
  const previous = options.quiet ? activeDetail?.previous : options.previous;
  const back = previous ? `<div class="cluster">${button("Back to details","back-detail")}</div>` : "";
  activeDetail = {kind, repo, id, previous};
  if (!options.quiet) {
    detail.innerHTML = drawerHead("Loading details") + loading();
    displayDialog();
  }
  try {
    const data = await request(kind,{repo,id});
    if (marker !== renderDetail || !drawer.open) return;
    detail.innerHTML = kind === "task" ? taskDetail(data) : kind === "artifact" ? artifactDetail(data) : runDetail(data);
    restoreDraft(drawer);
    const hint = $("#follow-up-hint",drawer);
    if (hint) hint.hidden = $("#decision-form [name=action]",drawer).value !== "request_changes";
    if (back) $(".drawer-body",drawer).insertAdjacentHTML("afterbegin",back);
    if (!options.quiet) drawer.scrollTop = 0;
    if (options.focus) (options.focus === "decision" ? $("#decision-form select",drawer) : $(".drawer-head button",drawer))?.focus();
  } catch (error) {
    if (marker === renderDetail) detail.innerHTML = drawerHead("Unable to open details") + `<div class="drawer-body stack">${back}${errorBox(error)}</div>`;
  }
}
function relativeFileLink(repo, from, target) {
  try {
    const clean = decodeURIComponent(target.split(/[?#]/)[0]);
    if (!clean) return "";
    const parts = clean.startsWith("/") ? [] : from.split("/").slice(0, -1);
    for (const part of clean.split("/")) {
      if (part === "..") parts.pop();
      else if (part && part !== ".") parts.push(part);
    }
    return attr("repo", repo) + " " + attr("path", parts.join("/"));
  } catch { return ""; }
}
function markdownPreview(source, repo, path) {
  const tab = (label, format, pressed) => `<button type="button" class="button ${pressed ? "primary" : ""}" data-action="preview-format" data-format="${format}" aria-pressed="${pressed}">${label}</button>`;
  return `<div class="cluster" role="group" aria-label="Preview format">${tab("Formatted","formatted",true)}${tab("Markdown source","source",false)}</div>
    <article class="markdown" data-preview="formatted">${renderMarkdown(source, target => relativeFileLink(repo, path, target))}</article>
    <pre data-preview="source" hidden>${escape(source)}</pre>`;
}
async function preview(repo, path, previous = activeDetail) {
  const marker = ++renderDetail;
  const back = previous ? button(previous.kind === "preview" ? "Back to previous file" : "Back to details","back-detail") : "";
  activeDetail = {kind:"preview",repo,path,previous};
  detail.innerHTML = drawerHead(path,"Repository file") + loading();
  displayDialog();
  try {
    const data = await request("preview",{repo,path});
    if (marker !== renderDetail || !drawer.open) return;
    detail.innerHTML = drawerHead(path,"Repository file") + `<div class="drawer-body stack"><div class="cluster">
      ${back}
      <a class="button" href="${escape(pathLink(repo,path,true))}">${icon("download")} Download</a>${external(data.github,"Open on GitHub")}</div>
      ${data.text == null ? notice("Download this file to open it in a local application.") :
        /\.(md|markdown)$/i.test(path) ? markdownPreview(data.text, repo, path) :
        `<pre>${escape(data.text)}</pre>`}${data.truncated ? notice("Preview shortened. Download the full file.") : ""}</div>`;
  } catch (error) {
    if (marker === renderDetail) detail.innerHTML = drawerHead(path,"Repository file") + `<div class="drawer-body stack">${errorBox(error)}
      ${back}</div>`;
  }
  $(".drawer-head button",drawer)?.focus();
}
function toLocalInput(value) {
  if (!value) return "";
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset()*60000).toISOString().slice(0,16);
}
function localIso(value) { return value ? new Date(value).toISOString() : null; }
function operationState(item) {
  if (item.repo && item.task_id) state.writes.set(item.task_id + "|" + item.repo,item);
}
async function watchWrite(id) {
  let last;
  for (let i = 0; i < 24; i++) {
    await new Promise(resolve => setTimeout(resolve,i < 3 ? 200 : 750));
    const item = await request("operation",{id});
    if (item.status !== last) {
      operationState(item);
      last = item.status;
      if (["failed","conflict","synced"].includes(item.status) || item.error) {
        const message = item.status === "synced" ? "Decision synchronized." : item.error || "Decision saved locally.";
        feedback(message,item.status === "failed" || item.status === "conflict");
        if (activeDetail?.kind === "task" && activeDetail.repo === item.repo && activeDetail.id === item.task_id) {
          await openRecord("task",item.repo,item.task_id,{quiet:true});
        }
        if (state.route.name === "settings") await render();
        await updateTaskList(state.route.name === "project" ? state.route.opts.repo : undefined);
        await refreshHomeSummary();
        return;
      }
    }
  }
}
async function action(repo,id,body) {
  const operation = await request("task/action",{}, {repo,id,operation_id:crypto.randomUUID(),...body});
  clearDraft(repo,id,body.action==="edit");
  operationState(operation);
  feedback("Action saved locally. Waiting for sync.");
  if (activeDetail?.kind === "task" && activeDetail.repo === repo && activeDetail.id === id) {
    await openRecord("task",repo,id,{quiet:true});
  }
  await updateTaskList(state.route.name === "project" ? state.route.opts.repo : undefined);
  await refreshHomeSummary();
  watchWrite(operation.id).catch(error => feedback(error.message,true));
}
async function updatePersonal(repo,id,type,values) {
  await request("personal",{}, {repo,id,type,...values});
  if (drawer.open && activeDetail?.id===id && activeDetail.repo===repo) await openRecord(type,repo,id,{quiet:true});
  if (state.route.name==="home") { await refreshHomeSummary(); await updateTaskList(); }
  if (state.route.name==="activity") await updateView();
  feedback("Personal settings saved locally.");
}
let catalogPending;
async function catalog() {
  if (!catalogPending) catalogPending = request("bootstrap").then(bootstrap => {
    state.csrf = bootstrap.csrf; state.facets = bootstrap.facets; state.projects = bootstrap.projects; state.agentOptions = bootstrap.agents;
    state.palette = bootstrap.palette || [];
    // Swatch keys cannot collide with repository IDs, which are "local-…" or "owner/name".
    setRepoColors({...bootstrap.colors, ...Object.fromEntries(state.palette.map(color => ["swatch-" + color.slice(1),color]))});
  }).finally(() => { catalogPending = null; });
  return catalogPending;
}
const status = monitorSync(request, async (changed) => {
  if (content.contains(document.activeElement) && document.activeElement.matches("input,textarea,select")) return false;
  const name = state.route?.name;
  if (!changed && !["projects","project","settings","tracking"].includes(name)) return true;
  if (name==="settings" && $("#connect-form")?.elements.location.value) return false;
  if (changed) await catalog();
  await render();
  return true;
}, notify);
async function runSync(repo) {
  await request("sync",{}, {repo});
  feedback("Synchronization queued.");
  await status();
}
async function render() {
  clearTimeout(homeTimer);
  const marker = ++state.render;
  const previousPage = state.route;
  const page = route();
  state.route = page;
  const {name,opts} = page;
  document.querySelectorAll("a[data-view]").forEach(anchor => {
    if (anchor.dataset.view === parentPage(name)) anchor.setAttribute("aria-current","page");
    else anchor.removeAttribute("aria-current");
  });
  $("#breadcrumb").textContent = name==="performance" ? "Improve" : views[name];
  document.title = views[name] + " · aiagent.pm";
  content.setAttribute("aria-busy","true");
  try {
    if (["tracking","activity","goals"].includes(name)) await oversight(marker,name);
    else if (name === "home") await home();
    else if (name === "projects") await projects(marker);
    else if (name === "project") await project(marker,opts);
    else if (name === "agent") await agentDetail(marker,opts);
    else if (name === "agents") { agentsView(content); await updateView(marker); }
    else if (name === "tools") { toolsView(content); await updateView(marker); }
    else if (name === "skills") { skillsView(content); await updateView(marker); }
    else if (name === "artifacts") { artifactsView(content); await updateView(marker); }
    else if (name === "performance") { performanceView(content); await updateView(marker); }
    else if (name === "settings") {
      const data = await request("diagnostics");
      if (marker === state.render) {
        const diagnosticsOpen = state.route.opts.diagnostics || previousPage.name === "settings" && $("#settings-diagnostics")?.open;
        content.innerHTML = settingsPage(data);
        if (diagnosticsOpen) $("#settings-diagnostics").open = true;
      }
    }
  } catch (error) {
    if (marker === state.render) content.innerHTML = title(views[name]) + errorBox(error);
  } finally {
    if (marker === state.render) {
      $(".page-head",content)?.insertAdjacentHTML("afterend",sectionLinks(name));
      content.setAttribute("aria-busy","false");
    }
  }
}
function closeDetail() { if (drawer.open) drawer.close(); }
drawer.addEventListener("input",event=>rememberDraft(event.target.form));
drawer.addEventListener("change",event=>rememberDraft(event.target.form));
drawer.addEventListener("change",event => {
  const form = event.target.form;
  if (form?.id === "setup-form" && event.target.name === "instructions") openSetup(form.dataset.repo,event.target.checked);
  if (form?.id === "decision-form" && event.target.name === "action") {
    $("#follow-up-hint",form).hidden = event.target.value !== "request_changes";
  }
});
drawer.addEventListener("close", () => { activeDetail = null; renderDetail++; });
function navigated() {
  closeDetail();
  if (searchDialog.open) searchDialog.close();
  window.scrollTo(0,0);
  render();
}
window.addEventListener("popstate",navigated);
document.addEventListener("click",event => {
  const anchor = event.target.closest("a[href]");
  if (!anchor || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || anchor.target) return;
  const url = new URL(anchor.href);
  if (url.origin !== location.origin || !Object.hasOwn(views, url.pathname.slice(1) || "home")) return;
  event.preventDefault();
  if (url.pathname + url.search === location.pathname + location.search) return;
  history.pushState(null, "", url.pathname + url.search);
  navigated();
});
$(".skip").addEventListener("click",event => { event.preventDefault(); content.focus(); });

let filterTimer;
function captureFilters(form) {
  const scope = keyForRoute();
  if (form.dataset.route !== scope) return;
  const filters = filterState();
  const advanced = $("details",form)?.open;
  const values = Object.fromEntries(new FormData(form));
  if (values.status==="attention" && (values.overdue || values.pinned || values.human)) {
    form.elements.status.value = values.status = "open";
  }
  const keys = new Set([...Object.keys(filters), ...Object.keys(values)]);
  keys.delete("advanced");
  if (![...keys].some(key => (filters[key] || "") !== (values[key] || ""))) return;
  Object.keys(filters).forEach(key => delete filters[key]);
  Object.assign(filters,values,{advanced});
  listPages.delete(scope);
  if (form.id === "task-filters") updateTaskList(state.route.name === "project" ? state.route.opts.repo : undefined);
  else updateView();
}
async function changePage(control) {
  const list = control.closest(".paginated-list");
  if (!list) return;
  const {list:id, scope} = list.dataset;
  if (content.contains(list) && scope !== keyForRoute()) return;
  const resize = control.name === "page-size";
  if (resize) {
    const size = Number(control.value);
    if (!pageSizes.includes(size)) return;
    listSizes.set(id, size);
    for (const pages of listPages.values()) pages.delete(id);
  }
  setPage(id, scope, resize ? 1 : Number(control.dataset.page));
  const local = localLists.get(id);
  if (local?.scope === scope) list.innerHTML = local.draw();
  else if (id === "tasks") await updateTaskList(state.route.name === "project" ? state.route.opts.repo : undefined);
  else if (["artifacts","activity"].includes(id)) await updateView();
  const updated = document.getElementById(list.id);
  if (updated?.dataset.scope === scope) {
    if (resize) $('select[name="page-size"]',updated)?.focus();
    else updated.focus();
  }
}
document.addEventListener("change",event => {
  if (event.target.name === "page-size") changePage(event.target).catch(error => feedback(error.message,true));
});
content.addEventListener("input",event => {
  if (event.target.id === "profile-color") markSwatch();
  if (event.target.type !== "search" && event.target.type !== "text") return;
  const form = event.target.closest("#task-filters,#view-filters");
  if (form) {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(() => { if (form.isConnected) captureFilters(form); },180);
  }
});
content.addEventListener("change",async event => {
  const control = event.target;
  try {
    if (control.id === "notifications") {
      control.disabled = true;
      try { await notify.setEnabled(control.checked,request); }
      finally { control.checked = notify.enabled(); control.disabled = false; }
      feedback(control.checked ? "Notifications on." : Notification.permission === "denied" ? "Your browser blocks notifications for this page." : "Notifications off.");
      status();
      return;
    }
    if (control.id === "dark-mode") {
      control.disabled = true;
      try {
        const {theme} = await request("settings/appearance",{}, {theme:control.checked ? "dark" : "light"});
        document.documentElement.dataset.theme = theme;
      } finally {
        const toggle = $("#dark-mode");
        if (toggle) {
          toggle.checked = document.documentElement.dataset.theme === "dark";
          toggle.disabled = false;
        }
      }
      return;
    }
    if (control.dataset.action === "toggle-task") {
      // Ticking completes the task and unticking reopens it. A human handoff needs a response, so state plainly
      // that it was closed from the list. The decision form stays available from the task itself.
      const {repo,id,human} = control.dataset;
      const checked = control.checked;
      control.disabled = true;
      try {
        await action(repo,id,checked ? {action:"complete",...(human === "true" ? {response:"Marked complete from the task list."} : {})} : {action:"reopen"});
      } catch (error) { control.checked = !checked; throw error; }
      finally { control.disabled = false; }
      return;
    }
    const form = control.closest("#task-filters,#view-filters");
    if (form) captureFilters(form);
  } catch (error) { feedback(error.message,true); }
});
content.addEventListener("toggle",event => {
  const form = event.target.closest("form[data-route]");
  if (event.target.classList.contains("advanced") && form?.dataset.route === keyForRoute()) {
    filterState().advanced = event.target.open;
  }
},true);
document.addEventListener("submit",async event => {
  const form = event.target;
  if (!["idea-form","reminder-form","task-filters","view-filters","connect-form","interval-form","decision-form","edit-form","profile-form","setup-form"].includes(form.id)) return;
  event.preventDefault();
  if (["task-filters","view-filters"].includes(form.id)) { captureFilters(form); return; }
  const values = Object.fromEntries(new FormData(form));
  const control = $('button[type="submit"]',form);
  if (control) control.disabled = true;
  try {
    if (form.id === "idea-form") {
      const saved = await request("improvements", {},{...values,id:form.dataset.id});
      closeDetail();
      feedback(values.action==="publish" ? (saved.local?"Learning saved in the local checkout.":"Learning published to the repository.") : "Improvement saved locally.");
      if (state.route.name==="performance") {
        await updateView();
        if (values.action==="finish" && $("#idea-results")) $("#idea-results").open = true;
      }
    } else if (form.id === "reminder-form") {
      const {repo,id,kind} = form.dataset;
      await updatePersonal(repo,id,kind,{remind_at:localIso(values.remind_at)});
    } else if (form.id === "connect-form") {
      const row = await request("repositories",{}, {...values,write_enabled:Boolean(values.write_enabled)});
      form.reset();
      feedback("Repository connected.");
      await catalog(); await render(); await status();
      const plan = await request("setup",{repo:row.id});
      if (plan.needed) await openSetup(row.id,false,plan);
    } else if (form.id === "setup-form") {
      await request("setup",{}, {repo:form.dataset.repo,digest:form.dataset.digest,
        instructions:Boolean(values.instructions),allow_public:Boolean(values.allow_public)});
      closeDetail();
      feedback("Repository set up.");
      await catalog(); await render(); await status();
    } else if (form.id === "profile-form") {
      const data = new FormData(form);
      const urls = data.getAll("link_url"), links = data.getAll("link_label").map((label,i) => ({label:label.trim(),url:urls[i].trim()}))
        .filter(link => link.label || link.url);
      await request("repositories/profile",{},{repo:form.dataset.repo,name:values.name.trim(),color:values.color,
        port:values.port === "" ? null : Number(values.port),links});
      feedback("Project settings saved.");
      await catalog(); await render();
    } else if (form.id === "interval-form") {
      await request("settings",{}, {sync_interval:Number(values.interval)});
      feedback("Sync interval saved.");
      await status();
    } else if (form.id === "decision-form") {
      const {repo,id} = form.dataset;
      await action(repo,id,{action:values.action,response:values.response,
        result_url:values.result_url || null,human_minutes:values.human_minutes === "" ? null : Number(values.human_minutes),
        follow_up_at:localIso(values.follow_up_at)});
    } else if (form.id === "edit-form") {
      await action(form.dataset.repo,form.dataset.id,{action:"edit",changes:{priority:values.priority,due_at:localIso(values.due_at)}});
    }
  } catch (error) {
    const target = $("#action-feedback",form);
    if (target) target.textContent = error.message;
    feedback(error.message,true);
  } finally { if (control) control.disabled = false; }
});
document.addEventListener("click",async event => {
  const control = event.target.closest("[data-action]");
  if (!control || control.dataset.action === "toggle-task") return;
  const {action:mode,repo,id,path} = control.dataset;
  try {
    if (["add-idea","track-idea","finish-idea","share-idea"].includes(mode)) {
      const entry = control.dataset.idea ? JSON.parse(control.dataset.idea) : {repo:filterState().repo};
      activeDetail = null;
      ++renderDetail;
      const titles = {"add-idea":"Add idea","finish-idea":"Record result","track-idea":"Track improvement","share-idea":"Review learning"};
      detail.innerHTML = drawerHead(titles[mode],mode==="share-idea"?"Shared with this project":"Saved locally") +
        ideaForm(entry,repositoryOptions(),mode);
      setupMeasures($("#idea-form",detail),entry);
      displayDialog();
    } else if (mode === "bookmark" || mode === "dismiss-reminder") {
      await updatePersonal(repo,id,control.dataset.kind,mode==="bookmark" ? {pinned:control.dataset.pin==="true"} : {remind_at:null});
    } else if (mode === "mark-reviewed") {
      await request("reviewed",{}, {through:control.dataset.through,repo:repo || undefined});
      await updateView();
    } else if (mode === "brief") {
      const view = state.render;
      const data = await request("brief",{repo,id});
      if (view !== state.render) return;
      detail.innerHTML = drawerHead("Agent brief",projectName(repo),repo) + `<div class="drawer-body"><pre>${escape(data.text)}</pre></div>`;
      displayDialog();
    } else if (mode === "brief-preference") {
      const enabled = control.dataset.enabled === "true";
      if (enabled && !window.confirm("Publish generated briefs during sync and after decisions? This updates managed brief files in the local checkout or commits them on an authorized GitHub branch.")) return;
      await request("repositories/briefs",{}, {repo,enabled});
      await render();
    } else if (mode === "setup-repo") {
      await openSetup(repo);
    } else if (mode === "show-instructions") {
      openInstructions();
    } else if (mode === "refresh-metadata") {
      await request("repository/metadata",{}, {repo});
      feedback("GitHub description refresh queued.");
      await status();
    } else if (mode === "copy-instructions") {
      const response = $("#instruction-status",drawer);
      try {
        await navigator.clipboard.writeText($(".instruction-guide",drawer).textContent);
        response.textContent = "Instructions copied.";
      } catch {
        response.textContent = "Clipboard unavailable. Select and copy the instructions below.";
      }
    } else if (["open-task","open-artifact","open-run","open-tool","open-goal"].includes(mode)) {
      if (searchDialog.open) searchDialog.close();
      const previous = activeDetail?.kind === "goal" ? activeDetail : activeDetail?.previous?.kind === "goal" ? activeDetail.previous : null;
      await openRecord(mode.slice(5),repo,id,{focus:true,previous});
    } else if (mode === "preview-format") {
      const body = control.closest(".drawer-body");
      body.querySelectorAll("[data-action=preview-format]").forEach(tab => {
        const pressed = tab === control;
        tab.setAttribute("aria-pressed", String(pressed));
        tab.classList.toggle("primary", pressed);
      });
      body.querySelectorAll("[data-preview]").forEach(view => { view.hidden = view.dataset.preview !== control.dataset.format; });
    } else if (mode === "preview") {
      if (searchDialog.open) searchDialog.close();
      await preview(repo,path);
    } else if (mode === "back-detail" && activeDetail?.previous) {
      const previous = activeDetail.previous;
      if (previous.kind === "preview") await preview(previous.repo,previous.path,previous.previous);
      else await openRecord(previous.kind,previous.repo,previous.id,{focus:true,previous:previous.previous});
    } else if (mode === "close-detail") closeDetail();
    else if (mode === "close-search") searchDialog.close();
    else if (mode === "copy") {
      await navigator.clipboard.writeText($("#prepared",drawer).textContent);
      control.textContent = "Copied";
      feedback("Prepared text copied.");
    } else if (mode === "copy-setup") {
      await navigator.clipboard.writeText($("pre", control.closest(".setup-record")).textContent);
      feedback("Agent setup prompt copied.");
    } else if (mode === "page") {
      await changePage(control);
    } else if (mode === "clear-filters") {
      if (["home","artifacts","agents","activity","goals"].includes(state.route.name)) {
        history.replaceState(null,"",pageUrl(state.route.name));
        state.route = route();
      }
      state.filters.delete(keyForRoute());
      listPages.delete(keyForRoute());
      await render();
    } else if (mode === "add-profile-link") {
      $("#profile-links").insertAdjacentHTML("beforeend",linkRow());
      $("#profile-links .link-row:last-child input").focus();
    } else if (mode === "remove-profile-link") {
      const row = control.closest(".link-row"), next = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      ($("input",next || undefined) || $('[data-action="add-profile-link"]')).focus();
    } else if (mode === "pick-color") {
      $("#profile-color").value = control.dataset.color;
      markSwatch();
    } else if (mode === "sync-repo") await runSync(repo);
    else if (mode === "remove-repo") {
      if (!window.confirm("Disconnect this repository? This removes project improvement notes, local imports, saved reminders, bookmarks and the archived decision history for this connection. Repository files stay on disk.")) return;
      await request("repositories/remove",{}, {repo});
      feedback("Repository disconnected."); await catalog(); await render(); await status();
    } else if (mode === "write-preference") {
      const enabled = control.dataset.enabled === "true";
      if (enabled && !window.confirm("Allow aiagent.pm to commit decisions to this repository’s branch?")) return;
      await request("repositories/authorize",{}, {repo,write_enabled:enabled});
      feedback(enabled ? "Write-back enabled." : "Write-back disabled."); await render();
    } else if (mode === "public-writes") {
      if (!window.confirm("This repository is public, or its visibility could not be checked. Your responses and the agent briefs committed there could be readable by anyone. Allow writes?")) return;
      await request("repositories/authorize",{}, {repo,write_enabled:true,public:true});
      feedback("Writes allowed for this repository."); await render();
    } else if (mode === "retry" || mode === "retry-confirm") {
      const confirm = mode === "retry-confirm";
      if (confirm && !window.confirm("Apply your saved response after the repository’s latest decision?")) return;
      await request("operation/retry",{}, {id,confirm});
      feedback("Retry queued.");
      watchWrite(id).catch(error => feedback(error.message,true));
    }
  } catch (error) { feedback(error.message,true); }
});
$("#refresh").addEventListener("click",() => runSync().catch(error => feedback(error.message,true)));
function openSearch() {
  if (drawer.open || searchDialog.open) return;
  searchDialog.showModal();
  $("#search-input").focus();
}
$("#global-search").addEventListener("click",openSearch);
document.addEventListener("keydown",event => {
  if (event.key === "/" && !event.ctrlKey && !event.metaKey && !event.altKey &&
      !event.target.closest("input,textarea,select,[contenteditable]") && !drawer.open) {
    event.preventDefault(); openSearch();
  }
});
let searchTimer;
let searchVersion = 0;
$("#search-input").addEventListener("input",event => {
  const q = event.target.value.trim();
  const sequence = ++searchVersion;
  clearTimeout(searchTimer);
  listPages.delete("search");
  if (!q) { $("#search-results").textContent = ""; return; }
  searchTimer = setTimeout(async () => {
    try {
      const results = await request("search",{q});
      if (sequence !== searchVersion) return;
      const items = results.map(item => {
        const list = {tool:"tools",skill:"skills",goal:"goals"}[item.type];
        const link = list || item.type === "project" || item.type === "agent";
        const scope = list ? pageUrl(list,{repo:item.repo,q:item.name}) : pageUrl(item.type,{repo:item.repo,id:item.id});
        return cardItem({name:item.name || item.id, meta:[humanize(item.type),projectName(item.repo),item.path || item.id].join(" · "),repo:item.repo,
          symbol:item.type === "agent" ? "bot" : item.type === "project" ? "folder" : "file",
          scope,action:link ? null : item.type === "report" ? "preview" : item.type === "decision" ? "open-task" : "open-" + item.type,
          attrs:item.type === "report" ? attr("repo",item.repo)+" "+attr("path",item.path) : recordAttrs(item.repo,item.id)});
      });
      $("#search-results").innerHTML = (items.length===60 ? '<p class="small muted">Showing up to 60 matches. Narrow your search for more precise results.</p>' : "") + pagedList("search","search results",items,
        visible => compactList(visible,"No matching records",""),"search");
    } catch (error) { if (sequence === searchVersion) $("#search-results").innerHTML = errorBox(error); }
  },180);
});

const [legacyView, legacyQuery] = location.hash.slice(1).split("?");
if (Object.hasOwn(views, legacyView)) history.replaceState(null, "", pageUrl(legacyView) + (legacyQuery ? "?" + legacyQuery : ""));
try {
  await catalog();
  await render();
  const {record,repo,id} = state.route.opts;
  if (repo && id && ["task","artifact","run"].includes(record)) await openRecord(record,repo,id,{focus:true});
  await status();

} catch (error) {
  content.innerHTML = title("Workspace unavailable") + errorBox(error);
  content.removeAttribute("aria-busy");
}

