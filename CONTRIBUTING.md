# Contributing

Use Python 3.12+ and Git. Start with the protocol, then run the tests in [Validation](docs/VALIDATION.md). Exercise the affected workflow against the generated fixtures and include results with your changes.

Use fictional examples and temporary Git remotes. When changing the schema, give migrations forward-only numbering and preserve pending writes across rebuilds. For UI changes, verify the desktop and mobile layouts and update the relevant screenshots.

Enable the privacy check once per clone. It stops commits and pushes that contain credentials, local data, or the names of projects connected to your own workspace:

```
git config core.hooksPath .githooks
```

For security issues, follow the private reporting instructions in [Security](docs/SECURITY.md).

## Build a portable copy

Run `python scripts/check_size.py --output dist/aiagentpm.pyz` with a fresh filename. Launch with `python dist/aiagentpm.pyz`. The archive includes the UI, schema and license. Python and Git are still required.

## Release

Configure a PyPI trusted publisher for `FlorianBansac/aiagentpm`, workflow `release.yml`, environment `pypi`. Use a pending publisher before the first release. No PyPI token belongs in the repository.

Keep the version in `pyproject.toml` and `aiagentpm/__init__.py` in sync. After CI passes, publishing a stable GitHub release tagged `v<version>` builds, checks and publishes the distribution. Ordinary pushes and prereleases do not publish packages.
