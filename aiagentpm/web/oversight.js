// Review choices stay local. Never send them to a repository or an agent.
import {ago,attr,badge,button,dateLabel,empty,escape,field,humanize,icon,num,pageUrl,panel,
  projectTag,recordAttrs,recordButton,repoDot,table,text,viewAnchor} from "./ui.js";

export function attentionBar(data) {
  const items = [
    ["Needs me",data.totals.human,"people","home",{human:1}],
    ["Blocked",data.totals.blocked,"alert","home",{status:"blocked"}],
    ["Overdue",data.totals.overdue,"clock","home",{overdue:1}],
    ["Agent issues",data.checks.length,"bot","agents",{health:"issues"}]
  ];
  const offline = data.repositories.filter(r=>r.status==="unavailable").length;
  return `${offline?`<div class="notice warning sync-notice">${num(offline)} ${offline===1?"source is":"sources are"} unavailable. Showing cached records. ${viewAnchor("Check monitoring health","tracking")}</div>`:""}
    <nav class="attention-bar" aria-label="Workspace attention">${items.map(([label,count,symbol,page,filters])=>
    `<a href="${escape(pageUrl(page,filters))}">${icon(symbol)}<strong>${num(count)}</strong>${label}</a>`).join("")}</nav>
    <div class="review-links">${viewAnchor(data.review.since ? num(data.review.changes)+(data.review.changes===1?" file":" files")+" since review" : "Review indexed files","activity",{},"clock")}
    ${viewAnchor("Bookmarks","activity",{mode:"bookmarks"},"flag")}
    ${viewAnchor("Important artifacts","artifacts",{important:1},"file")}</div>`;
}

export function rejectedNote(rejected, projectName) {
  return rejected.map(item=>`<div class="notice warning rejected-notice"><strong>${projectTag(item.repo,projectName(item.repo))}</strong>
    ${num(item.records)} ${item.records===1?"record was":"records were"} left out of the index.
    ${item.fixes.map(escape).join(" ")} ${viewAnchor("Show locations","settings",{diagnostics:1})}</div>`).join("");
}

function checkReasons(item) {
  const reasons = [];
  if (item.failed) reasons.push(item.failed===1 ? "The last run reported a failure." : `The last ${num(item.failed)} runs reported failures.`);
  if (item.missed && item.basis==="history") {
    const days = Math.round((Date.now()-Date.parse(item.last_report))/86400000);
    reasons.push(`No run reported for ${num(days)} days. Its longest recent gap was ${num(item.usual_gap_days)} ${item.usual_gap_days===1?"day":"days"}.`);
  } else if (item.missed) {
    const times = item.unreported.length ? item.unreported : [item.expected];
    const shown = times.slice(-3).map(time=>dateLabel(time,true)).join(" · ");
    reasons.push((times.length===1 ? "No report for the run expected " : `No report for ${num(times.length)}${times.length>=50?" or more":""} scheduled runs${times.length>3?", most recently":":"} `)+shown+".");
  }
  if (item.partial) reasons.push(`The last ${num(item.partial)} runs were reported as partial.`);
  return reasons;
}

export function checkPanel(checks) {
  if (!checks.length) return "";
  const rows = checks.slice(0,6).map(item=>`<li class="report">
    <div class="report-head">${viewAnchor(item.name,"agent",{id:item.agent,repo:item.repo},"chevron")}
      <small class="muted">${projectTag(item.repo,item.project)} · ${item.last_report ? `last report <time datetime="${escape(item.last_report)}" title="${escape(dateLabel(item.last_report,true))}">${escape(ago(item.last_report))}</time>` : "no reports yet"}</small>
      ${badge(item.failed?"Reported failure":item.missed?"No report":"Partial runs",item.failed?"red":"amber")}</div>
    <p>${checkReasons(item).map(escape).join(" ")}</p>
    ${item.run ? recordButton("Open last run","run",item.repo,item.run) : ""}</li>`);
  return `<div id="agent-checks">${panel("Agents to check",`<ul class="report-list">${rows.join("")}</ul>`,
    viewAnchor(checks.length>6 ? "All "+num(checks.length) : "View agents","agents",{health:"issues"}),
    "An agent may have run without reporting. Check where it runs before starting it again.")}</div>`;
}

