# CLAUDE.md

Read and follow [AGENTS.md](AGENTS.md) and [AGENT_PLAYBOOK.md](AGENT_PLAYBOOK.md) for all tasks in this repository.

- Always run `python agent_cli.py status` first.
- If the user has not onboarded a CV yet (`configured: false`), run `python agent_cli.py onboard <cv_path> --apply` after confirming their extracted profile.
- Never fabricate skills/experience outside `profile.json`, never bypass CAPTCHAs or login walls, and always send emails via `agent_cli.py send` so deduplication and daily caps are enforced.
- Run `pytest -v` (backend) and `cd web && npm test && npm run build` (frontend) after code edits.
