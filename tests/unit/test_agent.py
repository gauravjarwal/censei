"""How the agent is put together: its skills and the shape of its tools."""

import inspect
import shutil
from pathlib import Path

import pytest

from censei.agent.agent import instructions
from censei.tools import explore, facts, memory, python, search
from censei.tools.context import ToolContext, ToolInput, ToolResult

SKILLS = Path(__file__).resolve().parents[2] / "skills"
TOOLS = [
    facts.query_facts,
    search.search_docs,
    explore.explore_ontology,
    python.run_python,
    memory.read_skill,
    memory.read_workspace,
    memory.save_note,
]


@pytest.mark.req("R11")
def test_there_is_a_way_of_working_for_each_kind_of_task():
    skills = memory.load_skills(SKILLS)
    assert set(skills) == {
        "lookup", "compute", "chart", "table", "summarize", "check-consistency",
    }  # fmt: skip
    text = instructions(SKILLS)
    assert all(f"`{s.name}`: {s.description}" in text for s in skills.values())


@pytest.mark.req("R12")
def test_a_new_skill_file_is_found_without_changing_code(tmp_path):
    shutil.copytree(SKILLS, tmp_path, dirs_exist_ok=True)
    (tmp_path / "map").mkdir()
    (tmp_path / "map" / "SKILL.md").write_text("---\nname: map\ndescription: Draw a map\n---\nGo.")
    assert "`map`: Draw a map" in instructions(tmp_path)


@pytest.mark.req("R16")
@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t.__name__)
def test_every_tool_has_a_typed_input_and_output(tool):
    signature = inspect.signature(tool)
    context, request = (p.annotation for p in signature.parameters.values())
    assert context is ToolContext
    assert issubclass(request, ToolInput)
    assert issubclass(signature.return_annotation, ToolResult)
