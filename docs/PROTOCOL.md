# Repository protocol v1

The protocol is ordinary UTF-8 Markdown plus fenced JSON. [The machine-readable schema](../aiagentpm/schema-v1.json) describes the block shape. The Python validator also checks repository scope, dates, URLs, paths, schedule rules, and duplicate or conflicting records.

## Coordination files

| File | Records |
|---|---|
| `.aiagentpm/project.md` | Exactly one project and its scan rules |
| `.aiagentpm/agents.md` | Agent identities and project assignments |
| `.aiagentpm/tasks.md` | Curated priorities and explicit task updates |
| `.aiagentpm/decisions.md` | Append-oriented human decision ledger |
| `.aiagentpm/tools.md` (optional) | Tools, credential storage references, and agent/runtime access |
| `.aiagentpm/skills.md` (optional) | Skill descriptions that replace or add to a platform SKILL.md front matter |
| `.aiagentpm/learnings.md` (optional) | Project findings shared with agents |
| Dedicated JSONL files (optional) | Runtime run observations listed in `scan.run_logs` |
| Existing report Markdown | Runs, tasks, updates, artifacts and events |

Use a top-level backtick or tilde fence labeled `aiagentpm`. Include integer `schema_version` and a `records` array. Several blocks can share a file. JSON is authoritative for structured fields. Unknown fields are preserved. Invalid blocks and records produce diagnostics without stopping valid neighboring records.

````markdown
# Example

```aiagentpm
{
  "schema_version": 1,
  "records": [
    {"type": "project", "id": "example", "name": "Example"}
  ]
}
```
````

Every record needs a `type` and stable `id` of 1–160 characters. Start with a letter or digit and use letters, digits, dots, underscores, colons, or hyphens. Agent IDs are global and reused across assignments. Other IDs have repository and record-type scope. Give projects unique IDs in a workspace. Except for the project and agent records, include that repository's `project_id`.

Timestamps use ISO 8601 with an offset or `Z`. Sorting uses UTC and preserves the original values. Timezone configuration uses IANA names. UTC works on all platforms. Other named zones require system zone data or the optional `tzdata` package.

Paths are repository-relative with forward slashes. External URLs use HTTP or HTTPS without embedded credentials. Protect sensitive data in the original system and index a reference.

## Record fields

### Project

Requires `name`. Optional `description`, `website`, `timezone`, `goals` and `resources` describe the project. Resources use the target object described below.

A nonempty explicit `description` takes precedence over the cached GitHub About description. GitHub metadata is fetched separately from Git, during sync at most once per hour or through **Refresh GitHub description**. The dashboard shows the source and last successful refresh. Failure retains the last cached description and does not change Git synchronization status. Private repository metadata needs authorized GitHub API access.

`goals` accepts existing text strings and structured objects. Each object requires a unique stable `id` within the project and nonempty `title`. Optional fields are `description`, `success_criteria`, `owner` (person or agent label), timezone-aware `due_at` and `updated_at`, and `status`: `unknown` (default), `proposed`, `active`, `achieved`, `paused`, or `cancelled`; `completed` and `done` are read as `achieved`. New suggestions should remain proposed until reviewed. Text goals retain unknown tracking status. An invalid goal is skipped with a diagnostic; it does not invalidate the project record.

For numeric goals, `metric` references an ID in this project's `metrics`, `target` is a finite number, and `comparison` is `at_least` (default) or `at_most`. Optional numeric `baseline` must be evidenced; the target must not run opposite to it in the selected direction. Equal baseline and target values support maintenance goals without a percentage. Metric units apply to both. The dashboard uses all indexed observations, including local connector events with repository event IDs taking precedence. Snapshot/cumulative semantics match Performance. No measurements means unknown, distinct from observed zero. A percentage is shown only with an observed value and distinct baseline and target; it is clamped to 0–100%. Meeting the target does not automatically change the recorded status.

`task_ids` and `artifact_ids` link same-project work. Unindexed references remain visibly unresolved. `evidence` contains typed target objects using safe repository-relative `path` or HTTP(S) `url` and optional `label`. Explicit evidence paths can be previewed under the usual path, hidden-file, and size restrictions. Completed tasks alone are not evidence of goal achievement.

