# Migrations and versions

Version 11 adds private experiment details and measurement snapshots to existing improvement notes. Existing notes stay local. Project results can be shared individually after review. No records are published during migration.

Version 12 records the numeric GitHub ID of each connected repository the first time GitHub confirms it, and when a sync observed a force push. Nothing is published during migration. The next sync re-reads each repository once to look for credential values (APM-108).

Version 13 adds a display color and a local profile (dev server port and links) to each connection. Existing connections receive palette colors in the order they were added. Profiles stay in the local index and are never written to a repository.

Version 14 adds a local cache of open pull requests, check results, failing workflows and the branch count for each connected GitHub repository. The next sync re-reads project records to recognize and validate follow-up tasks in the ledger. Nothing is published during migration.

The package uses semantic versioning after the initial 0.x releases. The repository protocol has an independent integer version. Unknown protocol versions generate diagnostics.

SQLite reads PRAGMA user_version and applies migrations in transactions. Version 1 stores raw sources, settings, and decisions. Version 2 adds normalized entities. Version 3 adds full-text lookup keys. Version 4 adds locally imported connector events. Version 5 adds the GitHub description cache, separate from repository-authored project data. Version 6 tracks the parser format for reindexing. Version 7 adds local bookmarks, reminders, review dismissals, source indexing time lookup and per-connection publication preferences and file digests. Publication starts disabled. Existing files without ownership records remain protected, except briefs on GitHub whose last commit was made by aiagent.pm. Version 8 preserves the previous review point for existing repositories and adds per-repository review times, content generations, record observation timestamps and sparse indexes. Freed pages are reused as new evidence arrives. Version 9 adds local improvement plans and results. Version 10 records repository visibility and the choice to allow public writes. Write-back to a public repository pauses after this upgrade until it is allowed in Settings. Newer unsupported database versions require an upgraded application.

Back up the data directory with the application stopped, install the new version, run `aiagentpm doctor`, and then sync. To rebuild derived data, run `aiagentpm sync --rebuild`. This keeps settings, pending writes, archived decisions, and connector events. Preserve the whole data directory and its permissions when moving between machines. Reconnect any local paths that differ.
