# Security and privacy

## Keeping private repositories private

The index contains records from every repository you connect. These rules limit where they can go:

- **No uploads.** The application sends no telemetry and has no hosted service. Outbound requests go to GitHub for connected repositories, and to a connector's provider when you run an import.
- **One repository at a time.** Briefs, decisions and write-back use records from the destination repository only. `tests/test_privacy.py` verifies this with two projects that share agent and task IDs.
- **Private destinations.** Before each push to GitHub, the application asks GitHub for the repository's current visibility. It writes nothing if the repository is public or the answer is unavailable. The pending decision is kept and retried. Choose **Allow public writes** in Settings, or run `aiagentpm authorize REPO on --allow-public`, to accept that anyone may read what is committed. Disabling write-back clears that choice.
- **Local data.** The data folder and index files are restricted to your account on macOS and Linux, including folders created by earlier versions. The folder contains a `.gitignore` that excludes it from a surrounding checkout. It is not encrypted. Anyone who can read your account's files can read it.
- **Exports.** A performance report for all projects combines their names and results, and lists them at the top. Filter by project before sharing one. The application cannot protect a report after you send it.

A local checkout is different: decisions and briefs are written to its working tree, and you decide where to push them. Check the visibility of its remote yourself.

## Keeping connections intact

- **Pinned repository identity.** The first time GitHub confirms a connected repository, the application records its numeric repository ID. Before each push, and on hourly metadata refreshes, it compares the ID GitHub reports for the same address. A different ID means the address now names another repository, for example after a deletion, a transfer, or an account rename followed by someone else claiming the name. The connection then stops: nothing is read or written, Settings shows the reason, and diagnostics report APM-205. If you recreated or moved the repository yourself, disconnect and reconnect it.
- **Rewritten history.** Each sync checks that the fetched branch still contains the last revision it indexed. A force push that removed observed commits is recorded in the sync history and reported as APM-205 for 14 days. Archived decisions stay in the local ledger. Pushes by the application are always fast-forward and never forced.
- **Transport.** Git uses HTTPS only, with certificate checks forced on and redirects rejected. GitHub API requests use Python's default certificate verification and reject redirects.

## Credentials and keys

- **Pull requests and CI.** For repositories GitHub has confirmed, the running dashboard reads open pull requests, check results and workflow runs with the same token, and counts branches through Git. It caches titles, authors, links, results and the count in the local index, never the token. A token without *Pull requests*, *Checks*, *Commit statuses* or *Actions* read access leaves that part out.
- **Repository setup.** Set up writes only the files it previewed, after you confirm, and never overwrites a file. On GitHub this is one commit to the tracked branch, with the same identity and visibility checks as decisions. A symbolic link, submodule or differently cased name in the way of a file stops setup instead of being replaced. For a repository that is public or that GitHub cannot confirm as private, it asks for separate consent. It does not turn on write-back.
- **Where keys live.** The application stores no credentials. Git uses your existing credential helper. GitHub metadata uses `GH_TOKEN`, `GITHUB_TOKEN` or that helper. Connectors read `AIAGENTPM_GA4_TOKEN`, Google application default credentials or `AIAGENTPM_STRIPE_KEY` from the environment for the length of one import.
- **Least privilege.** Prefer a fine-grained GitHub token limited to the connected repositories, with *Contents: read and write* only for connections that allow write-back, and *Metadata: read*. To show pull requests and CI, add read access to *Pull requests*, *Checks*, *Commit statuses* and *Actions*. Use read-only connector keys: a Stripe restricted key with read access, and the `analytics.readonly` scope for GA4.
- **Keys in repositories.** Any indexed file that contains a recognized API key, token or private key is flagged with APM-108. Decisions, shared learnings and agent briefs that would contain one are refused before anything is written, and error messages redact known credential formats. Detection uses fixed patterns and cannot recognize every secret. Remove a flagged value from the file and its Git history, and rotate it.
- **Agent tools.** The tools inventory records where credentials are stored, never their values. See below.

## Working on aiagent.pm itself

`scripts/check_public.py` searches staged files for credentials, home folder paths, personal email addresses, local databases and the names of projects in your own workspace. The hooks in `.githooks` run it before commits, and over the whole history before pushes. It is a safety net with fixed patterns and cannot recognize every secret or a paraphrased record.

## Other protections

GitHub About metadata uses a read-only HTTPS request to `api.github.com/repos/OWNER/REPO`. Authentication comes from `GH_TOKEN`, `GITHUB_TOKEN`, or the existing noninteractive Git credential helper scoped to that repository; public metadata can be fetched without credentials. Tokens remain in memory and are not written into metadata records or error messages. Redirects are rejected. The cache stores only the description, visibility, timestamps, and a generic retrieval error. See [GitHub's repository endpoint](https://docs.github.com/en/rest/repos/repos#get-a-repository) for metadata permissions.

The tools inventory stores nonsecret credential locations and reference names only. It does not fetch secrets, connect to providers, or enforce access. Credential objects reject fields outside `id`, `label`, `storage`, and `reference`; authors must still keep values out of these text fields and all repository content. Storage references are displayed as escaped plain text, never used as file-preview targets. Protect the metadata according to the repository's visibility.

The HTTP service binds to 127.0.0.1. Every account on the computer can reach that address, so each launch creates a random key. The link the command prints or opens carries it; opening the link sets an HttpOnly, SameSite=Strict cookie for that port and removes the key from the address bar. Every page, file and API request needs the cookie. The link is also saved in the owner-only data folder so `aiagentpm` can reopen the running dashboard. On a shared Linux computer, other accounts can briefly see a link that is opened automatically in the process list; use `--no-browser` and paste the link there. The service also checks the Host header, and requires an exact same-origin header and a random per-process CSRF token for writes. Requests that a browser marks as coming from another site, including other local ports, are refused, except when a person opens a dashboard page. Responses send no cross-origin permission headers, and set a strict Content Security Policy and same-origin resource and opener policies. Use it locally on a trusted account. Public deployment requires authentication, authorization, TLS, and separate session boundaries.

Treat connected repositories as untrusted data. Markdown previews format a limited subset after escaping source text. Raw HTML stays inert. Dedicated run logs expose only normalized observations. Keep secrets out of all fields, including summaries. Preview requests require an indexed path or explicit indexed reference and enforce path and size checks. Hidden files are excluded from previews apart from protocol coordination files and recognized skill files. Unsafe URLs and symbolic links are rejected.

Git commands use argument arrays and disable local hooks and filesystem monitors. Credential lookups run outside every repository, so a repository's own configuration cannot select the credential helper. Managed repositories use a bare object store and exact file changes without checking out remote files. GitHub URLs are restricted to HTTPS at github.com. Local registered paths are trusted by Git for the specific command invocation when OS ownership differs. Configure Git's credential helper and commit identity in your authorized environment. Keep provider credentials outside tracked files.

The local database, managed object stores, reports, and previews can contain private information. Restrict filesystem access to the data directory and backups. Disconnecting removes local database entries for the project. Existing checkouts and cached Git objects remain on disk.

The decision ledger preserves the local actor label and available Git revision. Any repository writer with access to the ledger can author or alter Markdown. Use protected review or an external approval system for sensitive decisions.

Report security issues privately with **Security → Report a vulnerability** on this project's GitHub page. Include the affected version, steps to reproduce, and redacted evidence. Please do not open a public issue or include data from your repositories.
