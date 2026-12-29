"""The language model says what unknown columns of a home table mean.

It gets headings and a few rows only, never the numbers to import, and a person
confirms or changes every column. The fixed rules of each import decide whether
the answer is usable at all. See pressure_file.py, glucose_file.py and
weight_file.py for the prompt and the check of each kind of table.
"""

from pydantic import BaseModel, Field, ValidationError

from blutbild_buddy import llm
from blutbild_buddy.sheets import width


class _Column(BaseModel):
    number: int
    holds: str


class _Columns(BaseModel):
    columns: list[_Column] = Field(max_length=100)


def sample(found) -> list[list[str]]:
    """What the language model gets to see: headings and a few rows."""
    start = max(found.layout.header - 1, 0)
    return [[cell[:60] for cell in row] for row in found.rows[start:start + 14]]


def ask(client: llm.Client, rows: list[list[str]], roles: tuple[str, ...], system: str,
        usable) -> list[str] | None:
    """The role of each column, or None if the answer cannot be used.

    `usable` checks the roles with the fixed rules of the import.
    """
    columns = width(rows)
    lines = [" | ".join(f"{index + 1}: {cell}" for index, cell in enumerate(row) if cell)
             for row in rows]
    schema = {
        "type": "object", "additionalProperties": False, "required": ["columns"],
        "properties": {"columns": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["number", "holds"],
            "properties": {"number": {"type": "integer"}, "holds": {
                "type": "string", "enum": [*(one for one in roles if one), "other"]}}}}}}
    try:
        text = client.chat(system, "\n".join(lines), schema, 3000, thinking=False)
        answer = _Columns.model_validate(llm.find_json(text))
    except llm.Unreachable:
        raise
    except (llm.ModelError, ValidationError):
        return None
    found = [""] * columns
    for one in answer.columns:
        if 0 < one.number <= columns and one.holds in roles:
            found[one.number - 1] = one.holds
    return found if usable(found) else None
