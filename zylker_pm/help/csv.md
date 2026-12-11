---
title: Importing and exporting tasks (CSV)
summary: Bring in a Jira-style export with a safe dry run, or take your tasks out as a spreadsheet.
topic: Data
audience: manager
order: 130
contexts: list, settings
related: projects, tasks
---

## Export

On the **List** tab of a project press **Export CSV**. You get every task as a UTF-8 file that opens in a spreadsheet. Cells that start with `=`, `+`, `-` or `@` are prefixed with an apostrophe so a spreadsheet never runs task text as a formula; importing the file again removes the prefix, so a round trip loses nothing.

## Import

Managers and admins import from **Settings, Import tasks from CSV**.

1. Choose the file, which can have up to [[import_row_limit]] rows and [[import_megabytes]] MB.
2. Run a **dry run** first. It checks every row and reports problems without saving anything.
3. Fix the rows it names, then import for real.

Valid rows are imported and bad rows are reported by row number: one bad row never blocks the rest.

## Columns it understands

Headers are matched ignoring case, and extra columns are ignored.

| Field | Accepted headers |
|---|---|
| Title (required) | `title`, `summary`, `name`, `task`, `task name` |
| Description | `description` |
| Type | `type`, `issue type`, `work type` |
| Status | `status` (To Do, In Progress, In Review, Blocked, Done, Cancelled and common synonyms) |
| Priority | `priority` (Lowest to Highest, Blocker, Critical and so on) |
| Assignee, reporter | `assignee`, `assigned to`, `owner` / `reporter`, `creator` |
| Dates | `start date`, `due date` |
| Estimate | `estimate (hours)`, `estimate hours`, `estimate` |
| Labels | `labels`, `label`, `tags` |
| Key | `issue key`, `key`, `external ref` |

> **Warning:** a date such as `07/30/2026` is refused as ambiguous (is it month first or day first?). Use `2026-07-30` or `30-Jul-2026`.

Unknown assignees are left unassigned with a warning, unless you tick *Add missing assignees as members*. Rows whose key was already imported are skipped, so importing the same file twice does not duplicate tasks. Subtask links and milestones are not imported.
