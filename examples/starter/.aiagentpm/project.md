# Demo project

```aiagentpm
{
  "schema_version": 1,
  "records": [
    {
      "type": "project",
      "id": "starter",
      "name": "Starter project",
      "timezone": "UTC",
      "scan": {
        "include": [
          "reports/**/*.md"
        ]
      },
      "metrics": [
        {
          "id": "accepted_reviews",
          "label": "Accepted reviews",
          "unit": "count",
          "aggregation": "count_distinct_entities"
        }
      ]
    }
  ]
}
```
