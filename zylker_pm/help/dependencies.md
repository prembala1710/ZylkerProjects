---
title: Dependencies and deadlocks
summary: Make one task wait for another, and see how the app stops circular waiting.
topic: Tasks
audience: member
order: 50
contexts: board, timeline
related: workflow, reports
---

## Linking tasks

Open a task and use the **Dependencies** section: choose **is blocked by** or **blocks**, type the key of the other task (for example `WEB-3`) and add it. Dependencies are **finish to start**: the blocked task cannot begin until the blocker is done or cancelled. Both tasks must be in the same project.

What the link does:

- The blocked task cannot move to *In progress*, *In review* or *Done* while the blocker is open (see the [workflow](help:workflow)).
- The dependency shows on the timeline, and the chain of tasks that sets the earliest finish is highlighted as the [critical path](help:reports).
- Waiting on a task that is simply not finished yet is normal and is **not** counted as a risk. A task waiting on a predecessor that is already **overdue** is.

## Deadlock protection

A deadlock is a circle of waiting: `WEB-1` waits for `WEB-2`, which waits for `WEB-3`, which waits for `WEB-1`. The app refuses any link that would create one, and **names the loop** so you can see it, for example `WEB-3 -> WEB-1 -> WEB-2 -> WEB-3`.

The check also covers a quieter kind. A parent task cannot finish before its subtasks, so a parent that waits for one of its own subtasks, directly or through other tasks, is also a loop and is refused.

> **Tip:** when a link is refused, read the loop it shows. The fix is usually to remove one existing link, not to add this one.

## Removing a link

Use the remove button next to the other task in the **Dependencies** section. The link disappears from both tasks.
