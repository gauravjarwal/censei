"""Rules about the repository itself: pinned versions and module boundaries."""

import ast
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "censei"


@pytest.mark.req("R20")
def test_python_dependencies_have_exact_versions():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    dependencies = [
        *project["project"]["dependencies"],
        *(d for group in project["dependency-groups"].values() for d in group),
    ]
    assert dependencies
    assert [d for d in dependencies if "==" not in d] == []
    assert (ROOT / "uv.lock").exists()


@pytest.mark.req("R20")
def test_container_images_are_pinned_by_digest():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"].values()
    ours = {s["image"] for s in services if "build" in s}
    images = [s["image"] for s in services if s["image"] not in ours]
    for file in ROOT.glob("docker/*Dockerfile"):
        stages = re.findall(r"^FROM (\S+)(?: AS (\S+))?", file.read_text(), re.M)
        names = {name for _, name in stages}
        images += [image for image, _ in stages if image not in names]
    assert images
    assert [image for image in images if "@sha256:" not in image] == []


def imported_modules(file: Path) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(file.read_text())):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


@pytest.mark.req("R17")
def test_only_the_agent_package_knows_the_agent_framework():
    """Keeps the framework replaceable: changing it means rewriting one folder."""
    offenders = [
        str(file.relative_to(SOURCE))
        for file in SOURCE.rglob("*.py")
        if file.relative_to(SOURCE).parts[0] != "agent"
        and any(m.split(".")[0] == "pydantic_ai" for m in imported_modules(file))
    ]
    assert offenders == []


@pytest.mark.req("R17")
def test_the_web_app_only_shares_types_with_the_rest():
    """So that it can run without the database, the models or the agent."""
    shared = {"censei.contracts", "censei.api.schemas"}
    used = {
        module
        for file in (ROOT / "ui").glob("*.py")
        for module in imported_modules(file)
        if module.split(".")[0] == "censei"
    }
    assert used == shared
