---
title: Tasks, subtasks and comments
summary: What a task holds, how to create and edit one quickly, and how subtasks and mentions work.
topic: Tasks
audience: member
order: 30
contexts: board, list, mine
related: workflow, dependencies, time-tracking
---

## Creating a task

The fastest way is the **+** button in the *To do* or *In progress* column of the board: type a title and press **Enter**. Use **+ New task** when you want to fill in more at once.

A task can hold:

| Field | Notes |
|---|---|
| **Title** | Required, up to 200 characters |
| **Type** | Task, bug, story or epic |
| **Priority** | Low, medium, high or critical. A *critical* task that is overdue makes the project [off track](help:health) |
| **Assignee** | Must be an active member of the project |
| **Estimate (hours)** | Feeds [workload](help:workload), the [critical path](help:reports) and burndown |
| **Start and due dates** | The due date must not be before the start date |
| **Labels** | Lower-case words such as `frontend` or `bug` |
| **Milestone** | Ties the task to a [milestone](help:milestones) |

Click a task to open it. Changes are saved as you make them, and every change is recorded in the task's **History**.

## Subtasks

Break big work down with **Add a subtask**. Subtasks can nest up to [[max_task_depth]] levels (epic, story, task, subtask, subtask). A parent behaves like a container: progress and health count the **leaf** tasks, the ones without subtasks, so nothing is counted twice.

> **Warning:** a parent cannot be closed while a subtask is open, and an open subtask cannot be added under a closed parent. Deleting a parent also deletes its subtasks, so the app asks you to confirm first. Only managers and admins can delete tasks.

## Comments and mentions

Write a comment at the bottom of a task. Type `@` followed by a username to mention someone; when [Cliq notifications](help:cliq) are switched on, they are told. You can edit or delete your own comments, and managers can delete anyone's.

## Who can do what

Members can create and edit tasks **in projects they belong to**. Managers and admins can do it in any project. Viewers can read everything but change nothing. See [roles](help:roles).
