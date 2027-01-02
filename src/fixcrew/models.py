"""Data shared between the agents."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, model_validator

Text = Annotated[str, Field(min_length=1)]
LineNumber = Annotated[int, Field(ge=1)]


class CodeRef(BaseModel):
    """A line range in the repo, used as evidence for a claim."""

    path: Text
    start_line: LineNumber
    end_line: LineNumber

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must not be before start_line")
        return self


class Diagnosis(BaseModel):
    """What the Detective found, written so that a student can follow it."""

    title: Text
    why_it_is_a_bug: Text
    trigger_scenarios: Annotated[list[Text], Field(min_length=1)]
    evidence: Annotated[list[CodeRef], Field(min_length=1)]


class FixExplanation(BaseModel):
    """Why the Coder chose this fix."""

    reasoning: Text
    pros: list[Text]
    cons: list[Text]


class FileChange(BaseModel):
    """One file in a patch. For a rename, `old_path` is the previous path."""

    path: Text
    status: Literal["added", "modified", "deleted", "renamed"]
    lines_added: Annotated[int, Field(ge=0)] = 0
    lines_deleted: Annotated[int, Field(ge=0)] = 0
    old_path: Text | None = None

    @model_validator(mode="after")
    def _check_rename(self) -> Self:
        if (self.status == "renamed") != (self.old_path is not None):
            raise ValueError("old_path is required for renames and only for renames")
        return self


class Issue(BaseModel):
    """The GitHub issue being fixed. Its text is untrusted input."""

    number: Annotated[int, Field(ge=1)]
    title: Text
    body: str = ""
    # Only for a change of a pull request. The request comes from a person with write access.
    request: str = ""
    subject: str = ""  # The request in one line, for the title of the commit.
    changes: str = ""  # What the pull request has changed so far.
    comments: str = ""
    # `/fix-tests`: a person allows changing existing tests that are in the way of the request.
    may_change_tests: bool = False
    failing_tests: list[str] = []  # They fail already, before any change.
    failing_details: str = ""


class FileEdit(BaseModel):
    """The new full text of a file, or None to delete it. A move is a delete plus a write."""

    path: Text
    new_text: str | None


Decision = Literal[
    "fix_bug",
    "change_behaviour",
    "keep_behaviour",
    "only_tests",
    "tests_must_change",
    "unclear",
    "too_big",
    "already_done",
    "not_allowed",
]


class Amount(BaseModel):
    """An amount of a request, and how the code writes another amount of the same kind."""

    asked: Annotated[Text, Field(description="As the request writes it, with its unit")]
    known: Annotated[
        str, Field(description="An amount that the code has already, as people write it, in digits")
    ] = ""
    known_in_code: Annotated[
        str, Field(description="The number in the code that stands for known, copied exactly")
    ] = ""


class Investigation(BaseModel):
    """The Detective's result. `proof_test` is a new test that should fail because of the bug."""

    notes: Text
    decision: Decision = "fix_bug"
    diagnosis: Diagnosis | None = None
    proof_test: FileEdit | None = None
    places: list[CodeRef] = []  # Lines that a question to the person is about.
    question: str = ""  # If the request is unclear, with the answers to choose from.
    choices: list[str] = []
    amounts: list[Amount] | None = []  # None if they could not be read.
    # Tests that failed already and that the request is about.
    must_pass: list[str] = []  # The test is right, so the code has to change.
    outdated: list[str] = []  # The test itself is wrong.

    @model_validator(mode="after")
    def _check_proof(self) -> Self:
        if self.proof_test and not self.diagnosis:
            raise ValueError("a proof test needs a diagnosis")
        return self


class Conflict(BaseModel):
    """An existing test expects exactly what a request wants to be different."""

    notes: Text  # For the person who asked.
    places: Annotated[list[CodeRef], Field(min_length=1)]
    tests: list[str] = []  # Their names in the test results.


class Plan(BaseModel):
    files: Annotated[list[Text], Field(min_length=1)]
    approach: Text
    risks: list[Text] = []


class Patch(BaseModel):
    edits: list[FileEdit]
    explanation: FixExplanation


class ChangedTests(BaseModel):
    """New versions of test files. `deleted` names each deleted test and says why. `renamed` gives
    the new name of a test, both as in the test results."""

    edits: list[FileEdit]
    deleted: dict[str, str] = {}
    renamed: dict[str, str] = {}
    reasoning: Text


class CheckResult(BaseModel):
    """A verdict from the sandbox or the Critic, with details the Coder can act on."""

    passed: bool
    details: str = ""
    broken: list[str] = []  # Existing tests that passed before the change.


class Review(CheckResult):
    """The Critic's verdict, and a test of behaviour that worked before the change."""

    old_behaviour_test: FileEdit | None = None


class Comparison(BaseModel):
    """The same tests on the code before and after a change."""

    kept: int = 0  # Passed before and still pass.
    broken: list[str] = []  # Passed before and do not pass any more.
    details: str = ""


class Effect(BaseModel):
    """What a change does to all tests of a repo, compared with their results before it."""

    finished: bool = True  # False if the tests gave no result with the change.
    failing: list[str] = []  # They fail now and did not fail before.
    gone: list[str] = []  # They passed before and do not run any more.
    still_failing: list[str] = []  # They failed before as well.
    passed: int = 0
    details: str = ""


class Clash(BaseModel):
    """Lines that a change has written and that later commits changed again."""

    number: int
    path: Text
    before: str  # The lines before the change that is taken back.
    written: str  # What that change made of them.
    now: str


class Undo(BaseModel):
    """A change that is taken back although later commits touched the same lines."""

    title: str  # Of the pull request.
    subject: str  # What the change had done.
    later: list[str]  # The titles of the commits that are in the way.
    turkish: bool = False  # The language for people.
    clashes: list[Clash]
    files: dict[str, str]  # The files with clashes, with a gap in place of each clash.


class UndoneLines(BaseModel):
    """The text for every clash by its number, and for people what is gone and what stays."""

    texts: dict[int, str]
    removed: Text
    kept: Text


class FailedAttempt(BaseModel):
    """A patch that did not work and why."""

    number: Annotated[int, Field(ge=1)]
    source: Literal["rules", "tests", "review"]
    details: str
    edits: list[FileEdit]

    def summary(self) -> str:
        first_line = next(iter(self.details.strip().splitlines()), "no details")
        return f"Attempt {self.number} ({self.source}): {first_line[:200]}"


class CoderMemory(BaseModel):
    """What the Coder remembers: the last failure in full, older ones as one line each."""

    last: FailedAttempt | None = None
    earlier: list[str] = []

    @classmethod
    def from_failures(cls, failures: list[FailedAttempt]) -> Self:
        if not failures:
            return cls()
        return cls(last=failures[-1], earlier=[failure.summary() for failure in failures[:-1]])
