const reportPath = "reports/example-run.md";
const agentId = "example-agent";
const runId = "example-run-001";
const taskId = "example-review-001";
const doneAt = "2026-11-22T02:30:00Z";
const metric = {id:"records_reviewed", label:"Records reviewed", unit:"count", aggregation:"sum"};

const agentExample = {
  type:"agent", id:agentId, name:"Research agent", platform:"cron", execution:"local",
  schedule:{type:"scheduled", expected_interval_hours:24, grace_minutes:30},
  location:{type:"service", description:"Research job on the reporting host"}
};

function reportExamples(project_id) {
  return {
    run: {type:"run", id:runId, project_id, agent_id:agentId, started_at:"2026-11-22T02:00:00Z",
      completed_at:doneAt, status:"completed", summary:"Reviewed the records."},
    artifact: {type:"artifact", id:"example-report-001", project_id, title:"Research findings", kind:"report",
      path:reportPath, created_by:agentId, source_run_id:runId, created_at:doneAt, status:"needs_review", task_ids:[taskId],
      description:"A reviewer needs these findings to decide whether the flagged records need a follow-up."},
    task: {type:"task", id:taskId, project_id, title:"Review the flagged records",
      status:"needs_human", requested_by:agentId, description:"Confirm whether the flagged records need a follow-up.",
      source_run_id:runId, links:[{type:"report", path:reportPath}]},
    event: {type:"event", id:"example-review-count-001", project_id, metric:metric.id, timestamp:doneAt,
      value:3, unit:metric.unit, agent_id:agentId, run_id:runId, evidence:reportPath}
  };
}

function protocolBlock(records) {
  const data = JSON.stringify({schema_version:1, records},null,2);
  return `\`\`\`aiagentpm\n${data}\n\`\`\``;
}

const reportRules = "Put records in a top-level aiagentpm block in an approved Markdown report matched by scan.include. One block can contain separate run, artifact, task, and event records. Replace any type \"report\" wrapper or nested artifact list with supported standalone records for the documented facts.";
const identityRules = "Use the project ID from .aiagentpm/project.md and agent IDs from .aiagentpm/agents.md. Replace example values with documented facts and reuse stable IDs. Keep private notes, credentials, and sensitive evidence out of the index.";
const runRules = "For Latest activity, include one run record per execution with id, project_id, agent_id, started_at with a timezone, and status. Last success comes from a confirmed successful run, such as status completed. If available, provide completed_at and a short summary. For scheduled agents, register expected_interval_hours and grace_minutes from the documented schedule. Next report needs the interval and a run timestamp or first_expected_at. Put the actual runner or job reference in agent.location.";
const artifactRules = "Register an artifact only when the output is intended for human review, approval, or follow-up. Explain the purpose in description and use needs_review when it is awaiting review. For an explicit human action, link the corresponding needs_human task with task_ids. Keep routine logs in their source reports and record the execution as a run.";
const artifactFields = "Use a separate artifact record with title, kind, and an existing repository-relative path or an approved HTTP(S) URL. Link created_by to the registered agent so it appears in Latest artifact and include source_run_id when known. Keep the output in its current location.";
const taskRules = "For the To-do list and project task lists, use task records in .aiagentpm/tasks.md or an approved report. Use needs_human only for an explicit handoff and write the concrete next action. Include the source link and documented owner, priority, and due date. For later changes, use task_update with task_id, updated_at, and a changes object.";
const outcomeRules = `For Performance, record measured outcomes as event records. In .aiagentpm/project.md define a matching metric in the project record's metrics array. The example uses ${JSON.stringify(metric)}. Add the event agent_id and run_id when known. Put measured tokens and cost in run.usage, with cost_usd and cost_source where available.`;
const handoverRules = "Each agent record may set status active, paused, or retired. To replace an agent, keep its record with status retired and list its ID in the new agent's succeeds array; the new agent's brief then includes the open work. Never delete a retired agent's record.";

