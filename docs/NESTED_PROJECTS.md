# Design note: several projects in one repository

Status: proposal, not implemented. Protocol v1 still allows exactly one project per connected repository.

## Problem

A connection indexes one checkout and expects one `.aiagentpm/project.md` at its root. Some teams keep several products in one repository, each with its own owners and agents:

```text
fieldkit/
  apps/
    survey-app/
    field-api/
  packages/
    shared-maps/
```

These teams can only choose between two options today:

- One project for everything. Unrelated tasks and blockers are mixed on Home, and a goal can't be scoped to one product.
- Separate repositories, which they won't create just to be tracked.

Records outside the coordination files can already live anywhere that `scan.include` matches. Layout is therefore not the problem. Project identity is: what each record belongs to.

## Options

### A. A project defined by every `.aiagentpm/` folder in one connection

The sync walk would treat any folder containing `.aiagentpm/project.md` as a project root. Each root owns its subtree, and the deepest root wins.

- The user gets everything in one connection.
- The index assumes one project per repository in about a dozen queries, across `sync`, `queries`, `observer`, `metrics`, `improvements` and `database`. Each would move from `repo` to `(repo, project)`. So would previews, briefs and decision write-back.

### B. Connect a subfolder (recommended first step)

A connection names a checkout plus an optional subfolder, for example `apps/field-api`. The subfolder acts as the root for that connection: it holds `.aiagentpm/`, scan globs and record paths. One checkout can then be connected once per project.

- The index keeps one project per connection, so queries, Home, briefs and the ledger stay unchanged.
- The changes are confined to:
  - the connection key
  - the repository adapters, which list and read files under the subfolder
  - write-back, which commits only inside the subfolder
- The user connects each project once. Setup can list the `.aiagentpm/project.md` files it finds and offer to connect them.

B can be built now and does not block A later.

## Rules for B

1. **Identity.** The connection key includes the subfolder. The root connection keeps its current key, so existing connections need no migration.
2. **Paths.** Record paths and scan globs stay relative to the connection root, as they are today. A record cannot point above its root: the existing path checks already reject `..`.
3. **No double indexing.** A connection skips any nested folder that holds its own `.aiagentpm/project.md`. A root project therefore never indexes a sub-project's records, whether or not that sub-project is connected.
4. **Shared files.** `SKILL.md` files above the subfolder, such as a repository-wide `.claude/skills/`, are not visible to a sub-project. If teams need them, add a later option to include named shared paths read-only.
5. **Agents.** Agent IDs are already global, so the same agent can serve several projects in one repository.
6. **Grouping.** Set the same `project_group` on each sub-project to show them as related. This field already exists.
7. **Write-back.** Decisions append to the sub-project's own `.aiagentpm/decisions.md`. A GitHub write commits only that file. The private-repository check is unchanged.

## Open questions

- Should GitHub connections share one managed clone across subfolders, or keep one each? Sharing saves disk space but makes the lock and fetch timing harder.
- Should Settings offer to connect sub-projects it discovers, or only report them?
- Do teams need the shared read-only paths of rule 4 from the start?

## Out of scope

- Remapping coordination files to custom paths. They stay at fixed paths: the ledger is append-only, and tool records hold credential references.
- Detecting projects from folder names or build files.
