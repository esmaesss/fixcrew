# FixCrew

A crew of AI agents that proves a bug with a failing test, fixes it, tests the fix in a sandbox and
hands it to a human. A Guide answers questions about the repo and shows the lines it read.

![The dashboard with the six members of the crew](docs/images/dashboard.png)

| | Member | Job |
|---|---|---|
| <img src="src/fixcrew/web/static/crew/detective.svg" width="70" alt=""> | **Detective** | Finds the cause and writes a test that fails because of it |
| <img src="src/fixcrew/web/static/crew/planner.svg" width="70" alt=""> | **Planner** | Plans the smallest change that removes the cause |
| <img src="src/fixcrew/web/static/crew/coder.svg" width="70" alt=""> | **Coder** | Writes the fix, within limits that are checked by code |
| <img src="src/fixcrew/web/static/crew/tester.svg" width="70" alt=""> | **Tester** | Not an AI: runs the tests in Docker without network access |
| <img src="src/fixcrew/web/static/crew/critic.svg" width="70" alt=""> | **Critic** | Reviews the fix without seeing the Coder's arguments |
| <img src="src/fixcrew/web/static/crew/guide.svg" width="70" alt=""> | **Guide** | Answers questions about the code |

```mermaid
flowchart LR
    Issue --> Detective -->|test fails: proven| Planner --> Coder --> Tester -->|pass| Critic -->|approved| Human
    Detective -->|not proven| Report
    Tester -->|fail| Coder
    Critic -->|rejected| Coder
```

The routes are fixed in [LangGraph](https://github.com/langchain-ai/langgraph) and decided by code,
not by a model. FixCrew never merges or approves anything.

## Try it on your computer

You need Python 3.12, Git, Docker (for fixes) and a free key from
[build.nvidia.com](https://build.nvidia.com). A free key from
[aistudio.google.com](https://aistudio.google.com) is recommended.

```bash
git clone https://github.com/esmaesss/fixcrew && cd fixcrew
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # put your keys here
fixcrew web --repo path/to/a/repo
```

Then open http://localhost:8765. **Watch the demo** works without keys and without Docker.

| Command | What it does |
|---|---|
| `fixcrew web` | Dashboard: chat, crew, history, apply and undo |
| `fixcrew ask "What does getSum() take?"` | Ask a question in the terminal |
| `fixcrew fix "Shipping is charged at exactly 100.00"` | Run the crew and print the fix, without changing files |
| `fixcrew test` | Run the repo's pytest suite in the sandbox |
| `fixcrew config` | Check `.fixcrew.yml` |

**Your code leaves your computer.** Relevant parts go to NVIDIA and Google. On free plans they may be
used to improve their products, so do not use FixCrew on confidential code. It asks once per repo.
Secret files such as `.env` are never read.

## How the Guide answers

| Question | Way | |
|---|---|---|
| "Which language is used most?" | **count** | Counted from the files, no model involved |
| "What does `getSum()` take as input?" | **search** | RAG: exact names, words (SQLite FTS5) and meaning (embeddings) |
| "Is there a superadmin?", "Does it use ACID?", "Explain this repo" | **expert** | An agent reads the code step by step with read-only tools |

- Every quoted line is checked: a reference to a line that does not exist, or that the model has not
  read, is removed.
- "No" is only accepted after real searches, and the answer lists them.
- It compares the README with the code and points out contradictions.
- It reads Python, JavaScript, TypeScript, HTML and CSS by their structure, other files as text.

## Use it on GitHub

1. Add the secrets `NVIDIA_API_KEY` and `GEMINI_API_KEY` to your repo.
2. Copy [examples/workflow/fixcrew.yml](examples/workflow/fixcrew.yml) to `.github/workflows/`.
3. Under Settings > Actions > General, allow GitHub Actions to create pull requests.

| Action | Who | Result |
|---|---|---|
| Label `ai-fix` on an issue | Write access | A live status comment, then a pull request or a report |
| Label `ai-fix-approved` | Write access | Continues after a plan, if `require_plan_approval` is on |
| Comment `/ask <question>` | Read access* | An answer with links to the lines |
| Label `ai-review` on a pull request | Write access | Comments with suggestions you can accept |

\* On a public repo that is anyone with a GitHub account, using your quota: 30 questions a day and 5
per person. Set `ask_permission: write` to change that. Private repos are off until you set
`allow_private: true`. All settings are in the [requirements](docs/SRS.md), section 5.

> The GitHub part is tested against a simulated GitHub. It has not run on real GitHub yet.

## Safety

- **Sandbox:** tests run without network, root, API keys, host files or the Docker socket, and with
  memory, CPU and time limits. Dependencies are installed in a separate step that has network access.
- **Rules in code:** at most 5 files and 200 lines; existing tests, test settings, `.github/` and
  secret files are locked. A prompt cannot change this.
- **Dashboard:** listens on this computer only and refuses requests from other websites. A change
  needs two confirmations, becomes one commit, and undo is a revert commit.
- **Known limit:** a patch runs in the same process as pytest, so malicious code could forge test
  results. That is why a human reviews every fix.

## Results

<!-- results -->

## Development

```bash
pytest -n 8            # tests that need Docker are skipped without it
ruff check .
python scripts/draw_crew.py    # draws the characters again
```

Set `FIXCREW_DOCKER` if the `docker` command is not on your path. The characters are SVG files with
named groups, so they can be dragged into Figma.

Requirements and decisions are in Turkish: [SRS](docs/SRS.md), [decisions](docs/KARARLAR.md).

## License

MIT. The fonts Paytone One and Figtree are used under the
[SIL Open Font License](src/fixcrew/web/static/fonts/README.md).