```json
{"id":"qualified-buyers","title":"Qualify ten buyers","status":"proposed","success_criteria":"Ten distinct buyers meet the qualification criteria.","metric":"qualified","target":10,"baseline":0,"comparison":"at_least","owner":"Market Scout","due_at":"2026-12-31T17:00:00+07:00","task_ids":["review-buyers"],"evidence":[{"type":"report","path":"reports/buyers.md"}]}
```

These structured goals extend protocol v1. Older applications support only text goals; upgrade before using objects. Existing text goals need no migration. Run a rebuild sync if an older application previously rejected the project definition.

`scan.include` and `scan.exclude` are arrays of relative globs. `*` matches within a path segment. `**` matches zero or more segments. The default includes Markdown under reports, research, and artifacts. The four coordination files are included independently of the globs. Common VCS, dependency, and build directories are skipped. The index reads Markdown up to 2 MiB and scans up to 150,000 matching files.

`metrics` contains definitions with a stable `id`, optional `label` and `unit`, and an `aggregation`. `dashboard_metrics` lists preferred metric IDs. `funnels` contains an optional `id` and `label` and ordered `stages`. A stage is a metric ID or an object with `metric` and optional `label`.

### Agent

Requires `name`. Record `platform`, `role`, `description`, `execution`, `manager`, `model`, `paths` and `location` as available. A location can include `type`, `url`, `identifier`, and `description`. Keep the agent's name and platform consistent across assignments.

Optional `status` is `active` (default), `paused`, or `retired`. Paused and retired agents are not reported as missing. Keep a retired agent's record instead of deleting it. Optional `succeeds` lists agent IDs whose work this agent continues. A replacement inherits the open tasks, last run, and decisions of retired or unregistered predecessors in its brief. An open task owned by a retired agent that no successor continues produces APM-204. Optional `skills` lists the skills this agent uses, by skill name, folder name, or `SKILL.md` path.

`schedule.type` is `manual` or `scheduled`. The next report is expected from the first of these that applies:

1. `expected_interval_hours`, added to the latest reported run, unless `detect_missing` is `false`. `first_expected_at` covers an agent with no runs yet.
2. `cron`, a five-field expression read in `timezone`. An optional `modes` array can give each named job its own `cron`. The default grace is 120 minutes.
3. The agent's own history, for a schedule described only in `description`. After reports on five separate days, a silence 1.5 times the longest recent gap between them, and at least two days, is worth a check.

`grace_minutes` applies to the first two. `detect_missing: false` turns off only the interval. Set `status` to `paused` to stop all checks. The text in `description` is displayed, never interpreted. Without a run or any of the above, freshness is unknown. A missing report does not mean a failed run. A failed run requires an explicit failed or error status.

### Tool and access inventory

Optional `tool` records live only in `.aiagentpm/tools.md`, indexed independently of scan globs. Existing repositories need no new file until tools are documented. This is an additive v1 feature; older applications do not index this record type. Upgrade and sync with `--rebuild` if the file was already scanned by an older version.

Requires `project_id`, `name`, and `kind` (for example `database`, `email`, or `api`). IDs have repository scope. Optional `account`, `environment`, `description`, and an HTTP(S) management `url` describe the resource. Create separate tools for different accounts or environments.

`credentials` is an array of references. Each entry requires a unique stable `id`, `storage` describing the provider/vault/project/host or configuration location, and `reference` naming the secret entry, environment variable, or configuration key. Optional `label` is for display. Use the literal `Unknown` for unconfirmed storage or references. Record locations for every credential. An environment variable name alone does not identify its host or store. These objects accept only `id`, `label`, `storage` and `reference`. Never store credential values, authenticated URLs, tokens or connection strings. Locations are opaque text; the application does not read them or expose a download link.

