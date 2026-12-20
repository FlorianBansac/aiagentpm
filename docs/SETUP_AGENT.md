# Repository onboarding for agents

Use [Protocol v1](PROTOCOL.md) and the [machine-readable schema](../aiagentpm/schema-v1.json). You can work with ordinary Markdown and JSON. The validation command is available as a convenience.

1. Inspect the checkout's identity, existing agent instructions, reports, artifacts, tasks, and explicitly recorded outcomes. Determine the authorized integration branch.
2. Create missing files under `.aiagentpm/`. Use one stable project ID and the actual project name. Preserve existing files and working directory changes.
3. Set scan globs to the existing report and artifact locations that need indexing. Keep reports and artifacts in their current directories.
4. Register known agents in `agents.md` using global IDs. Reuse an ID in every repository for that identity. Record project-specific roles and schedules. Leave unknown values absent.
5. Add documented priorities to `tasks.md`. Check the latest approved report for each known agent and backfill documented runs and artifacts intended for human review, approval, or follow-up. Keep the report prose and location intact. Store each supported record directly in the block's `records` array.
6. Leave prompts, scheduled jobs, permissions and existing agent instructions intact. Prefer already-produced records. For a runtime that can export execution metadata, optionally configure a dedicated [run log](PROTOCOL.md#passive-observation).
7. Apply the security baseline below. Never open, print, copy or commit secret values.
8. Run `python -m aiagentpm validate "PATH"` from the aiagent.pm app folder. Resolve file-and-line diagnostics, review the diff, and submit the protocol changes through the repository's normal review workflow.
9. Register the checkout or GitHub identifier with aiagent.pm and run a sync. Summarize files changed and unknown information.

## Security baseline

Everyone who can read the repository can read its `.aiagentpm/` files, scanned reports, decisions and briefs.

- Make sure `.gitignore` excludes `.env`, `.env.*`, `*.pem`, `*.key`, credential files and local databases.
- Keep credentials, personal data and private notes out of every indexed file. In `tools.md`, a credential entry names where the secret is stored and its entry or variable name, never its value.
- Report any credential already committed by file and type only. It must be removed and rotated. Rewriting history needs the owner's approval.
- Leave GitHub settings, tokens, collaborators and runtime permissions unchanged. Report recommended changes instead.

For a complete review of committed secrets, agent permissions, branch protection, secret scanning and the token aiagent.pm uses, copy **Projects → Agent instructions → Security and access review**. Run it once at setup and again when agents, tools or access change.

## Optional context

Agents continue working independently. Do not require a pull, brief read, heartbeat, approval in aiagent.pm or duplicate report. Indexing existing evidence costs no model tokens. Asking a model to read or write extra context does consume tokens.

Leave the repository's root agent instructions, such as `AGENTS.md`, unchanged by default. Each line there is read in every agent session. A person can ask agents to record their work as they go. Only then, add one line to those instructions:

> This repository tracks tasks, handoffs and decisions in `.aiagentpm/`. When you report work, follow the record format already used there.

The detailed rules stay in the `.aiagentpm/` files. Agents read them only when they record something.

Use `python -m aiagentpm brief <agent-id>` for a local summary. Automatic publication starts disabled. Enable it separately per connection only if sharing generated files is useful and authorized.

A person can open Settings → Monitoring health to see coverage. A missing run means the source has provided no run evidence. Avoid guessing which agent ran from the author of a commit or the name of a folder.

## Full recording rules

Use these when setting up or repairing records. Generate machine-readable fields in the reporting runtime where possible.

> Use .aiagentpm/project.md for the project ID and scan rules and .aiagentpm/agents.md for known agents. Keep outputs in their existing folders. Add a protocol-v1 aiagentpm block to an approved report. Prefer runtime-generated runs when available. Reserve artifact records for outputs intended for human review, approval, or follow-up. Link explicit human actions to a needs_human task with action targets and context. Record measured outcomes as events and reuse stable IDs. The human decision ledger is .aiagentpm/decisions.md.

## Records that feed each view

| View | What the agent records |
|---|---|
| Project Goals | Keep existing text goals or extend them with structured `goals` objects in the project record. Use stable IDs, success criteria, owner, status, target date, metric/target/baseline, and linked tasks/artifacts/evidence when documented. New suggestions stay `proposed` until reviewed. Use Projects → Agent instructions → Project goals and evidence for the complete prompt. |
| Tools & access | `tool` records in optional `.aiagentpm/tools.md`. Record account/environment, agent/runtime associations, explicit permissions and verification evidence. For every credential provide its store/host/configuration location and secret entry or variable name. Use `Unknown` for missing facts. Never retrieve or record secret values. |
| Home | A `task` record for each documented open task, with `status: "needs_human"` and a concrete next action for an explicit handoff. |
| Agents | A registered agent plus one `run` record per actual execution, with `agent_id`, timezone-aware `started_at`, and observed status. Use `agent.location` for the job reference. Predicting the next report requires a documented interval and a run timestamp or first expected time. |
| Artifacts | A separate `artifact` record for each output intended for human review, approval, or follow-up. Include a title, kind, path or URL, and the purpose of the handoff. Use `created_by` and `source_run_id` for provenance and `task_ids` for a related `needs_human` task. |
| Improve | Separate `event` records for measured outcomes with a matching metric in the project's `metrics` array. Add measured usage to the relevant `run`. |

Use **Projects → Agent instructions** to copy a prompt and valid record examples. For older reports using a `type: "report"` wrapper, split the documented facts into individual supported records. Replace example values with facts from the repository.

## Maintenance and repair

Edit the existing agent record in place to change its schedule or role. Add metrics, funnels, or scan rules to the existing project record. Append new human decisions and use explicit task updates.

To add an agent, register it in `agents.md` with a new global ID. Its brief is available for preview after the next sync. To replace an agent, set the old record's `"status": "retired"`, keep the record, and list the old ID in the new agent's `"succeeds"`. The new brief then includes the predecessor's open tasks, last run, and next steps, and no tasks need to be copied. Use `"status": "paused"` for an agent that is temporarily stopped.

For a diagnostic, recover the reported source path and line, compare the JSON block with the protocol, repair the smallest affected record, and validate again. Keep one project definition and check for conflicting IDs or unsafe paths. Repeating setup should leave existing protocol files unchanged.
