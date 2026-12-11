---
title: Reports: burndown, critical path and digests
summary: Read the project reports, and what the burndown and critical path actually measure.
topic: Reports and insight
audience: viewer
order: 100
contexts: reports
related: health, dependencies, time-tracking
---

## The Reports tab

Each project has a **Reports** tab with *Tasks by status*, *Burndown*, *Critical path*, *Time logged, last 14 days* and *Workload for this project*. Everything is computed live from the data when you open it.

## Burndown

The burndown shows the work that remains day by day, counted in **tasks** or in **estimated hours**. The *ideal* line runs from the scope on the first day down to zero at the end; a *scope* line rises when tasks are added.

> **Note:** only the latest closing time of a task is stored. A task that was closed and later reopened therefore counts as open for the whole range.

## Critical path

The critical path is the longest chain of dependent tasks, which decides the earliest the work can finish. Tasks on it have **no slack**: any delay moves the finish date. Slack is how long another task can slip without that happening.

- Only open tasks that take part in a [dependency](help:dependencies) are included.
- A task lasts as long as its remaining estimate. A task without an estimate counts as [[default_task_hours]] hours, and the report says so.
- A parent lasts as long as its open subtasks combined.
- Hours are **effort**, not calendar time.

## Digests

The overdue and due-soon digest groups late and upcoming tasks by person. Whoever runs the server can post it to Cliq on a schedule; see [Zoho Cliq notifications](help:cliq).
