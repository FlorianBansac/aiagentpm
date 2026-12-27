# aiagent.pm

**Your agents work anywhere. See when they need you.**

aiagent.pm is an open-source dashboard for AI agent projects across Git repositories. If you run several coding agents such as Claude Code or Codex, it shows which tasks are waiting on you, what is blocked and where each report came from. Your agents keep their existing schedules and tools.

[Try the browser demo](https://aiagent.pm/demo/) (no sign-up) · [Installation guide](https://aiagent.pm/docs/#install) · [Connect a repository](https://aiagent.pm/docs/#connect)

```bash
pip install aiagentpm
aiagentpm demo
```

This opens the dashboard on three fictional projects. Requires Python 3.12+ and Git.

![A tour of the dashboard: projects, agents from several platforms, tools, skills, artifacts, goals and Improve](https://raw.githubusercontent.com/FlorianBansac/aiagentpm/main/docs/screenshots/demo.gif)

## Install and run

If Python requires a virtual environment, activate one first, or use `pipx install aiagentpm`. Then run `aiagentpm` to open your own workspace and [connect a project](#connect-a-project).

<details>
<summary>Updates, installing from source and development</summary>

Update with `pip install --upgrade aiagentpm`. To install from [GitHub](https://github.com/FlorianBansac/aiagentpm) instead, run `git clone https://github.com/FlorianBansac/aiagentpm`, `cd aiagentpm` and `pip install .`. For development, use `pip install -e .`. To run from the checkout without installing, use `python -m aiagentpm`.

</details>

## What updates automatically

While the server runs, periodic sync checks connected sources every five minutes by default. Change the interval in Settings or sync manually. For GitHub repositories, Home shows recent open pull requests and failing workflows. Project status includes drafts and access errors. The dashboard checks up to 15 recently updated pull requests per repository, reads check results for up to five without authentication, and looks at the last 50 workflow runs on the tracked branch. Turn on desktop notifications in Settings to hear about new requests while a dashboard tab is open. Existing Markdown records and optional [dedicated runtime logs](docs/PROTOCOL.md#passive-observation) require no extra prompts or model calls. Unreported activity remains unknown. Settings → Monitoring health shows coverage and missing sources.

Start with **Needs me** on Home. Use **Activity** to catch up since your last review and **Goals** to compare project evidence. Bookmarks, reminders and review status stay on this computer. Recording an explicit task action uses the repository decision ledger.

The runtime uses Python's standard library and native browser modules. `python scripts/check_size.py` measures the packaged source separately from local fixtures, indexes, browser tooling and screenshots.

## Your repositories stay private

- The dashboard runs on your computer. You don’t need an aiagent.pm account and the app sends no telemetry. The network is used for Git, for the GitHub description, visibility, branches, pull requests and workflow results of connected repositories, and for any connector you run.
- Records from one project are never written to another. Briefs and decisions go only to the repository they came from.
- Before each commit to GitHub, aiagent.pm confirms that the repository is private. If it is public, or GitHub cannot confirm, nothing is written until you allow it in Settings or confirm the one-time setup in its preview.
- The data folder contains copies of your repositories. It ignores itself in Git. Exported reports name the projects they include, so check them before sharing.

See [security and privacy](docs/SECURITY.md) for details and limits.

## Running locally

If the launcher is missing from PATH, run `python -m aiagentpm` in the same environment.

The dashboard opens in your browser at port 8765, or the next free port. The link it prints carries a private key for this launch: only a browser that opened that link can use the dashboard. Run `aiagentpm` again to reopen it. Stop it with Ctrl+C. `aiagentpm` is shorthand for `aiagentpm serve`; add `--port 8766` or `--no-browser` if needed.

Data is stored in `%LOCALAPPDATA%\aiagentpm` on Windows, `~/Library/Application Support/aiagentpm` on macOS, and `~/.local/share/aiagentpm` or `XDG_DATA_HOME` on Linux. To keep an existing data folder, set the `AIAGENTPM_DATA` user environment variable to it once. For one run only, pass `--data-dir PATH` before the command. Don't move a data folder that has GitHub connections, because the index stores their absolute paths.

Windows has no built-in IANA timezone database. Projects that use named zones still load. Install the optional Python `tzdata` package to have the names checked.

## Try the demo

Open the dashboard with three sample projects in a temporary workspace.

```powershell
aiagentpm demo
```

Press Ctrl+C to stop and discard demo changes. Your own workspace stays separate. To keep the sample projects between sessions, see [Reproducible examples](examples/README.md).

## Connect a project

In the dashboard, open **Settings → Connect repository** and enter a local Git checkout or `owner/repository`. If it has no project file yet, **Set up** shows the files it will add and creates them when you confirm. It can also add one line to `AGENTS.md` asking agents to record their work. You can do the same from the command line.

Connect the project where your agents work. If the dashboard is running, press Ctrl+C before using the CLI. For an existing local checkout, have an agent follow [the onboarding instructions](docs/SETUP_AGENT.md), or create and validate the four starter files:

```powershell
aiagentpm init C:\path\to\checkout --id my-project --name "My project"
aiagentpm validate C:\path\to\checkout
aiagentpm add C:\path\to\checkout
aiagentpm
```

For GitHub, commit the protocol files on a review branch and merge them into the coordination branch. Connect the repository from Settings or the CLI:

```powershell
aiagentpm add owner/repository --branch main
aiagentpm
```

Omit `--branch` to discover the remote default branch. Use Git's existing credential helper for private repositories. To allow dashboard decision commits on the configured branch, use **Enable write-back** in Settings or run `aiagentpm authorize owner/repository on`. Write-back requires a configured Git commit identity and permission to push to that branch. A checkout registered by path writes decisions to its working tree for review and publishing through your Git workflow.

## Workspace views

- **Home** opens on human requests and blockers, followed by the latest next steps each agent reported and any records that could not be read. Use **All open tasks** for routine work. Follow-ups, unconfirmed decisions and important artifacts stay visible.
- **Activity** summarizes new and changed records. Review a single project or the whole workspace. This only updates local review history.
- **Projects** includes Goals and the optional **Agent instructions** dialog. Choose a topic, project, and optionally an existing tool or goal. Setup and repair guidance also appears for incomplete connections.
- **Agents** shows assignments, teams, swarms and the **Tools & access** inventory. Brief previews are local. Sharing generated briefs is off by default. Enabling it in Settings on a writable project allows managed updates and may create GitHub commits.
- **Skills** links the registry, skill files and agent assignments.
- **Artifacts** shows important outputs and related tasks with previews and downloads.
- **Improve** compares the last seven complete UTC days with the previous seven. Track an idea or a project suggestion (`"kind":"improvement"`), optionally link a goal and metric, then record a result. Each measurement covers the project for the seven complete days before that check. Windows can overlap. Check the dates and observation counts before drawing conclusions. Notes stay local. Use **Share learning** on a project result to review the finding, scope and evidence before writing to `.aiagentpm/learnings.md`. Local connections save to the checkout. GitHub connections commit and push on the authorized branch. Recent findings appear in optional briefs.
- **Settings** includes connections, synchronization, local database storage, diagnostics and **Monitoring health**.

Run `aiagentpm --help` for commands. The [connector guide](docs/CONNECTORS.md) covers CSV, Google Analytics 4, and Stripe.

## Repository resources

- [Protocol v1](docs/PROTOCOL.md) and [machine-readable schema](aiagentpm/schema-v1.json)
- [Agent onboarding and maintenance](docs/SETUP_AGENT.md) and [demo fixtures](examples/README.md)
- [Architecture](docs/ARCHITECTURE.md), [UI behavior](docs/UX.md), and [security](docs/SECURITY.md)
- [Validation and screenshots](docs/VALIDATION.md) and [migration policy](docs/MIGRATIONS.md)
- [Contributing](CONTRIBUTING.md) and [release notes](CHANGELOG.md)

Distributed under the [MIT License](LICENSE).