`access` is an array of agent/runtime associations. Each needs `agent_id` and a nonempty `runtime` identifying where access is configured (or `Unknown`). `permissions` lists explicit actions and scopes, including human approval requirements. `credential_ids` references credentials within this tool. `verification` is `unknown` (default), `documented`, `verified`, or `revoked`. `verified` requires timezone-aware `last_verified_at`. Use existing evidence; inventory prompts do not authorize provider calls, credential checks, or permission changes. Missing entries and permissions mean unknown. Keep known revoked associations explicit. Agent IDs should exist in this repository's `agents.md`; unresolved IDs remain visible as unregistered.

````markdown
```aiagentpm
{"schema_version":1,"records":[{
  "type":"tool","id":"reporting-db","project_id":"example",
  "name":"Reporting database","kind":"database","environment":"Production",
  "credentials":[{"id":"db-login","storage":"GitHub Actions secrets / organization/project","reference":"REPORTING_DATABASE_URL"}],
  "access":[{"agent_id":"reporter","runtime":"GitHub Actions / reporting workflow","permissions":["Read reporting tables"],"credential_ids":["db-login"],"verification":"documented"}]
}]}
```
````

### Task

Requires `title` and `status`. Supported states are `todo`, `in_progress`, `needs_human`, `blocked`, `completed`, and `cancelled`. Priorities are `P0` through `P3` and default to `P2`. `kind` and optional `stage` are extensible. Dates include `created_at`, `due_at`, `handoff_at`, `completed_at`, and `updated_at`.

Optional fields include `description`, `owner_type`, `requested_by`, `assigned_to`, `action_type`, `instructions`, `prepared_text`, `source_run_id`, and `related_task_ids`. Typical action types include `approval`, `review`, `publish`, `outreach`, and `decision`.

`links` and `action_targets` are arrays of objects. Each needs `type`. Include a `path`, `url`, or platform identifier and instructions for locating the target. `label`, `identifier`, and `description` supply context. Task-level `prepared_text` can be copied from the dashboard.

An existing open task with `"kind":"improvement"` also appears in the Improve view. Its status and owner determine human involvement as usual. No special approval is required. Tracking a suggestion locally does not change the task.

### Learning

Only `.aiagentpm/learnings.md` accepts `learning` records. Each needs a stable `id`, `project_id`, `created_at` with timezone, and nonempty text for `title`, `finding`, `scope` (applicability and limitations) and `evidence` (sources or measurements). Keep evidence specific to this project. A finding provides context and never changes an agent's instructions. The five most recent findings appear in optional project agent briefs. Include no private notes.

Improve records experiments locally. Sharing a completed project result requires reviewing the fields separately. The app appends the reviewed record to the authorized checkout or branch and checks the synced record. A retry with the same content preserves the original. To amend a published finding, review the Markdown in the repository.

### Task update

Requires `task_id`, `updated_at`, and one or more changes. Put changes in `changes` or supply supported fields directly. Editable fields include task title, description, kind, priority, status, due and handoff dates, owner, agents, action type, instructions, targets, stage, related tasks, and prepared text.

### Decision

Requires `task_id`, `action`, and `resolved_at`. Record the actor and response with `resolved_by` and `response`. Optional fields include `human_minutes`, `result_url`, `follow_up_at`, `resolution_source`, and `resulting_status`. If provided, resulting status must agree with the action.

| Action | State |
|---|---|
| `complete`, `approve`, `reject`, `publish`, `contact`, `request_changes` | `completed` |
| `reopen` | `todo` |
| `start` | `in_progress` |
| `cancel` | `cancelled` |
| `record` | Preserves the current state |
| `edit` | Applies a `changes` object and preserves the current state |

A completed review records the human response even when it is rejection or a request for changes. Use a new task for subsequent work when appropriate. A `request_changes` decision can name that task in `follow_up_task`, an object with `id` and `title`. Indexing then adds an open task with that ID, linked through `related_task_ids` and taking the reviewed task's agent and priority. A task record with the same ID takes precedence. The dashboard records a follow-up with each request for changes. Until the review syncs, the follow-up is marked unconfirmed and stays out of agent briefs and reports. Sync the review before recording an action on its follow-up. The dashboard requires a response for approval, rejection, requesting changes, and recording a decision. Dashboard edits can change priority and due date.

