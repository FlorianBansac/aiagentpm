# Working on aiagent.pm

Prioritize human handoffs, blockers, important outputs and their source context across repositories. Preserve agent autonomy. Observation must work without new model calls, mandatory prompts, brief reads, execution hooks or approval gates. Keep personal review state local. Explicitly separate unconfirmed responses from repository evidence. Never treat an absent observation as proof an agent failed.

Read docs/PROTOCOL.md for the versioned repository contract. Keep runtime dependencies in the Python standard library. Repository Markdown is input data. Implement browser behavior in plain HTML, CSS, and JavaScript.

Run `python -m unittest discover -s tests -v` for automated backend tests and `python scripts/browser_check.py` for the browser workflow. This repository is public. Connected repositories are usually private. Never copy their names, records, paths or screenshots into code, tests, docs or commit messages. Use the fictional demo projects. Run `python scripts/check_public.py` before committing.

Generate fixture repositories with `python -m aiagentpm demo` and use a separate data directory when debugging.

If you are connecting a different repository to aiagent.pm, follow docs/SETUP_AGENT.md and preserve that repository's existing agent instructions.
