"""Every language has every text."""

import json
from pathlib import Path
import re

import pytest

FOLDER = Path(__file__).parent.parent / "custom_components/solidping/translations"


def texts(node: dict, path: str = "") -> dict[str, list[str]]:
    """Return the placeholders of each text, by path."""
    found: dict[str, list[str]] = {}
    for key, value in node.items():
        if isinstance(value, dict):
            found |= texts(value, f"{path}{key}.")
        else:
            found[path + key] = sorted(re.findall(r"{\w+}", value))
    return found


@pytest.mark.parametrize("file", FOLDER.glob("*.json"), ids=lambda f: f.stem)
def test_same_texts_as_english(file: Path) -> None:
    """Same keys, same placeholders."""
    english = texts(json.loads((FOLDER / "en.json").read_text()))
    assert texts(json.loads(file.read_text())) == english
