---
title: The task workflow
summary: Which status moves are allowed, why a move is sometimes refused, and how blocked tasks fit in.
topic: Tasks
audience: viewer
order: 40
contexts: board, list
related: dependencies, tasks
---

## Statuses and allowed moves

Tasks move through **To do, In progress, In review and Done**, with **Blocked** and **Cancelled** on the side. Not every move is allowed. Pick a status below to see where a task can go from there and how it can get there. The map is read from the server, so it is always the real one.

{{workflow}}

## Why a move was refused

The app tells you the reason when it refuses a move. The common ones:

- **Not a legal move.** For example a task cannot jump from *Blocked* straight to *Done*.
- **A blocker is still open.** A task cannot move to *In progress*, *In review* or *Done* while a task that blocks it is open. Blockers that are done or cancelled do not block. See [dependencies](help:dependencies).
- **A subtask is still open.** A parent cannot be closed until all its subtasks are closed.
- **The project is archived.** Archived projects are read-only.

## The Blocked status

Setting a task to **Blocked** is always allowed. Use it for "I am waiting for something outside this system", such as a customer reply. It is different from being *waiting on a dependency*, which happens automatically when a blocking task is open. A project where many tasks are flagged **Blocked** is treated as [at risk](help:health).

## Reopening

*Done* tasks can go back to *To do* or *In progress*. *Cancelled* tasks can go back to *To do*. Reopening a task under a closed parent is refused until the parent is reopened.