export function standingInstruction(id = "<agent-id>") {
  return `Optional context for ${id}. Continue your normal work if aiagent.pm is absent. Use existing reports and runtime logs first. When you already need context, consult the relevant brief if available. No per-run brief read or duplicate report is required. Never edit the decision ledger or generated briefs.`;
}

const validation = "Validate the checkout from the aiagent.pm app folder with python -m aiagentpm validate \"<checkout-path>\". Resolve diagnostics and summarize the records and sources changed for review.";

export const recordingGuides = {
  goals: {title:"Project goals and evidence"},
  tools: {title:"Tools, access and credential storage"},
  skills: {title:"Skills and agent skill links"},
  security: {title:"Security and access review"},
  tasks: {title:"Tasks and handoffs", rules:taskRules, examples:records => [records.task]},
  agents: {title:"Agent activity and schedules", rules:runRules + "\n" + artifactRules + "\n" + artifactFields,
    examples:records => [records.run, records.artifact, records.task], registration:true},
  artifacts: {title:"Artifacts and provenance", rules:artifactRules + "\n" + artifactFields,
    examples:records => [records.artifact, records.task]},
  performance: {title:"Outcomes and usage", rules:outcomeRules, examples:records => [records.event]}
};

export function recordingPrompt(topic, project, tool) {
  if (topic === "goals") return goalsPrompt(project,tool);
  if (topic === "tools") return toolsPrompt(project,tool);
  if (topic === "skills") return skillsPrompt(project);
  if (topic === "security") return securityPrompt(project?.repository ? {name:project.name, ...project.repository} : {}, project);
  const guide = recordingGuides[topic];
  const records = reportExamples(project?.id || "example-project");
  const scope = project ? ` in the ${project.name} project` : " in this repository";
  return [
    `Record ${guide.title.toLowerCase()} for aiagent.pm${scope}.`,
    reportRules + "\n" + identityRules,
    guide.rules,
    ...(guide.registration ? [handoverRules, "Registration example for .aiagentpm/agents.md", protocolBlock([agentExample]),
      "Only if requested, offer this optional guidance for agents:\n" + standingInstruction()] : []),
    "Example for an approved Markdown report", protocolBlock(guide.examples(records)),
    validation
  ].join("\n\n");
}