export function reportPanel(reports) {
  if (!reports.length) return "";
  const rows = reports.slice(0,12).map(item=>`<li class="report">
    <div class="report-head">${viewAnchor(item.name,"agent",{id:item.agent},"chevron")}
      <small class="muted">${projectTag(item.repo,item.project)} · <time datetime="${escape(item.at)}" title="${escape(dateLabel(item.at,true))}">${escape(ago(item.at))}</time></small>
      ${badge(item.status,["failed","error"].includes(item.status)?"red":item.status==="partial"?"amber":"")}</div>
    ${item.next_steps ? `<details><summary><span class="report-text">${escape(item.next_steps)}</span></summary></details>` :
      '<p class="muted">No next steps reported.</p>'}
    ${recordButton("Open run","run",item.repo,item.run)}</li>`);
  return panel("Latest from agents",`<ul class="report-list">${rows.join("")}</ul>`,viewAnchor("All agents","agents"),
    "Next steps in each agent’s own words. They are not confirmed tasks, and an old report does not mean a job failed.");
}

export function reviewText(review) {
  if (!review.changes) return "No unread files in this view.";
  const counts = Object.entries(review.counts || {}).map(([kind,n])=>
    num(n)+" "+kind.replace("_"," ")+(n===1?"":"s"));
  return (counts.length ? "New or updated records include "+counts.join(", ")+". " : "")+
    "Reviewing files leaves tasks and reminders open.";
}

export function storagePanel(storage) {
  const bytes = storage.file + storage.auxiliary;
  const size = n => n<1048576 ? num(Math.round(n/1024))+" KiB" : num(n/1048576)+" MiB";
  return panel("Local storage", `<div class="panel-content small">
    <strong>${size(bytes)} on disk</strong> · Database ${size(storage.file)} · Temporary SQLite files ${size(storage.auxiliary)}
    <p class="muted">${size(storage.reusable)} inside the database can be reused. Excludes project files and Git caches.</p></div>`);
}

export function reminders(review, projectName) {
  if (!review.reminders.length) return "";
  const rows = review.reminders.map(item=>{
    const attrs = recordAttrs(item.repo,item.decision || item.id)+" "+attr("kind",item.decision ? "decision" : item.type);
    return `<div class="reminder">${recordButton(item.name,item.type,item.repo,item.id)}
      <small>${projectTag(item.repo,projectName(item.repo))} · ${escape(dateLabel(item.due,true))}</small>
      ${button("Dismiss","dismiss-reminder","","",attrs)}</div>`;
  });
  return `<details class="panel reminders" ${review.due?"open":""}><summary>Follow-ups · ${review.due} due of ${rows.length}</summary>${rows.join("")}</details>`;
}

export function personalActions(item, localInput) {
  const pin = item.personal?.pinned;
  const attrs = recordAttrs(item.repo,item.id)+" "+attr("kind",item.type);
  const link = pageUrl("home",{record:item.type,repo:item.repo,id:item.id});
  return `<div class="personal-actions">
    ${button(pin?"Remove bookmark":"Bookmark","bookmark","flag","",attrs+" "+attr("pin",!pin))}
    <a class="text-link inline" href="${escape(link)}" target="_blank" rel="noopener">${icon("link")}Permalink</a>
    <details><summary>${item.personal?.remind_at ? "Reminder · "+dateLabel(item.personal.remind_at,true) : "Remind me"}</summary>
    <form id="reminder-form" class="cluster" ${attrs}>
    ${field("remind_at","Personal reminder","datetime-local",localInput(item.personal?.remind_at),"required")}
    <button type="submit" class="button">Set reminder</button>
    ${item.personal?.remind_at ? button("Clear","dismiss-reminder","","",attrs) : ""}
    </form></details></div>`;
}

