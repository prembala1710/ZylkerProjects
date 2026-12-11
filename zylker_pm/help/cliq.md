---
title: Zoho Cliq notifications
summary: What the app posts to a Cliq channel, how to switch it on and how to schedule the digest.
topic: Integrations
audience: admin
order: 140
contexts:
related: users-admin, reports
---

## What gets posted

When Cliq is configured, the server posts to one channel, in the background. A Cliq outage never makes a request fail, and nothing is sent for a change that was rolled back. It posts when:

- a task is assigned to someone other than the person who assigned it
- a task is completed, or marked blocked
- someone is `@mentioned` in a comment
- a project's status changes
- the digest runs

Task titles are stripped of Cliq formatting first, so a title cannot add links, bold text or mentions to a channel.

## Switching it on

Set the environment variable `ZYLKER_CLIQ_ENDPOINT` to your channel's incoming-webhook URL before starting the server, and optionally `ZYLKER_CLIQ_BOT_UNIQUE_NAME` to post as a bot. The URL contains a key, so keep it secret. Set `ZYLKER_PUBLIC_URL` so task keys in messages become clickable links.

## The digest

The digest lists overdue and due-soon tasks by person. Run it by hand with `zylker-pm digest --post`, or schedule it:

```cron
0 9 * * 1-5  cd /srv/zylker && ZYLKER_CLIQ_ENDPOINT='https://cliq.zoho.com/...' zylker-pm digest --post
```

> **Tip:** after setting it up, run `zylker-pm digest --post` once and check the channel. Delivery is tested against a stand-in server, not against live Cliq.
