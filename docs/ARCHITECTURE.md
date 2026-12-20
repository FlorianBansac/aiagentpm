# Architecture

## Read path

The repository adapters supply a revision and a list of candidate paths. The local adapter reads regular files from a selected working tree and checks file metadata and content hashes. The managed GitHub adapter fetches into an isolated bare repository and uses object IDs and Git's batch reader. With a matching remote revision, it skips the scan.

The protocol module extracts fenced JSON, validates records, and provides path and URL checks. Synchronization stores source payloads, diagnostics, and provenance in a SQLite transaction. It rebuilds only the entity IDs affected by changed or deleted sources. Entity rows expose indexed task, artifact, event, agent, and date fields alongside the original JSON. FTS5 is optional. The fallback uses parameterized LIKE queries with escaped wildcard characters. Both paths search report titles and paths.

Query models compose the task list, projects, assignments, artifact relations, and performance results. The loopback server serves packaged static assets and JSON APIs. The browser uses server data for durable actions. It uses responsive tables and native dialogs.

## Write path

Actions enter the durable SQLite queue with stable operation IDs. The local proposal is visible immediately. The worker checks the current ledger, appends one decision, reindexes, and confirms the result. Local paths receive an appended working-tree change. GitHub takes an isolated one-path commit, an ordinary fast-forward push, and a confirmation fetch. Conflicts and failures keep the original proposal.

`observer.py` reads changes, assignments, reminders and confirmed follow-ups from SQLite. Personal state never edits project files. Explicit JSONL sources use a field allowlist. Current-state reports and brief previews remove unconfirmed proposals via `confirmed_rows`. The ledger writer checks the encoded candidate before append and compares the exact indexed payload afterward.

For connections that opt into publication, `publication.py` compares generated content with the last owned digests before updating `.aiagentpm/briefs/`. A brief from an earlier version or another computer is recognized by its header and by the commit that last changed it. `check_destination` confirms repository visibility before a push. A GitHub repository receives one commit for all changed briefs. One application worker serializes writes and syncs. SQLite uses WAL for reads during indexing. Use one serving process per data directory. Stop the server before maintenance that rewrites or migrates the index.

## Lightweight updates

The browser polls more frequently during active jobs and pauses background checks on hidden tabs. The application compares content generations and write status separately from the last successful sync time. A clean check leaves Home intact. Home schedules a refresh for the next reminder, deadline or reporting grace period. The review cutoff belongs to each source.

`improvements.py` reuses the filtered performance samples, current assignments and indexed diagnostics. `web/improve.js` renders suggestions and private notes. The application stores experiments in SQLite only. No background agent, external model or workflow controller is required.

## Extension points

Add repository providers through the adapter's revision, path listing, read, and optional write operations. Add optional outcome sources through normalized event records. Add report formats using the performance query data. Protocol parsing stays independent of adapters, web assets, and provider dependencies.
