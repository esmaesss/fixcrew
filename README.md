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
| <img src="src/fixcrew/web/static/crew/critic.svg" width="70" alt=""> | **Critic** | Reviews the fix without seeing the Coder's arguments, and writes tests of what worked before. They run on the old and the new code |
| <img src="src/fixcrew/web/static/crew/guide.svg" width="70" alt=""> | **Guide** | Answers questions about the code |

```mermaid
flowchart LR
    Issue --> Detective -->|test fails: proven| Planner --> Coder --> Tester -->|pass| Critic -->|approved| Human
    Detective -->|not proven| Report
    Tester -->|fail| Coder
    Critic -->|rejected| Coder
```

![The Detective at work while the others wait](docs/images/working.png)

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
| `fixcrew test` | Run the repo's tests in the sandbox |
| `fixcrew config` | Check `.fixcrew.yml` |

**Your code leaves your computer.** Relevant parts go to NVIDIA and Google. On free plans they may be
used to improve their products, so do not use FixCrew on confidential code. It asks once per repo.
Secret files such as `.env` are never read.

Fixing works for Python (pytest) and for JavaScript and TypeScript (Jest or Vitest).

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

Install [gh](https://cli.github.com) and log in with `gh auth login`. Then, in the folder of your repo:

```bash
fixcrew init      # shows what is missing, asks, and opens a pull request with the workflow file
fixcrew doctor    # only checks, and says how to solve each problem
```

`init` changes nothing without a yes, tests your keys before it saves them as GitHub secrets, and can
be run again at any time. Add `--lang tr` for Turkish.

<details><summary>Set it up by hand</summary>

1. Add the secrets `NVIDIA_API_KEY` and `GEMINI_API_KEY` to your repo.
2. Copy [examples/workflow/fixcrew.yml](examples/workflow/fixcrew.yml) to `.github/workflows/`.
3. Under Settings > Actions > General, allow GitHub Actions to create pull requests.
4. Create the label `ai-fix`.

</details>

| Action | Who | Result |
|---|---|---|
| Label `ai-fix` on an issue | Write access | A live status comment, then a pull request or a report |
| Label `ai-fix-approved` | Write access | Continues after a plan, if `require_plan_approval` is on |
| Comment `/ask <question>`, or start a new issue with it | Read access* | An answer with links to the lines |
| Comment `/fix <request>` on a pull request | Write access | One tested commit on its branch, or a question |
| Comment `/fix-tests` or `/fix-tests <request>` | Write access | The same, and tests in the way may change |
| Comment `/undo` on a pull request | Write access | The list of its changes; `/undo 1` takes one back |
| Comment `/review` on a pull request | Write access | Comments with suggestions you can accept |
| Push to the default branch | Write access | The search index for later questions is updated |

\* On a public repo that is anyone with a GitHub account, using your quota: 30 questions a day and 5
per person. Set `ask_permission: write` to change that. Private repos are off until you set
`allow_private: true`. All settings are in the [requirements](docs/SRS.md), section 5.

`/fix the limit should be 150` changes an open pull request:

- If the behaviour changes, a new test must fail before and pass after the change. For a rename or a
  comment the existing tests must pass.
- It never changes existing tests. If one is in the way, FixCrew stops and shows it. If you agree, write
  just `/fix-tests`, or `/fix-tests <request>` from the start.
- If the request is not clear, FixCrew asks one question with numbered choices instead of guessing. Anybody
  with write access answers with `/fix 1`, or adds something: `/fix 1 but only for users`. If the code has
  changed since the question, it looks at the first request again. If more than one question is open, name
  the one you mean: `/fix A1`. While a question is open, a request that starts with a number of its choices
  counts as an answer; the comment shows how it was understood. Questions do not count as one of the 10
  fixes a day; they have their own limit of 50.
- It writes nothing if the pull request comes from a fork, has conflicts or failing tests, or got another
  commit in the meantime. With `/fix-tests` failing tests are allowed.
- `require_plan_approval` does not hold it up, because the request is already the instruction of a person.

`/fix-tests` allows changes to the tests that are in the way, only for this one run:

- The code changes first. Then only the tests in the way are adapted. Code, not a model, checks that no
  other test in the file is different. A test that the change broke by mistake stays as it is.
- The code and the tests are two commits that arrive together. The comment shows each changed test before
  and after, and each deleted one with the reason.
- If the name of an adapted test is no longer true, such as `test_shipping_is_5_00`, the program gives it a
  new one and the comment shows both. A name that another file uses stays as it is.
- If tests fail already, it repairs those that your request is about, in the code or in the test, whichever
  is wrong. It asks if that is unclear, and only lists the others.
- Tests that are made while they run, for example in a loop, have to be changed by hand.

`/undo` takes back what `/fix` and `/fix-tests` added. Nothing is deleted from the history, it is a new
commit:

- `/undo` alone lists the changes and changes nothing. `/undo 1` takes back the first one, `/undo 1 code`
  or `/undo 1 tests` only a part of it. New tests that came together with the code count as tests.
- All tests run first. If one would break, or if they cannot run, FixCrew shows it and waits for
  `/undo confirm`. The answer only counts for the last result and as long as no new commit is added.
- Git works out the undo without a model. Only if later commits changed the same lines, FixCrew names
  them and the agents write those lines; the tests and the Critic check them. If other tests break or
  there is no good result after 3 attempts, nothing is added.
- An undo cannot be undone: write your `/fix` once more. It does not count as one of the fixes of the day.
- An older workflow file does not react to `/undo`. `fixcrew init` updates it.

If an issue already has an open pull request from FixCrew, the label `ai-fix` does not start a second one.

The search by meaning uses the free Gemini plan: 100 pieces of code per minute and 1000 per day
(measured on 2026-12-27). After a push FixCrew waits for the minutes, for up to 25 of them, and the
next push continues; you can also start it by hand under Actions > FixCrew > Run workflow. Source code
comes first, tests and documents last.
Without the search by meaning, `/ask` uses exact names and words.

If your default branch is not `main` or `master`, name it under `push` in the workflow
file; `fixcrew init` does this for you.

### First runs on real GitHub

Done on 2026-12-25 in [fixcrew-deneme](https://github.com/esmaesss/fixcrew-deneme), a small shop with
planted bugs. One run each, so this shows that it works, not how often.

| Action | Result | Time* |
|---|---|---|
| `/ask` | [Right answer](https://github.com/esmaesss/fixcrew-deneme/issues/1) with a link to the line | 20 s |
| `ai-fix` | [Correct pull request](https://github.com/esmaesss/fixcrew-deneme/pull/3) with a test that proves the bug, first attempt | 4 min |
| `/review` | [Found the planted bug](https://github.com/esmaesss/fixcrew-deneme/pull/4) and suggested the right line | 3 min |
| `/fix <request>` | [One correct commit with three tests](https://github.com/esmaesss/fixcrew-deneme-2/pull/8), on 2026-12-29 | 6 min |
| `/fix this is not right` | [A question, and no commit](https://github.com/esmaesss/fixcrew-deneme-2/pull/8), on 2026-12-29 | 3 min |

\* Without the installation, which takes about 20 seconds.

## Safety

- **Sandbox:** tests run without network, root, API keys, host files or the Docker socket, and with
  memory, CPU and time limits. Dependencies are installed in a separate step that has network access.
- **Rules in code:** at most 5 files and 200 lines; existing tests, test settings, `.github/` and
  secret files are locked. A prompt cannot change this.
- **Dashboard:** listens on this computer only and refuses requests from other websites. A change
  needs two confirmations, becomes one commit, and undo is a revert commit.
- **Known limit:** a patch runs in the same process as the tests, so malicious code could forge test
  results. That is why a human reviews every fix.

## Results

The numbers come from runs with free models. Nemotron 3.5 Super did nearly all the work, because the
other models did not answer or their quota was used up.

**Fixing:** 20 small Python repos with one planted bug each ([evals/bugs.py](evals/bugs.py)). A fix
counts as solved only if it passes a hidden test that the agents never see.

| | Solved | Wrongly called solved | Tokens per bug | Time per bug |
|---|---:|---:|---:|---:|
| The crew with the check of old behaviour, 2026-12-26 | 19 of 20 | 0 | 18,500 | 107 s |
| The crew, 2026-12-26 | 19 of 20 | 1 | 15,600 | 86 s |
| The crew, 2026-12-24 | 20 of 20 | 0 | 18,000 | 80 s |
| One agent, one attempt, 2026-12-24 | 19 of 20 | 1 | 8,300 | 29 s |

Read this with care:

- The first full run of the crew solved **16 of 20**, with one wrong fix. Three failures came from the
  form in which the Coder had to answer. That form was then changed and the same 20 bugs were run
  again, so 20 of 20 is not a result on unseen bugs.
- The wrong fix of 2026-12-26 repaired the reported bug, but broke an empty price list. That is why the
  Critic now also writes tests of what worked before. On saved fixes this check stopped both bad ones,
  which have the same mistake, and none of the 38 good ones. It was built after seeing that mistake,
  so this does not show how well it finds others.
- In the newest run the crew gave up on one bug after three attempts. It solved the same bug in five of
  five repeats, so results differ from run to run.
- A difference of one bug is too small to show that the crew is better than one agent. These bugs are
  too easy for that. The crew costs about twice as many tokens and takes almost three times as long.
- The bugs were written for this project. A run on SWE-bench has not been done yet.

**Changing a pull request:** 12 requests for the same shop ([evals/change.py](evals/change.py)): 6 changes
judged by a hidden test, and 6 that must end without a change.

- The latest run gave 11 of 12, with no wrong change. The miss: an existing test was in the way. FixCrew
  tried three times instead of asking at once. It changed nothing and named the test.
- An earlier run changed the code in 2 of 2 vague requests, such as "make shipping cheaper". Now it first
  reads the request without the code. This was built after seeing the mistake; 24 other sentences, which
  were not used to build it, were all judged right.
- **Wrong units:** once, a limit of 150.00 became `150_000` cents instead of `15_000`. The new test had
  the same mistake, so it passed, and the Critic approved it. Asked again about this change, it approved it
  in 6 of 6 tries. Now code compares the amounts of a request with the numbers in the change, and the comment
  lists them. Still look at them before you merge: amounts in words are not checked.
- A change took 1 to 7 minutes in that run and up to 16 in a slower one; a question took under a minute.

**Answering:** 15 questions about [examples/shop](examples/shop) ([evals/chat.py](evals/chat.py)). The
check looks for required facts, the expected way and evidence from the right file.

- With the first 14 questions, two runs gave 14 of 14 and 13 of 14. The miss was a right answer that
  took the slow way. The latest run gave 15 of 15.
- Counted and searched answers took under 5 seconds, expert answers 25 to 141 seconds.
- A comment in the shop promises free shipping "from 100.00", but the code starts above it. The
  Guide is told to compare comments with the code, yet it reported this in only 2 of 5 answers.
- The prompts were improved with this same shop, so expect less on your own repo. On FixCrew's own
  code we asked 9 new questions and read the answers. Most were right. One answered a message of the
  program instead of the question, which is fixed. One was
  wrong: asked what happens when two people add the label at the same time, the Guide said that two
  runs would start at once. Now code lists the rules of the workflow files for it. In 4 of 4 answers
  it then said that the second run waits, before in 2 of 4; one of the 4 was still wrong about what
  the second run does. Check the cited lines before you rely on an
  answer, above all when it says that something is missing.

```bash
python evals/run.py --mode crew --jobs 5
python evals/run.py --mode single --jobs 5
python evals/chat.py --jobs 3
```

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
