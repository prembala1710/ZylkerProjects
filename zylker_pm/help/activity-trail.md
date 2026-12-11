---
title: Activity and the audit trail
summary: Who changed what, when, with the old and the new value.
topic: Reports and insight
audience: viewer
order: 105
contexts: activity
related: roles, tasks
---

## What is recorded

Every create, update, status change, link, comment and time entry is recorded with **who** did it and **when**. Edits store the old and the new value, so you can see that a due date moved from 12 Mar to 19 Mar and who moved it.

## Where to look

| Place | Shows |
|---|---|
| **Activity** tab of a project | Everything that happened in the project, newest first. Press **Load older activity** for earlier entries |
| **History** in a task | The field-by-field changes of that task |
| Admin audit trail | Changes to users and roles and token changes. Admins only, through the API |

## Good to know

- The trail is append-only: entries cannot be edited or deleted from the app.
- Tokens are never written to it. Issuing a new token is recorded, but not the token.
- Deleted tasks keep their trail entries in the project's activity.