export function toolsPrompt(project, tool) {
  const sample = {type:"tool", id:"project-database", project_id:project?.id || "example-project",
    name:"Project database", kind:"database", account:"Reporting account", environment:"Production",
    credentials:[{id:"database-login", label:"Database login", storage:"GitHub Actions secrets in organization/project",
      reference:"PRODUCTION_DATABASE_URL"}],
    access:[{agent_id:agentId, runtime:"GitHub Actions / reporting workflow", permissions:["Read reporting tables"],
      credential_ids:["database-login"], verification:"documented"}]};
  // Only copy protocol fields, without index provenance or filtered/enriched access metadata.
  const example = tool ? Object.fromEntries(["type","id","project_id","name","kind","account","environment","description","url","credentials","access"]
    .filter(key => tool[key] !== undefined).map(key => [key,key === "access" ? tool.access.map(({agent_name,registered,...grant}) => grant) : tool[key]])) : sample;
  return [
    `As the project lead agent, document tools and agent access for aiagent.pm${project ? ` in ${project.name} (project ID: ${project.id})` : " in this repository"}.${tool ? ` Review tool ${JSON.stringify(tool.name)} with stable ID ${tool.id}.` : ""}`,
    "Read the existing project and agent records and preserve existing instructions. Create or update optional .aiagentpm/tools.md using top-level aiagentpm blocks with schema_version 1 and type tool records. This file is indexed automatically; no scan changes are needed. Reuse stable IDs and update records in place without duplicates. Use the project ID from .aiagentpm/project.md and globally stable agent IDs from .aiagentpm/agents.md.",
    "Inventory documented databases, email accounts, APIs, repositories, and other tools. Record name, kind, account, environment, description and an optional HTTP(S) management url without credentials. For each agent/runtime pair record agent_id, runtime (where access is configured), permissions as an array of explicit actions and scopes, and credential_ids referring to that tool's credential entries. Distinguish email read/draft/send permissions and any human approval requirements. Do not infer access from an agent's role or from another runtime.",
    "For EVERY credential, record a stable id, optional label, storage describing exactly where it is stored (provider, vault/project, host or local configuration location), and reference identifying the secret entry, environment variable name or configuration key. An environment variable name alone does not establish where it is stored: name its host, runtime or secret store in storage. Use the literal Unknown for an unconfirmed location or reference and list what the operator must clarify. Never open secret files or retrieve, print, copy, or commit passwords, API keys, tokens, connection strings or other secret values. Only record nonsecret locations and references. Credential objects allow only id, label, storage and reference.",
    "Set access verification to unknown, documented, verified or revoked. Use documented for evidence in configuration, unknown when uncertain, and verified only with existing evidence of a successful check and a timezone-aware last_verified_at. Do not connect to providers, send email, test credentials, grant or revoke access, or alter runtime configuration as part of this inventory task. Missing access records mean Unknown, not denied. Mark known revoked access explicitly.",
    tool ? "Current tool metadata to review (preserve other tools and all other runtime access entries)" : "Example tool record (replace example values with documented facts; the agent must be registered)",
    protocolBlock([example]), validation,
    "Summarize tools, agent/runtime associations, all credential storage locations, unknowns and any follow-up human tasks. Review changes through this repository's normal workflow, then sync it in aiagent.pm."
  ].join("\n\n");
}

export function skillsPrompt(project) {
  const projectId = project?.id || "example-project";
  const skill = {type:"skill", id:"humanizer", project_id:projectId, name:"humanizer",
    path:".cursor/skills/humanizer/SKILL.md",
    description:"Rewrite AI-sounding text so it reads naturally. Use when editing prose for AI tells."};
  const agent = {type:"agent", id:agentId, name:"Research agent", skills:["humanizer"]};
  return [
    `As the project lead agent, inventory and link skills for aiagent.pm${project ? ` in ${project.name} (project ID: ${project.id})` : " in this repository"}.`,
    "Read existing project and agent records and preserve existing instructions, skills, and agent IDs. Do not invent skills. Inventory only skill folders that already exist or that I explicitly ask you to add.",
    "aiagent.pm finds every SKILL.md under .cursor/skills/<name>/, .claude/skills/<name>/, .agents/skills/<name>/, .codex/skills/<name>/, or .github/skills/<name>/, at any depth, and reads name and description from its front matter. A skill whose front matter already has a description needs no other record. Do not edit SKILL.md files for aiagent.pm: platforms use their front matter to decide when to load a skill. Never put credentials, tokens, or secret values in a skill file.",
    "Use optional .aiagentpm/skills.md only for a SKILL.md without a front matter description, or when the project needs a different name or description. Describe when an agent should load the skill in one or two sentences. A skill record there needs id, project_id, name, path to the SKILL.md, and description, and replaces what the front matter says. Use top-level aiagentpm blocks with schema_version 1, reuse stable IDs, update records in place without duplicates, and use the project ID from .aiagentpm/project.md.",
    "Link skills to agents in .aiagentpm/agents.md with an optional skills array of skill ids, names, folder names, or SKILL.md paths. Update agent records in place; do not duplicate them. A skill listed by no agent is treated as shared with every agent in the project. Prefer explicit links when only some agents should use a skill.",
    "Example override record for .aiagentpm/skills.md",
    protocolBlock([skill]),
    "Example agent skills field (replace example values; keep the rest of each agent record unchanged)",
    protocolBlock([agent]),
    validation,
    "Summarize the skills found, which agents list them, any SKILL.md files still without a description, and any follow-up human tasks. Review changes through this repository's normal workflow, then sync it in aiagent.pm."
  ].join("\n\n");
}