### Run

Requires `agent_id`, `status`, and `started_at`. States are `completed`, `success`, `succeeded`, `failed`, `error`, `running`, `in_progress`, `partial`, `cancelled`, and `unknown`. Supply `completed_at`, `summary`, `model`, `platform`, and duration when observed. Optional `next_steps` text tells the next run, or a successor, what to do first.

Optional `usage` fields include `input_tokens`, `output_tokens`, `cached_input_tokens`, `reasoning_tokens`, `cost_usd`, `cost`, `cost_currency`, `tool_cost`, and `cost_source`. Cost bases include `provider_reported`, `agent_reported`, `estimated`, and `unavailable`. Total tokens add input and output where available. Cached and reasoning tokens are reported independently of that total.

### Artifact

Reserve artifact records for outputs intended for human review, approval, or follow-up. Explain why a person needs the output in `description`. Link a related `needs_human` task through `task_ids` when a person has an explicit next action. Keep routine execution evidence in its source report and record the execution as a `run`.

Requires `title`, `kind`, and `path` or `url`. Include `description`, `created_at`, `created_by`, `source_run_id`, `status`, `task_ids`, and `important` as available. Kinds and statuses are extensible. `important: true` and `needs_review` or `important` status qualify for the Home panel.

### Event

Requires `metric` and `timestamp`. Optional `event_type`, `entity_id`, `value`, `unit`, `agent_id`, `run_id`, `evidence`, `model`, `workflow`, `channel`, `quality`, `measurement`, and `series_id` describe the observation. Reuse stable event IDs for exact duplicates and entity IDs for repeat observations of the same entity.

## Effective task state

1. Choose the task definition from `tasks.md` ahead of reports. Within that precedence, choose the newest timestamp with a deterministic path, line, and payload tie-break.
2. Apply same-project task updates and ledger decisions by timestamp and ID. A decision follows an update when timestamps tie. Conflicting updates at the same timestamp produce a diagnostic.
3. Terminal state persists when old reports repeat a task or subsequent task updates propose an open status. A `reopen` decision clears the terminal state.
4. Decision records in reports generate diagnostics. Indexed ledger IDs are immutable. Deleting the source does not remove archived decisions. Rebuilds retain the archive.
5. A pending local decision contributes to effective state while showing its sync status. Retry preserves its operation ID and response. A conflicting newer ledger decision can require explicit confirmation.
6. Identical record repeats have one canonical effect. Conflicting non-task records with the same ID produce diagnostics. All source occurrences retain path, line, payload and available revision.

## Skills

A skill is a `SKILL.md` under `.cursor/skills/<name>/`, `.claude/skills/<name>/`, `.agents/skills/<name>/`, `.codex/skills/<name>/` or `.github/skills/<name>/`, at any folder depth. These files are indexed independently of scan globs. aiagent.pm reads the top-level `name` and `description` of the file's YAML front matter. A file with a description needs no other record. Its record uses the folder name as `id` and the folder name when `name` is absent. If another skill already holds that ID, the record uses `skill:` plus a short hash of the path. The front matter is read, never written. It also tells platforms when to load the skill.

Optional `.aiagentpm/skills.md` describes a skill whose front matter has no description, or gives the project a different name or description. Each `skill` record there needs `id`, `project_id`, `name`, `path` to the `SKILL.md`, and a `description` of when an agent should load it. A record for a path replaces that file's front matter description. A `SKILL.md` without a front matter description or such a record produces APM-107. These additions extend protocol v1. Older applications require every skill in `skills.md`. Existing `skills.md` records keep working unchanged.

A skill no agent lists in `skills` is shared with every agent in the project. Each agent brief lists its skills by name, path and description, so agents open a skill file only when a task needs it.

## Passive observation

Agents continue without aiagent.pm. Preserve prompts and existing reporting paths. Periodic sync indexes available evidence. An unreported action, unseen agent, missing usage or stale source remains unknown. A task requesting human attention describes a need originating in the project. It imposes no scheduling or permission rule.

