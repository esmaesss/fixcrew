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


class Investigation(BaseModel):
    """The Detective's result. `proof_test` is the new test that fails because of the bug."""

    notes: Text
    diagnosis: Diagnosis | None = None
    proof_test: FileChange | None = None

    @model_validator(mode="after")
    def _check_proof(self) -> Self:
        if self.proof_test and not self.diagnosis:
            raise ValueError("a proof test needs a diagnosis")
        if self.proof_test and self.proof_test.status != "added":
            raise ValueError("the proof test must be a new file")
        return self

    @property
    def proven(self) -> bool:
        return self.proof_test is not None


class Plan(BaseModel):
    files: Annotated[list[Text], Field(min_length=1)]
    approach: Text
    risks: list[Text] = []


class Patch(BaseModel):
    changes: list[FileChange]
    explanation: FixExplanation


class CheckResult(BaseModel):
    """The Tester's or the Critic's verdict, with details the Coder can act on."""

    passed: bool
    details: str = ""
