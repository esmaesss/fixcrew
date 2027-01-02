"""Decide between Turkish and English, and make the agents explain in the language of the issue."""

import re

from fixcrew.loop import Rejected

TURKISH = re.compile(
    r"[ğışçöüİĞŞÇÖÜ]|\b(bu|ve|mi|mu|var|yok|ne|nerede|hangi|neler|bana|repo\w*yu|kac|nasil)\b"
)
# Some models slip a word of another script into their answer.
EAST_ASIAN = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")

ONLY_TURKISH = re.compile(r"[ğışİĞŞ]")  # German and French have ç, ö and ü too.


def is_turkish(text: str) -> bool:
    return bool(TURKISH.search(text) or TURKISH.search(text.lower()))


def clearly_turkish(text: str) -> bool:
    """Stricter: one word is not enough, because `var` is also JavaScript."""
    return bool(ONLY_TURKISH.search(text)) or len(set(TURKISH.findall(text.lower())) - {""}) > 1


class Explanations:
    """The general rule in the prompts is easily overlooked between English code and prompts."""

    def __init__(self, source: str, *, turkish: bool = False) -> None:
        """`turkish` if that is known already, also for a source that is too short to tell."""
        self.turkish = turkish or clearly_turkish(source)
        self._east_asian = bool(EAST_ASIAN.search(source))
        self._warned = False
        self.reminder = (
            "\n\nThe issue or pull request above is in Turkish. Write all explanations in Turkish: "
            "notes, titles, reasons, situations, pros and cons. Code, test names and code comments "
            "stay in the language of the repository."
            if self.turkish
            else ""
        )

    def check(self, *texts: str) -> None:
        """Ask once for a translation. A right answer in the wrong language is still useful."""
        if self._warned:
            return
        if not self._east_asian and any(EAST_ASIAN.search(text) for text in texts):
            self._warned = True
            raise Rejected(
                "The explanations contain Chinese, Japanese or Korean characters. Send the same "
                "answer again, with these words in the language of the issue."
            )
        if self.turkish and any(text.strip() and not is_turkish(text) for text in texts):
            self._warned = True
            raise Rejected(
                "The explanations are not in Turkish. Send the same answer again with every "
                "explanation in Turkish. Do not change the code."
            )


class Texts:
    """Pick the Turkish or the English version of a text."""

    def __init__(self, turkish: bool) -> None:
        self.turkish = turkish

    def __call__(self, turkish: str, english: str) -> str:
        return turkish if self.turkish else english