Use a shared `project_group` identifier to label related repositories while keeping distinct project IDs. Agent records may include `teams` and `swarms` arrays of names for that assignment. Use a consistent global agent ID only for the same identity. Unregistered contributors found in runs, tasks or artifacts appear in Settings → Monitoring health without creating agent records.

An optional runtime integration can export one UTF-8 JSON object per line in dedicated repository-relative files. Configure the project with, for example, `"scan":{"run_logs":["reports/executions.jsonl"]}`. Use non-hidden paths. Exclusions and the 2 MiB limit still apply. Rotate files and retain the paths you want indexed. A replacement file replaces its prior evidence.

```json
{"id":"build-41","agent_id":"builder","started_at":"2026-12-13T04:00:00Z","status":"success","usage":{"input_tokens":101,"output_tokens":25}}
```

Use stable run IDs. Project ID, type (`run`) and schema version (1) default to the current project and protocol. The importer accepts run identity and times, status, platform, model, workflow, channel, summary, next steps, duration and known usage fields. Bad lines produce diagnostics while valid neighbors remain available. Only configure dedicated, sanitized run exports. Never point this at chat histories, raw provider logs, environment files or secrets. Raw logs cannot be previewed. Agent prompts and report text are unnecessary.

## Agent briefs

When publication is enabled, aiagent.pm writes `.aiagentpm/briefs/<agent-id>.md` for each registered agent and `.aiagentpm/briefs/README.md` as a project overview. Colons in agent IDs become `~` in file names. A brief lists the agent's identity, last run summary and next steps, open tasks, tasks waiting on a human, human decisions since its last run, outputs awaiting review, and a prefilled record block. Lists are capped. Token counts vary. The overview lists every agent, all tasks waiting on a human, and open tasks that no active agent holds.

Briefs use confirmed repository and ledger records. A queued response remains local until verified. Previewing is local and involves no LLM. Enabling publication separately for a writable connection allows working-tree updates or commits to its authorized branch after sync or confirmed decisions. Briefs are excluded from indexing. Publication checks ownership and content digests, preserves unknown or edited files and reports conflicts. Disabling it leaves existing files in place. No agent must read these files.

## Metrics and funnels

`count` counts event IDs. `count_distinct_entities` counts distinct nonempty entity IDs. `sum`, `monetary_total`, and `duration` add compatible recorded numbers. `average` takes their mean. `rate` divides the named `numerator` metric by a positive `denominator` metric. Configure units and use one unit per monetary total.

`snapshot` and `cumulative` measurements use the latest observation per series and unit in the selected range. The entity or metric ID is the fallback series. Funnel stages count distinct entities. A conversion is shown when observed stage entities are a nonempty subset of the previous stage. Unavailable values remain distinct from observed zero.

## Diagnostics

| Code | Action |
|---|---|
| APM-001 | Close the fence or repair invalid JSON |
| APM-002 | Use supported integer schema version 1 |
| APM-003 | Repair the required field, enum, or record shape |
| APM-004 | Use a valid stable identifier |
| APM-005 | Supply an ISO 8601 timestamp with timezone |
| APM-006 | Repair the path, URL, or missing artifact location |
| APM-007 | Confirm UTF-8, access, and file-size limit |
| APM-101 | Repair the project definition, scan rules, or missing file |
| APM-102 | Add a reporting interval and grace or disable detection |
| APM-103 | Repair the metric or funnel definition |
| APM-104 | Use the correct project scope and file |
| APM-105 | Fix the IANA zone name |
| APM-106 | Repair a missing or unsafe artifact path |
| APM-107 | Describe the skill in `.aiagentpm/skills.md` because its `SKILL.md` front matter has no description, or repair the record's path or description |
| APM-108 | Remove the credential value from the file and its Git history, then rotate the credential |
| APM-201 | Resolve duplicate IDs, ledger changes, or concurrent updates |
| APM-202 | Align global agent identity across assignments |
| APM-203 | Review connections sharing a project ID |
| APM-204 | Reassign the open task or list its retired agent in a successor's `succeeds` |
| APM-205 | Verify the connection: GitHub serves a different repository at its address, or the branch history was rewritten |