// Only store in memory for the current tab. An evidence preview replaces the drawer DOM.
const drafts = new Map();
const draftKey = (form) => JSON.stringify([form.dataset.repo,form.dataset.id,form.id]);
export function rememberDraft(form) {
  if (form?.matches("#decision-form,#edit-form")) drafts.set(draftKey(form),Object.fromEntries(new FormData(form)));
}
export function clearDraft(repo,id,editing) {
  drafts.delete(JSON.stringify([repo,id,editing?"edit-form":"decision-form"]));
}
export function restoreDraft(drawer) {
  for (const form of drawer.querySelectorAll("#decision-form,#edit-form")) {
    for (const [key,value] of Object.entries(drafts.get(draftKey(form)) || {})) {
      const control = form.elements.namedItem(key);
      if (control && (control.type!=="select-one" || [...control.options].some(o=>o.value===value))) control.value=value;
    }
  }
}

export function trackingView(data, projectName, pagedTable) {
  const candidates = data.assignments.filter(a=>!a.registered).length;
  const repos = data.repositories.map(r=>[repoDot(r.repo)+viewAnchor(projectName(r.repo),"project",{repo:r.repo}),
    badge(r.status,r.status==="unavailable"?"red":"") + (r.missing_logs.length ? `<small>Missing log · ${text(r.missing_logs.join(", "))}</small>` : ""),
    text(r.group),num(r.files || 0),dateLabel(r.synced_at,true),dateLabel(r.observed,true),text(r.revision?.slice(0,9))]);
  const agents = data.assignments.map(a=>[
    a.registered ? viewAnchor(a.name,"agent",{repo:a.repo,id:a.id}) : text(a.id),
    projectTag(a.repo,projectName(a.repo)),a.registered ? badge("Registered","green") : badge("Discovered","amber"),
    text([...a.teams,...a.swarms].join(", ")),dateLabel(a.latest,true),num(a.run),num(a.task),num(a.artifact),
    a.run ? num(a.usage)+" / "+num(a.run) : "—"]);
  return `<div class="stack">
    ${panel("Repository coverage",pagedTable("sources","sources",["Project","Sync","Group","Files","Last sync","Indexed change","Revision"],repos,"Connect a repository in Settings."),"",
       "Check the last sync and indexed change separately. A missing report does not prove a failed run.")}
    ${panel("Reporting coverage",pagedTable("coverage","coverage",["Agent","Project","Registry","Teams and swarms","Last run","Runs","Tasks","Artifacts","Runs with usage"],agents,"No reported identities."),"",
      num(candidates)+" unregistered assignments inferred from credited work. Counts reflect indexed records only.")}
    ${data.skills.length ? panel("Skill references",table(["Project","Skill path","Finding"],data.skills.map(s=>[projectTag(s.repo,projectName(s.repo)),text(s.path),s.missing?"File missing":"Description missing"]))) : ""}
    </div>`;
}

export function activityTable(items, projectName) {
  if (!items.length) return empty("No activity in this view","Try another activity type or project.");
  const rows = items.map(item=>{
    const label = item.description || item.name;
    const action = ["task","run","artifact"].includes(item.type) ? recordButton(label,item.type,item.repo,item.id) :
      item.task_id ? recordButton(label,"task",item.repo,item.task_id) :
      item.path.toLowerCase().endsWith(".jsonl") ? text(label) :
      button(label,"preview","","row-link wrap",attr("repo",item.repo)+" "+attr("path",item.path));
    return [action + `<small class="muted wrap">${text(item.path)}</small>`,projectTag(item.repo,projectName(item.repo)),
      escape(humanize(item.type)),item.status?badge(item.status):"—",dateLabel(item.at,true)];
  });
  return table(["Record","Project","Type","State","When"],rows);
}
