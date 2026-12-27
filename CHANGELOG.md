# Release notes

## 0.1.1

- **Request changes** now closes the review and opens a follow-up task for the same agent, titled with the first line of your response. The decision records it as `follow_up_task`.
- Home lists open pull requests with their check results, and workflows failing on the tracked branch, for connected GitHub repositories.
- **Project status** shows the number of branches, pull requests and failing workflows. The repository's GitHub address is in its Links.
- Optional desktop notifications for new requests, blocked tasks, agents to check, pull requests and failing CI, while a dashboard tab is open.
- **Set up** adds the protocol files to a connected repository from the dashboard after showing them, with an optional line in `AGENTS.md`.

## 0.1.0

- Ticking a task in a list completes it, including a handoff waiting on you, and unticking reopens it. A handoff closed this way records the response "Marked complete from the task list." Use the task's **Record an action** form to answer in your own words. In the site demo, checkboxes tick but save nothing.
- Each connected project has a color, shown as a colored bullet wherever the project appears: task, agent, artifact, goal and activity lists, details, search and Settings. New connections take the logo and site colors in turn. The project tab **Resources** is now **Settings**. Its **Name, color and links** panel changes the color, overrides the project name from `.aiagentpm/project.md`, and saves a local dev server port and links to websites and social profiles, which appear next to **Project status** on Overview. These settings stay in the local index and are never written to the repository.
- The dashboard opens only from the link the `aiagentpm` command prints or opens, which carries a private key for that launch. Other accounts on the same computer can no longer read it. Run `aiagentpm` again to reopen a running dashboard.
- Adds **Security and access review** to Projects → Agent instructions: a prompt for a project agent to find committed secrets, tighten `.gitignore`, review agent permissions and credential storage, and report GitHub settings such as branch protection and secret scanning for your approval. Repository setup now includes a security baseline.
- Pins each GitHub connection to the repository GitHub first confirms. If the address later serves a different repository, for example after a deletion and a reused name, nothing is read or written until you reconnect it (APM-205).
- Reports a force push that removed commits the index had already observed (APM-205).
- Flags files that contain API keys, tokens or private keys (APM-108). Decisions, shared learnings and agent briefs that would contain one are never written. Error messages redact more credential formats.
- The dashboard refuses API requests that browsers mark as coming from another site, and sends cross-origin isolation headers.
- Git keeps certificate checks on, and asks for credentials outside any repository so repository settings cannot choose the credential helper.
- Restricts the data folder and index files to your account on macOS and Linux, including existing folders.
- CI actions are pinned to commit SHAs. The public site redirects to HTTPS and sends HSTS.
- Confirms with GitHub that a repository is private before each commit. Public or unverifiable repositories need an explicit **Allow public writes**.
- Keeps the data folder out of any surrounding Git checkout, and lists the included projects on exported reports.
- Commands wait for a background sync to finish. Starting the dashboard twice opens the one already running.
- Home shows each project's current goals, with progress, target date and owner, to keep the big picture in view.
- Home lists agents to check: scheduled runs with no report, reported failures and repeated partial runs. `cron` schedules are now used to find the expected times.
- Home shows the latest next steps from each active agent and any records left out of the index.
- Brief publishing resumes over unedited briefs from earlier versions. Briefs now list the project's metric IDs with an example.
- Diagnostics name the correction for `metric_id` and missing timestamps.
- Projects stay indexed when Python has no timezone data, as on Windows without `tzdata`.
- Adds a check that keeps private project names and credentials out of this repository.
- Skills are described by the `name` and `description` in their `SKILL.md` front matter. `.aiagentpm/skills.md` is needed only for a skill without a description, or to replace one. APM-107 now flags only undescribed skills. The next sync re-reads each repository once.
- Restored Skills in the main menu. Combined suggestions, private experiments and performance under Improve. Projects now hosts optional agent instructions.
- Focused Home on human requests and blockers. Added per-project review and record counts to Activity.
- Reduced idle polling and index size. Settings now includes Monitoring health and local database storage.
- Running `aiagentpm` with no command starts the dashboard, picks a free port starting at 8765, and opens the browser when run from a terminal. Adds `serve --no-browser`.
- Added optional local brief previews. Publishing starts disabled for every connection, including existing ones. Enable it per repository with `aiagentpm briefs REPO_ID on`. Edited or unrecognized files are preserved.
- Added attention shortcuts, local bookmarks, follow-ups, task links, draft recovery during previews, workspace goals, activity and tracking coverage.
- Added optional sanitized JSONL execution metadata, team and swarm filters, project group labels and discovery of unregistered contributors. Existing jobs need no new prompts.
- Verified decision size and contents before confirming writes. Excluded local proposals from shared summaries and completion counts. Kept failed writes accessible from Home.
- Aligned metric and goal evidence, date filtering and multi-currency coverage. Added offline validation, single-writer protection, portable Python archives and a runtime size check.
- Adds a Skills page backed by `.aiagentpm/skills.md` skill records that point at platform `SKILL.md` bodies, an optional agent `skills` field, skill lists in agent briefs, and diagnostic APM-107 for unregistered skill files.
- File previews render Markdown as formatted text, with a toggle to the Markdown source and links between repository files.
- Dashboard pages use plain paths such as `/projects` instead of `/#projects`, with `/` as the to-do list. Old `#` links still open the right page.
- An invalid goal is now skipped with a diagnostic instead of hiding the whole project, and goal status `completed` or `done` reads as `achieved`. Projects needing repair list the exact `.aiagentpm/project.md` errors and offer a targeted repair prompt.
- Adds optional agent `status` (active, paused, retired) and `succeeds` for clean handovers, run `next_steps`, and diagnostic APM-204 for open work left with a retired agent.
- Shows Goals, goal previews or an explicit empty state, direct goal links, and project-lead prompts on every Projects card.
- Adds structured project goals, overview summaries, metric-based progress, linked evidence, and project-lead prompts while preserving text goals.
- Retrieves and caches GitHub About descriptions as a fallback for project descriptions, with source/refresh details and an independent refresh action.
- Adds Tools & access with project/agent filters, project tabs, agent Access tabs, and per-tool credential storage references.
- Adds inventory and per-tool prompts for project lead agents, optional `.aiagentpm/tools.md` records, and access verification metadata.
- Introduces the local operations dashboard and Markdown protocol v1.
- Adds incremental Git indexing, a persistent decision queue, and authorized GitHub write-back.
- Adds outcome metrics, usage coverage, HTML reports, and optional CSV, GA4, and Stripe connectors.
- Provides reproducible fixtures, protocol validation, and automated Git and browser workflows.
