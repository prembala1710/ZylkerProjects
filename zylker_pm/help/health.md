---
title: How project health is decided
summary: Why a project is on track, at risk or off track, and a calculator to try the rules.
topic: Reports and insight
audience: viewer
order: 80
contexts: dashboard, reports
related: workload, reports
---

## Where you see it

Every project has a health badge on the dashboard and in its header. Hover it, or open the project's summary, to read the **reasons**: the app lists every rule that applied rather than showing only a colour.

Health counts **leaf tasks** (tasks without subtasks) that are not cancelled, so parents are containers and nothing is counted twice.

## The rules

| Status | When |
|---|---|
| **On hold**, **Complete**, **Not started** | The project is on hold; or it is completed or every task is closed; or it has no tasks yet |
| **Off track** | The project due date has passed with open tasks, **or** any *critical* task is overdue, **or** at least [[overdue_share]] of open tasks are overdue |
| **At risk** | Not off track, and any of: some task is overdue; at least [[blocked_share]] of open tasks are flagged *Blocked*; a task waits on a predecessor that is itself overdue; progress is more than [[behind_points]] points behind the share of time that has passed; or the project is due within [[due_soon_days]] days and under [[due_soon_progress]] complete |
| **On track** | Otherwise |

Waiting on an unfinished predecessor is normal sequencing, so by itself it does **not** make a project at risk. Otherwise every chain of dependencies would look like trouble.

## Try the rules

Change the numbers to see what tips a project over. This runs the same rules the dashboard uses, on the numbers you type.

{{health-check}}

> **Tip:** to improve a project's health, fix what the reasons name: close or re-date overdue tasks, unblock flagged ones, or move the due date if it is no longer realistic.
