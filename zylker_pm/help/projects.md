---
title: Projects and their lifecycle
summary: Create a project, set its dates and owner, manage members and move it through its statuses.
topic: Projects
audience: manager
order: 20
contexts: settings
related: roles, milestones, csv
---

## Creating a project

Managers and admins create projects with **+ New project** in the sidebar. A project needs a **key** (2 to 10 letters or digits, starting with a letter, for example `WEB`) and a name. The key becomes the prefix of every task key (`WEB-1`, `WEB-2`, ...), so choose it once and well: it cannot be changed later.

Optional but valuable: an **owner**, a **start date** and a **due date**. The dates drive the [health](help:health) status and the timeline, so projects without them are judged only on overdue tasks.

## Statuses

| Status | Meaning |
|---|---|
| **Planning** | Being shaped; work has not started |
| **Active** | The normal state |
| **On hold** | Paused. Health shows *on hold* instead of judging it |
| **Completed** | Finished. Not allowed while the project still has open tasks |
| **Archived** | Read-only for everyone, hidden from the dashboard by default |

> **Note:** archived projects are read-only for all roles, admins included. Change the status back to make edits.

## Members

Open **Settings** and use **Add a member**. Members of a project can create and edit its tasks (if their role allows) and can be assigned work. A person who still has open tasks in the project cannot be removed from it, and neither can the owner.

## Settings, step by step

1. Open the project and choose the **Settings** tab.
2. Change the details and press **Save changes**.
3. Add or remove members in the *Members* box.
4. The *Danger zone* deletes the project and everything in it. Only admins can do it, and you must type the project key to confirm.