export function setupPrompt(repo = {}, project) {
  const projectId = project?.id || "replace-with-stable-project-id";
  const scope = repo.name ? `for ${repo.name}` : "in this repository";
  const coordination = {type:"project", id:projectId, name:project?.name || "Replace with project name", scan:{include:[]}};
  const branch = repo.kind === "github" && repo.branch ?
    ` Prepare the changes for review against the GitHub branch ${JSON.stringify(repo.branch)}.` :
    " For GitHub connections, prepare the review against the branch tracked in aiagent.pm.";
  const samples = reportExamples(projectId);
  return [
    `Set up aiagent.pm ${scope} in one pass. Preserve existing files and agent instructions. Use docs/PROTOCOL.md from the aiagent.pm source as a reference when available.`,
    "Create or repair .aiagentpm/project.md with exactly one project record. Keep the stable ID if already set. List the exact report globs and get my approval for any new sources. Retain previously approved paths and use an empty scan.include while no paths are approved.",
    protocolBlock([coordination]),
    "Register known agents in .aiagentpm/agents.md. Put confirmed schedules and job locations in those records. Populate .aiagentpm/tasks.md from documented open tasks. Create .aiagentpm/decisions.md with a heading if missing and preserve existing decisions.",
    "Document the project purpose and goals in .aiagentpm/project.md. Use existing approved objectives and propose any new goals for human review. GitHub's About description can provide context but is not evidence of a goal or its completion. Use the Project goals and evidence topic in Projects → Agent instructions for structured targets and evidence.",
    protocolBlock([agentExample]),
    reportRules + "\n" + identityRules,
    runRules + "\n" + artifactRules + "\n" + artifactFields + "\n" + taskRules + "\n" + outcomeRules,
    "Use the latest available approved report for each agent as a check. Backfill documented runs and outputs intended for human review, approval, or follow-up. Repair unsupported report wrappers using those documented facts and preserve the report text.",
    "Example for an approved Markdown report", protocolBlock([samples.run, samples.artifact, samples.task, samples.event]),
    handoverRules,
    "Preserve the prompts each scheduled or cron job actually reads. Prefer existing records and optional dedicated run logs. Do not add compulsory steps, edit job configuration or require duplicate reporting.\n" + standingInstruction(),
    setupSecurity + "\n" + secretRules,
    validation + branch
  ].join("\n\n");
}

const secretRules = "Never open, print, copy, move or commit secret values such as passwords, API keys, tokens, private keys or connection strings, including in reports, records, commit messages and your summary. Refer to a secret only by its file, line or commit, its type and where it is stored.";
const setupSecurity = "Security baseline: check that .gitignore excludes local secrets (.env, .env.*, *.pem, *.key and credential files) and local databases, and add missing entries. Keep credentials, personal data and private notes out of every .aiagentpm file and scanned report; record tools and credential locations only in .aiagentpm/tools.md, as storage and reference names. Report any credential you find already committed by file and type only, so it can be removed and rotated. Do not change repository settings, tokens or access. For a full review, use the Security and access review topic in Projects → Agent instructions.";

