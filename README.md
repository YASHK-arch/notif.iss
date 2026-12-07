# notif.iss

Creates draft PRs for new, unassigned issues opened by selected GitHub users. The default people are `@hpdang`, `@Saksham-Sirohi`, `@Rachit7168`, and `@ArnavBallinCode`.

Every repository independently allows at most three open bot draft PRs. Further eligible issues stay queued until one of that repository's drafts closes. Groq receives the issue plus a small source snapshot, proposes text-file changes, and the bot opens a draft PR. A direct review link is emailed to `MAIL_TO`.

Set these GitHub Actions secrets: `BOT_GITHUB_TOKEN` (a token for **your GitHub account** with Contents read/write and Pull requests read/write for your forks, plus Issues read for every target repo), `GROQ_API_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, and `MAIL_TO`. Optional: `SMTP_HOST`, `SMTP_PORT`, `MAIL_FROM`, `GROQ_MODEL`, and `ALLOWED_ISSUE_AUTHORS` (comma-separated logins, replacing the default allowlist).

You do not need Fossasia write access. The bot creates or reuses a fork under the account owning `BOT_GITHUB_TOKEN`, writes the generated branch there, then opens a draft PR from that fork to Fossasia. The token needs permission to create forks and write to your own forks.

## Choose people per repository

In `repos.txt`, put the repository first, followed by the people permitted to trigger a PR. Use GitHub `@` logins:

```text
fossasia/eventyay @hpdang @Saksham-Sirohi
fossasia/visdom @Rachit7168 @ArnavBallinCode
fossasia/voxbento @hpdang
```

Each line has its own allowlist. If you leave names off a line, the global `ALLOWED_ISSUE_AUTHORS` secret is used; if that secret is unset, the four default people are used. Commit and push `repos.txt`; the workflow runs immediately and uses the changed rules.

Run `python repo_watcher.py cloud --dry-run` to inspect candidates without writes.

## Test signal

The **Mark new issue as received** workflow adds an 👀 reaction immediately whenever
an issue is opened in this repository. It confirms GitHub Actions received the issue
event. The separate **Issue-to-draft-PR bot** runs on its schedule (or from **Run
workflow**) and creates the draft PR only when the issue is eligible and all required
secrets are configured.
