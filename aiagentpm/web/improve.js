// Recommendations are derived from indexed evidence. Tracking stores a private baseline.
import {attr,badge,button,dateLabel,disclosure,escape,field,num,panel,projectTag,rateFormat,recordButton,select,text,viewAnchor} from "./ui.js";

let cards = {};
function amount(metric, value) {
  if (value == null) return "Unknown";
  if (metric.aggregation==="rate") return rateFormat.format(value);
  return num(value)+(metric.unit==="count" ? "" : " "+metric.unit);
}

function reading(metric) {
  return metric ? `${amount(metric,metric.value)} · ${num(metric.samples)} ${metric.samples===1?"observation":"observations"} · ${metric.start} – ${metric.end}` : "Unavailable";
}

function comparison({baseline,current},finished) {
  if (!baseline) return "";
  const same = current?.end===baseline.end && current.value===baseline.value && current.samples===baseline.samples;
  const latest = same ? `<p class="muted">${finished?"Reviewed in the same measurement period.":"No later measurement period yet."}</p>` :
    `<p>${finished?"At review":"Latest"} · ${escape(reading(current))}</p>
    ${current && current.start<=baseline.end ? '<p class="muted">These periods overlap.</p>' : ""}`;
  return `<div class="experiment-measures"><strong>${escape(baseline.label)} · 7 days (UTC)</strong>
    <p>At start · ${escape(reading(baseline))}</p>${latest}</div>`;
}

function changes(projectName,pagedList) {
  const rows = [];
  for (const [repo,card] of Object.entries(cards)) {
    for (const [metric,m] of Object.entries(card.metrics)) {
      if (m.previous==null || m.value==null || m.previous===m.value) continue;
      const goal = Object.values(card.goals).find(g=>g.metric===metric && g.status==="active" && g.target!=null);
      const direction = goal && ((m.value>m.previous) !== (goal.comparison==="at_most"));
      const area = goal ? (direction?"Toward goal":"Away from goal") : (m.value>m.previous?"Increased":"Decreased");
      const idea = {repo,metric,goal:goal?.id,area:"Experiment",title:"Investigate "+m.label,
        evidence:`${m.label} in the previous week · ${amount(m,m.previous)} (${num(m.previous_samples)} ${m.previous_samples===1?"observation":"observations"})`};
      rows.push(`<article class="idea"><div class="idea-label">${badge(area,direction?"green":"")} ${projectTag(repo,projectName(repo))}</div>
        <div><h3>${escape(m.label)} · ${escape(amount(m,m.previous))} → ${escape(amount(m,m.value))}</h3>
        <p class="muted">${num(m.previous_samples)} → ${num(m.samples)} observations · Week ending ${m.end}${goal?" · "+escape(goal.title):""}</p></div>
        ${button("Test an idea","track-idea","","",attr("idea",JSON.stringify(idea)))}</article>`);
    }
  }
  return rows.length ? panel("What changed this week",rows.slice(0,3).join("")+
    (rows.length>3 ? disclosure("More changes · "+(rows.length-3),pagedList("changes","changes",rows.slice(3),list=>list.join("")),"more-changes"):""),
    "","Last 7 complete days vs. the previous 7 across each project (UTC). Check coverage before drawing conclusions.") : "";
}

function evidenceLink(item) {
  if (item.page==="task") return recordButton("Source task","task",item.repo,item.task);
  if (item.page==="agent") return viewAnchor("Agent history","agent",{repo:item.repo,id:item.agent});
  if (item.page==="settings") return viewAnchor("Diagnostics","settings");
  if (item.page==="project") return viewAnchor("Outcomes","project",{repo:item.repo,tab:"results"});
  if (item.page==="tracking") return viewAnchor("Monitoring health","tracking");
  return "";
}

export function improvementPanel({ideas,saved,cards:projectCards,learnings},projectName,pagedList) {
  cards = projectCards;
  const tracked = new Set(saved.map(i=>i.id));
  const current = new Map(ideas.map(i=>[i.id,i]));
  const active = saved.filter(i=>!i.result);
  const completed = saved.filter(i=>i.result);
  const suggestions = ideas.filter(i=>!tracked.has(i.id) && i.task);
  const checks = ideas.filter(i=>!tracked.has(i.id) && !i.task);
  function rows(items) {
    return items.map(item=>{
      const stored = tracked.has(item.id);
      const latest = current.get(item.id);
      const card = cards[item.repo];
      const info = item.details || {};
      const shared = learnings.some(l=>l.id===info.learning_id && l.repo===item.repo);
      const share = shared ? badge("Shared","green") : card && card.project_id===info.project_id ?
        button("Share learning","share-idea","","",attr("idea",JSON.stringify(item))) : "";
      const action = button(stored?"Record result":"Track",stored?"finish-idea":"track-idea","","",attr("idea",JSON.stringify(item)));
      return `<article class="idea">
        <div class="idea-label">${badge(item.area)} ${item.repo?projectTag(item.repo,projectName(item.repo)):"Workspace"}</div>
        <div><h3>${escape(item.title)}</h3>
        ${info.goal_title?`<p>Goal · ${escape(info.goal_title)}</p>`:""}
        ${item.evidence?`<p class="muted">${stored?"At start · ":""}${escape(item.evidence)}</p>`:""}
        ${stored && latest && latest.evidence!==item.evidence?`<p>Current view · ${escape(latest.evidence)}</p>`:""}
        <p>${escape(item.plan)}</p>
        ${comparison(info,item.result)}
        ${item.result?`<p><strong>Result · ${escape(dateLabel(item.updated_at))}</strong> ${escape(item.result)}</p>`:""}
        </div><div class="cluster">${evidenceLink(latest || item)}${item.result?share:action}</div></article>`;
    }).join("");
  }
  const render = (key,label,items) => panel(label,rows(items.slice(0,3)) +
    (items.length>3 ? disclosure("Show "+num(items.length-3)+" more",pagedList(key,label,items.slice(3),rows),key+"-more") : ""));
  return `<div class="stack improvements">
    ${active.length?render("trying","In progress",active):""}
    ${changes(projectName,pagedList)}
    ${suggestions.length?render("suggestions","Project suggestions",suggestions):""}
    ${completed.length?disclosure("Recorded results · "+num(completed.length),pagedList("results","results",completed,rows),"idea-results"):""}
    ${learnings.length?panel("Shared learnings",pagedList("learnings","learnings",learnings,items=>items.map(i=>`
      <article class="idea"><div class="idea-label">${projectTag(i.repo,projectName(i.repo))} · ${escape(dateLabel(i.created_at))}</div>
        <div><h3>${escape(i.title)}</h3><p>${escape(i.finding)}</p><p>Applies to · ${escape(i.scope)}</p>
        <p class="muted">Evidence · ${escape(i.evidence)}</p></div>
        ${button("Source · line "+i.line,"preview","file","",attr("repo",i.repo)+" "+attr("path",".aiagentpm/learnings.md"))}</article>`).join(""))):""}
    ${checks.length?disclosure("Monitoring checks · "+num(checks.length),pagedList("checks","checks",checks,rows),"idea-checks"):""}
    <p class="small muted">Experiments and weekly changes follow the project filter. Dates and attribution apply to performance and monitoring checks.</p>
  </div>`;
}