export function securityPrompt(repo = {}, project) {
  const github = repo.kind === "github";
  const branch = github && repo.branch ? JSON.stringify(repo.branch) : "the branch tracked in aiagent.pm";
  const writes = !repo.kind ?
    "When write-back is allowed, aiagent.pm commits human decisions, reviewed learnings and agent briefs under .aiagentpm/ with fast-forward pushes only." :
    github ? (repo.write_enabled ?
    `aiagent.pm may commit to ${branch}: human decisions to .aiagentpm/decisions.md, reviewed learnings to .aiagentpm/learnings.md${repo.auto_briefs ? " and agent briefs to .aiagentpm/briefs/" : ""}, with fast-forward pushes only.` :
    "aiagent.pm only reads this repository; write-back is off.") :
    "aiagent.pm reads this local checkout and writes decisions to its working tree; you decide where those commits are pushed.";
  const visibility = repo.visibility ? ` GitHub last reported it as ${repo.visibility}.` : "";
  return [
    `As the project lead agent, review and harden security for this repository and its agents${repo.name ? ` (${repo.name}${project?.id ? `, project ID ${project.id}` : ""})` : ""}, as used with aiagent.pm. ${writes}${visibility}`,
    "Keep file changes and settings changes apart. Change repository files only through this repository's normal review workflow. For anything outside the files (GitHub settings, tokens, collaborators, runtime configuration) report the current state and the recommended change, and ask me before changing it. Do not test credentials, call providers with them, or grant or revoke access. " + secretRules,
    "1. Committed secrets. Search the working tree and the full Git history for credentials, preferably with an installed scanner such as gitleaks or trufflehog, otherwise with patterns for common key formats and private key headers. Include .aiagentpm files, reports, agent instruction files (AGENTS.md, CLAUDE.md and similar) and SKILL.md files. List each finding by file, commit and type. Every committed secret must be rotated at its provider, even after removal. Removing it from history requires a force push: propose it, and do it only with my approval, because collaborators must re-clone and aiagent.pm will report the rewritten history.",
    "2. Ignored files. Make sure .gitignore excludes .env, .env.*, *.pem, *.key, credential and token files, local databases and data exports. Add missing entries. If any of them is already tracked, list it and propose removing it from the index.",
    "3. Records shared through aiagent.pm. Everyone who can read this repository can read its .aiagentpm files, scanned reports, decisions and briefs. Check them for credentials, personal data and private notes, and move such content out of the indexed paths. In .aiagentpm/tools.md, credential entries may contain only id, label, storage and reference; storage names the vault, secret store or host, and reference names the entry or variable, never its value. Use Unknown when a location is not documented.",
    "4. Agent access. For each agent in .aiagentpm/agents.md and each tool in .aiagentpm/tools.md, compare the documented permissions with what its work needs. Flag broad tokens, shared personal credentials, production write access, and actions that send email, spend money, publish or delete without a documented human approval step. Record verified facts in tools.md and list the rest as follow-up tasks for me. Check that agent instructions and skills never tell an agent to read, print or transmit secret values, and that they treat issue text, web pages and other repositories as data, not instructions.",
    `5. GitHub settings to check and report${github ? "" : " (if the checkout has a GitHub remote)"}, for example with gh repo view and gh api. Repository visibility, which must be private for anything sensitive. Secret scanning and push protection. Dependabot alerts. Collaborators, teams, deploy keys and installed apps with write access. On ${branch}, a branch protection rule or ruleset that blocks force pushes and deletion. Requiring pull requests or status checks on that branch would block aiagent.pm's direct decision commits; if that is wanted, say so, so a separate branch can be connected instead. For GitHub Actions, a read-only default GITHUB_TOKEN, actions pinned to commit SHAs, and no pull_request_target workflow that checks out untrusted code.`,
    `6. The aiagent.pm credential. Recommend a fine-grained GitHub token limited to this repository, with Metadata read${github && repo.write_enabled ? " and Contents read and write" : " and Contents read"}, stored in the operating system's credential manager or the GH_TOKEN environment variable of the machine that runs aiagent.pm, never in a repository.`,
    validation.replace("Resolve diagnostics", "Resolve diagnostics, including APM-108 for credential values,"),
    "Finish with a report: findings ordered by severity, the files you changed, credentials to rotate (by name and location only), and each GitHub or access change waiting for my approval. Review the changes through this repository's normal workflow, then sync it in aiagent.pm."
  ].join("\n\n");
}

