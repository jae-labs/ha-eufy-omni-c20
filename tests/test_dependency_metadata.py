import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_home_assistant_requirements_match_project_dependencies():
    manifest_path = ROOT / "custom_components/eufy_omni_c20/manifest.json"
    pyproject_path = ROOT / "pyproject.toml"

    manifest = json.loads(manifest_path.read_text())
    project = tomllib.loads(pyproject_path.read_text())["project"]

    assert manifest["requirements"] == project["dependencies"]
