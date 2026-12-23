"""read_workspace and save_note: the agent's working memory. read_skill: how to do a task."""

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from censei.tools.context import ToolContext, ToolInput, ToolResult
from censei.workspace import WorkspaceError

CHARACTERS_SHOWN = 12_000


class TextResult(ToolResult):
    text: str = ""


class ReadWorkspace(ToolInput):
    path: str = Field(default="", description="Such as 'notes.md'. Empty lists all files")
    start: int = Field(default=0, ge=0, description="Character to start from, for long files")


async def read_workspace(ctx: ToolContext, request: ReadWorkspace) -> TextResult:
    if not request.path.strip("./ "):
        return TextResult(text="\n".join(ctx.workspace.files()) or "The workspace is empty.")
    try:
        text = ctx.workspace.read(request.path)
    except WorkspaceError as error:
        return TextResult(problems=[str(error)])
    end = request.start + CHARACTERS_SHOWN
    more = [f"There is more. Continue with start={end}."] if len(text) > end else []
    return TextResult(text=text[request.start : end], problems=more)


class SaveNote(ToolInput):
    text: str = Field(min_length=1, max_length=2_000, description="One thing worth remembering")


async def save_note(ctx: ToolContext, request: SaveNote) -> TextResult:
    try:
        ctx.workspace.add_note(request.text)
    except WorkspaceError as error:
        return TextResult(problems=[str(error)])
    return TextResult(text="Saved to notes.md.")


class Skill(BaseModel):
    name: str
    description: str
    instructions: str


def load_skills(folder: Path) -> dict[str, Skill]:
    """Every `<name>/SKILL.md`: a short header the agent always sees, then the full instructions."""
    skills = {}
    for path in sorted(folder.glob("*/SKILL.md")):
        _, header, body = path.read_text().split("---\n", 2)
        skill = Skill.model_validate(yaml.safe_load(header) | {"instructions": body.strip()})
        if skill.name != path.parent.name:
            raise ValueError(f"{path}: the name in the header must match the folder")
        skills[skill.name] = skill
    return skills


class ReadSkill(ToolInput):
    name: str = Field(description="Name of the skill")


async def read_skill(ctx: ToolContext, request: ReadSkill) -> TextResult:
    skills = load_skills(ctx.skills)
    if request.name not in skills:
        return TextResult(problems=[f"There is no such skill. Skills: {', '.join(skills)}."])
    return TextResult(text=skills[request.name].instructions)
