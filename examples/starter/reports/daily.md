# Source review

These fictional source notes compare two public reporting formats.

```aiagentpm
{
  "schema_version": 1,
  "records": [
    {
      "type": "run",
      "id": "starter-run-01",
      "project_id": "starter",
      "agent_id": "starter-researcher",
      "status": "completed",
      "started_at": "2026-11-20T08:00:00Z",
      "completed_at": "2026-11-20T08:10:00Z",
      "summary": "Reviewed the example sources."
    },
    {
      "type": "task",
      "id": "starter-review-01",
      "project_id": "starter",
      "title": "Review the source notes",
      "kind": "review",
      "priority": "P1",
      "status": "needs_human",
      "requested_by": "starter-researcher",
      "created_at": "2026-11-20T08:10:00Z",
      "action_type": "review",
      "description": "Read the summary and record whether the source notes can be shared.",
      "source_run_id": "starter-run-01"
    },
    {
      "type": "artifact",
      "id": "starter-notes-01",
      "project_id": "starter",
      "title": "Source notes",
      "kind": "research_report",
      "created_by": "starter-researcher",
      "path": "reports/daily.md",
      "task_ids": [
        "starter-review-01"
      ],
      "important": true,
      "status": "needs_review"
    }
  ]
}
```
