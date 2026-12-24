import pytest
from pydantic import ValidationError

from fixcrew.models import CodeRef, Diagnosis, FileChange


def test_diagnosis_needs_a_trigger_scenario():
    with pytest.raises(ValidationError):
        Diagnosis(
            title="Crash",
            why_it_is_a_bug="Divides by zero",
            trigger_scenarios=[],
            evidence=[CodeRef(path="a.py", start_line=1, end_line=1)],
        )


def test_code_ref_rejects_reversed_lines():
    with pytest.raises(ValidationError):
        CodeRef(path="a.py", start_line=5, end_line=4)


def test_rename_needs_old_path():
    with pytest.raises(ValidationError):
        FileChange(path="a.py", status="renamed")
