"""The persisted formats match their published schemas (T1; design § Persisted formats)."""

import json
from pathlib import Path

import jsonschema

import the_loop
from the_loop.walkthrough import notes
from the_loop.walkthrough.build import dump
from walkthrough_support import FIXTURES

SCHEMAS = Path(the_loop.__file__).parent / "schemas"
GOLDEN = FIXTURES / "golden"


def _schema(name):
    return json.loads((SCHEMAS / name).read_text(encoding="utf-8"))


def test_the_golden_model_matches_the_model_schema():
    model = json.loads((GOLDEN / "pr-7.model.json").read_text(encoding="utf-8"))
    jsonschema.validate(model, _schema("walkthrough-model.schema.json"))


def test_the_golden_notes_and_the_empty_notes_match_the_notes_schema():
    schema = _schema("walkthrough-notes.schema.json")
    jsonschema.validate(
        json.loads((GOLDEN / "pr-7.notes.json").read_text("utf-8")), schema
    )
    jsonschema.validate(notes.empty_notes(), schema)


def test_the_writer_sorts_keys_and_adds_no_timestamp():
    text = dump({"b": 1, "a": {"d": 2, "c": 3}})
    assert text == '{\n "a": {\n  "c": 3,\n  "d": 2\n },\n "b": 1\n}\n'
    model = (GOLDEN / "pr-7.model.json").read_text(encoding="utf-8")
    assert dump(json.loads(model)) == model
    assert "time" not in model.lower() and "date" not in model.lower()
