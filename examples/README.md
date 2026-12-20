# Reproducible examples

Run `aiagentpm demo` to open a temporary dashboard with three sample projects. Press Ctrl+C to stop and discard the demo.

To keep the examples between sessions, run these commands from the source folder.

```powershell
python -m aiagentpm --data-dir .local/demo-data demo --fixtures .local/example-repositories --commits
python -m aiagentpm --data-dir .local/demo-data
```

The first command generates and registers three fictional Git repositories. Report dates are relative to generation. The generator preserves existing fixture files when run again. The second command opens the saved workspace.

- **Atlas Research** includes a human shortlist review, outreach, research usage, duplicate observations, a prospect funnel, and a malformed legacy report.
- **Northstar SDK** includes a shared Codex agent, an explicitly failed integration run, PR review, a reopened task, and a missing artifact.
- **Signal Studio** includes a missed editorial report, a prepared publishing handoff, a recorded result URL, and engagement data.

The generator lives in [aiagentpm/examples.py](../aiagentpm/examples.py). The browser suite creates its own copies and exercises the integrated workflows.

The [starter report](starter/reports/daily.md) and [project definition](starter/.aiagentpm/project.md) show a working protocol fixture you can inspect directly. Run `python -m aiagentpm validate examples/starter` to validate it.
