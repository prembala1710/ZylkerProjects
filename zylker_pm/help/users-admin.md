---
title: Managing users and tokens
summary: Add people, set their role and weekly capacity, issue new tokens and deactivate leavers.
topic: Admin and access
audience: admin
order: 120
contexts: users
related: roles, cliq
---

## Adding a person

Open **Users and access** and choose **+ New user**. Enter a username (lower-case letters, digits, `.`, `_` or `-`), a display name, their role and their weekly capacity in hours. The app then shows their **API token once**. Copy it and give it to them securely: it cannot be shown again.

> **Warning:** treat tokens like passwords. Anyone who has a token can act as that person.

## Changing a person

| To | Do this |
|---|---|
| Change a role | Pick another role in the person's row. The change applies at once |
| Set capacity | Edit the weekly hours. [Workload](help:workload) uses it |
| Replace a lost or leaked token | Press **New token**. The old token stops working immediately |
| Remove access | Press **Deactivate**. Their history stays, and they can no longer sign in. **Reactivate** brings them back |

The last active admin cannot be demoted or deactivated, so the organisation can never lock itself out.

## Good practice

- Give people the lowest [role](help:roles) that lets them do their job.
- Rotate a token when someone leaves a team or a laptop is lost.
- Deactivate rather than delete: tasks and comments keep their author.