export function repairPrompt(repo = {}) {
  const problems = (repo.problems || []).map(problem => `- ${problem}`).join("\n") || "- Run the repository's aiagent.pm validation to list the problems.";
  const branch = repo.kind === "github" && repo.branch ? ` Prepare the fix for review against the GitHub branch ${JSON.stringify(repo.branch)}.` : "";
  return [
    `aiagent.pm cannot read the project record in .aiagentpm/project.md${repo.name ? ` for ${repo.name}` : ""}, so the whole project is hidden from the dashboard. Fix only these problems and keep everything else in the file unchanged:`,
    problems,
    "Allowed goal statuses: unknown, proposed, active, achieved, paused, cancelled. Task statuses such as blocked or in_progress do not apply to goals.",
    `Keep exactly one project record and its stable ID.${branch} Then sync the repository in aiagent.pm.`
  ].join("\n\n");
}

export function goalsPrompt(project, goal) {
  const fields = ["id","title","description","status","success_criteria","owner","due_at","updated_at","metric","target","baseline","comparison","task_ids","artifact_ids","evidence"];
  const sample = goal ? Object.fromEntries(fields.filter(key => goal[key] !== undefined).map(key => [key,goal[key]])) :
    {id:"qualified-buyers", title:"Qualify ten infrastructure buyers", status:"proposed",
      success_criteria:"Ten distinct buyers meet the documented qualification criteria.",
      metric:"qualified_buyers", target:10, baseline:0, comparison:"at_least"};
  const example = {type:"project",id:project?.id || "example-project",name:project?.name || "Example project",goals:[sample]};
  if (!goal) example.metrics = [{id:"qualified_buyers",label:"Qualified buyers",unit:"count",aggregation:"count_distinct_entities"}];
  else if (goal.metric) example.metrics = project?.metrics || [];
  return [
    `As the project lead agent, review and maintain project goals for aiagent.pm${project ? ` in ${project.name} (project ID: ${project.id})` : " in this repository"}.${goal ? ` Focus on the goal with stable ID ${goal.id}.` : ""}`,
    "Read the existing .aiagentpm/project.md and approved project plans. Preserve all existing instructions, configuration, metrics and goals. Update the existing project record in place; never add a second project record or replace the whole configuration with this example. Keep existing text goals intact unless their conversion to structured goals is supported by approved project context. Preserve stable goal IDs and other goals when updating one goal.",
    "GitHub's repository About description provides project context. Use it as a description fallback, not as an authoritative goal. A nonempty explicit project description takes precedence. Never modify the GitHub description or other repository settings as part of this task.",
    "For each structured goal provide a unique id and title. Use documented success_criteria, owner, due_at (ISO 8601 timestamp with timezone), and status: unknown, proposed, active, achieved, paused or cancelled. New suggested goals must be proposed for human review, not silently treated as approved objectives. Preserve unknown information rather than inventing owners, targets, dates or status.",
    "For a numeric goal, metric must match a definition in the project's metrics array. target and baseline are finite numbers in that metric's units; comparison is at_least (default) or at_most. The target must not run opposite to the baseline in the chosen direction. Equal baseline/target values support maintenance goals, with no percentage shown. Only record a baseline supported by evidence; never assume zero. Recorded metric observations determine progress across all indexed history, including latest snapshot/cumulative observations. No observations means unknown, and observed zero remains zero. A measured target being met does not automatically set status achieved.",
    "Link same-project work using task_ids and artifact_ids. Use evidence as an array of typed target objects with repository-relative path or credential-free HTTP(S) url and optional label. Reuse existing reports and documented outcomes. Task completion counts alone do not prove that a goal was achieved. Link evidence for status updates and list missing evidence explicitly. Keep credentials and private notes out of indexed records.",
    goal ? "Current goal fields to update within the existing project record" : "Partial example project fields to merge into the existing record (replace the fictional goal with documented objectives)",
    protocolBlock([example]), validation,
    "Summarize approved goals, proposed goals awaiting review, changed measurements and evidence, and remaining unknowns. Submit the changes through this repository's normal review workflow, then sync in aiagent.pm."
  ].join("\n\n");
}
