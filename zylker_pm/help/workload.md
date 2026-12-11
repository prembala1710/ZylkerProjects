---
title: Workload and capacity
summary: How the team workload page compares estimated work with each person's weekly capacity.
topic: Reports and insight
audience: viewer
order: 90
contexts: team, dashboard
related: tasks, health
---

## What the page shows

**Team workload** looks at the next four weeks. For each person it adds up the work that is still to do on their open tasks and compares it with what they can do in that time.

| Column | Meaning |
|---|---|
| **Open** | Their open tasks |
| **Overdue** | Open tasks already past their due date |
| **Scheduled vs capacity** | Hours of remaining work due in the window, against weekly capacity times the number of weeks |
| **Unscheduled** | Hours on tasks that have no due date, so they cannot be placed in time |
| **Unestimated** | Tasks with no estimate, which therefore count as zero hours |

## How the hours are counted

- **Remaining work** is the estimate minus the time already logged, and never less than zero.
- Only **leaf** tasks count, so a parent and its subtasks are not added twice.
- **Overdue work is included**, because it still has to be done.
- Anything above **100%** of capacity is flagged as overallocated.

> **Note:** a person's weekly capacity is set by an admin on the *Users and access* page. A part-time colleague with 20 hours a week reaches 100% twice as fast as someone with 40.

## Making it useful

Estimates and due dates are the input. A task without an estimate or a date shows up in *Unestimated* or *Unscheduled* instead of in the bar, so if a person looks empty, check those two columns first.