export function setupMeasures(form,item) {
  const box = form.querySelector(".measure-fields");
  if (!box) return;
  function populate() {
    const card = cards[form.elements.repo.value];
    if (!card) { box.innerHTML=""; return; }
    const goals = Object.values(card.goals).map(g=>[g.id,g.title]);
    const metrics = Object.entries(card.metrics).map(([key,m])=>[key,m.label]);
    box.innerHTML = (goals.length ? select("goal","Goal (optional)",[["","No goal"],...goals],item.goal,true):"")+
      (metrics.length ? select("metric","Metric (optional)",[["","No metric"],...metrics],item.metric,true):"")+
      '<p class="small muted" aria-live="polite"></p>';
    const {goal,metric} = form.elements;
    function update() {
      const m = card.metrics[metric?.value];
      box.querySelector("p").textContent = m ? "Starting value · "+reading(m)+". Compares rolling 7-day periods across this project (UTC).":"";
    }
    if (goal) goal.onchange = () => {
      if (metric) metric.value = card.goals[goal.value]?.metric || "";
      update();
    };
    if (metric) metric.onchange = update;
    update();
  }
  form.elements.repo.onchange = populate;
  populate();
}

export function ideaForm(item,projects,mode) {
  const result = mode==="finish-idea";
  const custom = mode==="add-idea";
  const hidden = (name,value)=>`<input type="hidden" name="${name}" value="${escape(value)}">`;
  const note = (name,label,value="",required=true)=>`<label class="field">${label}
    <textarea rows="3" name="${name}" maxlength="2000" ${required?"required":""}>${escape(value)}</textarea></label>`;
  if (mode==="share-idea") {
    const card = cards[item.repo];
    const project = projects.find(([repo])=>repo===item.repo)?.[1];
    const {baseline,current} = item.details;
    const evidence = baseline ? `${baseline.label} · Seven-day periods (UTC)\nAt start · ${reading(baseline)}\nAt review · ${reading(current)}` : "";
    const destination = card.destination ? `Commit and push to ${item.repo} on ${card.destination}` : "Save to the local checkout for Git review";
    return `<form class="drawer-body stack" id="idea-form" ${attr("id",item.id)}>
      ${hidden("action","publish")}${hidden("repo",item.repo)}${hidden("project_id",item.details.project_id)}
      ${hidden("destination",card.destination || "local")}
      <strong>${escape(project)} · .aiagentpm/learnings.md</strong>
      <p>${escape(destination)}. Review the fields below for private details. These fields and record metadata will be shared. Project briefs may include this finding.</p>
      ${field("title","Title","text",item.title,"required maxlength=300")}
      ${note("finding","What did you learn?",item.result)}
      ${note("scope","Where does it apply? Include limitations.")}
      ${note("evidence","Supporting evidence or source",evidence)}
      <p role="alert" id="action-feedback"></p>
      ${card.writable ? `<button class="button primary" type="submit">${card.destination?"Commit and push learning":"Save learning to checkout"}</button>`:
      "<p>Enable write-back in Settings to share this learning.</p>"}
    </form>`;
  }
  return `<form class="drawer-body stack" id="idea-form" ${attr("id",item.id || "")}>
    ${hidden("action",result?"finish":"track")}
    ${result ? `<strong>${escape(item.title)}</strong><p>${escape(item.plan)}</p>${comparison(item.details,false)}${note("result","What changed? How did you measure it?")}` :
      `${custom ? select("repo","Project",[["","Workspace"],...projects.filter(([repo])=>cards[repo])],item.repo,true) : hidden("repo",item.repo)}
       ${field("area","Area","text",item.area || "Process","required maxlength=80")}
       ${field("title","What could improve?","text",item.title,"required maxlength=300")}
       <div class="measure-fields"></div>
       ${note("evidence","Starting point (optional)",item.evidence,false)}
       ${note("plan","Change to try and how to check it",item.plan)}`}
    <p class="small muted">Only a private note is saved. Agents and schedules continue unchanged.</p>
    <p role="alert" id="action-feedback"></p>
    <button class="button primary" type="submit">${result?"Save result":"Save idea"}</button>
  </form>`;
}
