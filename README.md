# FixCrew

A crew of AI agents that will take a bug from a GitHub issue, prove it with a failing test,
fix it, verify the fix in a sandbox and open a pull request for a human to review.

> **Work in progress: step 2 of 7.** Settings, patch safety rules and the LangGraph workflow
> work today, with scripted agents only. The real agents, sandbox, RAG and GitHub Action are not built yet.

## Development

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
fixcrew config
fixcrew demo
```

`fixcrew config` validates `.fixcrew.yml` and prints the settings in effect.
`fixcrew demo` shows the workflow with scripted agents, without an AI model or API key.

## Who will be able to use it on your repo

- **Fixes** need write access to the repo.
- **Questions** (`/ask`) need read access by default. On a public repo that means anyone with a
  GitHub account, using your API quota, up to 30 questions a day and 5 per person.
  Set `ask_permission: write` in `.fixcrew.yml` to limit questions to people with write access.

These permissions are part of the design; the GitHub integration that enforces them comes in step 6.

Requirements and decisions (in Turkish): [SRS](docs/SRS.md), [decisions](docs/KARARLAR.md).

## License

MIT
