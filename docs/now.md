# `/now` setup

Set these values in the private instance `config.py`:

```python
NOW_GITHUB_REPO = "owner/repo"
NOW_GITHUB_PATH = "path/to/now.md"
NOW_GITHUB_TOKEN = "github-token-with-contents-read-access"
```

The token needs read access to repository contents.

The note must include a `last_modified` date and a title:

```markdown
---
last_modified: 2026-12-22
---

# What I’m up to

A short update.
```

After deployment, open `/now` to trigger the initial fetch. The first request
may return `503`; confirm a later request returns `200` and shows **Last
Updated**. `/readyz` does not verify `/now`.
