# UI behavior

Home defaults to human requests and blockers. Choose **All open tasks** to see routine agent work. The page starts with workspace counts for human requests, blockers, overdue work and agent issues. **Agents to check** lists scheduled runs with no report, reported failures, and three or more partial runs in a row, with the reason for each. Agent issues counts the same list. An agent can run without reporting, so the panel says to check where it runs first. Tasks and **Goals** share a row, with tasks on the left two thirds and goals on the right third; they stack on narrow screens. Goals lists each project's goals that are active, proposed or have no recorded status, with measured progress, target date and owner. Achieved, paused and cancelled goals stay on the Goals page, and projects without current goals are named on one line. **Latest from agents** quotes the next steps from each active agent's last run and shows its age. These are the agent's words, not confirmed tasks. A notice appears when records are left out of the index, with the correction to make. A reminder or bookmark is private to this data directory. Completed tasks can reappear through follow-ups. Dismissing one leaves the task and agent untouched. Responses stay in memory while previewing evidence. Reloading the tab loses unsaved drafts.

Activity distinguishes files indexed since the last review from the timeline of reported work. Select a project before marking its files reviewed to leave other sources unread. With All projects selected, review applies across the workspace. Unchanged records in an edited file keep their earlier observation time. **Settings → Monitoring health** shows registrations, observed contributors, team or swarm membership and coverage. Goals combines project goals while preserving their individual sources.

The Projects list shows task and handoff counts, agent and scheduled agent counts, agent issues, important artifacts, recent activity, and synchronization. Select a project for its Overview and goals preview. **All goals** opens the full goals list.

The **Goals** tab shows status, measured progress, owner, and target date in columns. Select a goal to see its success criteria, linked tasks and artifacts, and evidence. Legacy text goals still display. Missing measurements stay unknown, while measured zero remains visible.

Project descriptions on Overview prefer `.aiagentpm/project.md` over cached GitHub About metadata. The project **Settings** tab identifies the source and last successful GitHub refresh. Use **Refresh GitHub description** there to refresh independently of Git synchronization. Metadata failures preserve cached data and show the retrieval issue.

Each connection has a color, drawn as a small colored bullet like the circles of the logo, next to the project's name in lists, details, search results and Settings. Use it to see which project a task, agent or artifact belongs to; the name is always shown beside it, so color is never the only signal. New connections take the least used color from the logo and site palette. **Name, color and links** on the project's Settings tab overrides the name from `.aiagentpm/project.md`, changes the color with a picker or palette swatches, and saves a local dev server port and links to websites, social profiles and other pages. The links appear in a second column of **Project status** on Overview, with a shortcut to add them when there are none. These preferences are local, like bookmarks, and are never written to the repository.

**Tools & access** lists each tool's project, type, environment, and account. Project, agent, and text filters scope the inventory. Project details also have a Tools & access tab, and each agent has an Access tab. Select a tool for credential storage references, runtime permissions, and verification details. Change permissions in the provider or runtime. Credential references are plain text.

The sidebar moves to compact navigation on smaller screens. Check a normal task on **Home** to complete it. Select the title to view provenance, linked artifacts, targets, and history. Tasks that need a human response open the action form. Closed tasks can be reopened from their detail or the completed-task listing. Important artifacts and agent issues appear below tasks when available.

Use the search button or the slash shortcut for workspace-wide search. Task filters include project, owner agent, status, type, priority, search, creation, due and handoff date ranges, overdue, and human action. Sort by priority, due date, handoff date, creation, or update. Browser dates use the browser's locale and local time.

The agent directory shows project, runtime, last run, trigger, and reporting status per assignment. Runtime shows the platform and adds Local for local execution. Trigger shows Manual or Scheduled. Select an agent to see its activity and usage, and open an assignment for its full schedule, reporting history, and runtime links. A missed expected report is an observation about reporting. An explicit failure comes from a run record.

Use Items per page above a list to show 20, 50, or 100 records. Changing the page size or filters returns the list to the first page. On narrow screens, scroll wide tables horizontally to see more columns. The item name stays in view.

Projects shows connected repositories awaiting their first sync or missing a valid project definition. Open the instructions on a repository that needs setup or copy the prompt into your project agent. The prompt asks the agent to propose sources for approval and register documented agents, tasks, and report records from approved sources. For GitHub connections, the page identifies the tracked branch to update. Sync the repository after the setup files are available.

Use **Projects → Agent instructions** to copy optional guidance. Select a project and topic for scoped examples. The Goals and Tools topics also support individual records. Guidance never changes runtime settings or agent permissions.

Select an artifact for its file, provenance, and linked work. Artifact previews show escaped source or formatted Markdown, with downloads for files that lack an inline preview. **Improve** combines self-improvement and performance on one page. Select a project for its results, or expand the trend, outcome, cost, and agent sections for more detail. The project comparison displays data coverage and can be filtered by project, dates, agent, model, workflow, and channel.

Use **Settings → Appearance → Dark mode** to switch the dashboard theme. Each workspace saves its own preference across reloads and server restarts.

Settings shows repository status and GitHub visibility, pending decisions and the size of SQLite files. Reusable pages are part of the database size. The total excludes checkouts and Git caches. Expand **Diagnostics** for sync history, protocol issues, and connector results. A failed or conflicting write can be retried. When a newer decision exists on the same task, review its history before applying your saved response.

## Improve

Improve shows active experiments, weekly metric changes and suggestions from projects. Expand **Monitoring checks** for operational issues. Weekly comparisons use two consecutive seven-day periods ending yesterday in UTC. Only metrics with values in both periods and a change appear. A change alone does not establish its cause.

- Open `task` records with `kind` set to `improvement` can describe any opportunity. Follow **Source task** to inspect the request.
- For each active agent, two or more failures among its latest ten matching runs trigger a review. A scheduled job with two reported durations at least as long as its expected interval merits checking actual start times. A missing report indicates a gap in evidence.
- Identity conflicts, unregistered run authors, work without a successor, unindexed run logs and repository diagnostics suggest specific checks. These reflect current indexed context.
- Missing observations for configured metrics or partial cost coverage across at least two runs highlight data gaps. The date and attribution filters scope run and metric samples. A filtered gap may simply reflect the selected period.

**Track** saves a starting point and a change to try. **Add idea** accepts any topic at project or workspace level. **Record result** stores a human observation. The matching suggestion stays in Recorded results after completion. Notes follow the project filter and stay out of HTML exports and agent briefs. Disconnecting a repository removes its local improvement notes. These actions never trigger execution or modify a connected repository.

Link a project goal or metric to capture a starting measurement. **Record result** freezes the latest measurement. Both cover seven complete UTC days across the whole project, so the periods may overlap. Review dates and coverage before interpreting a result.

Select **Share learning** on a completed project result to edit the finding, scope and evidence. Only those fields, the title and record metadata go to `.aiagentpm/learnings.md`. The final button identifies whether you will save to a checkout or push to GitHub. Project agents can read shared findings through the repo or optional briefs.
