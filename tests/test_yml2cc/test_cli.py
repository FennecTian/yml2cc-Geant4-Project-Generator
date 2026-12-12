"""Exercise input selection, defaults, and failures through the command line."""
import pytest
import yaml


def test_no_file_option_processes_all_yml_files(project, run_cli):
    for name in ("first", "second"):
        config = dict(project.config, projectname=name)
        (project.cwd / f"{name}.yml").write_text(yaml.safe_dump(config), encoding="utf-8")
    # A file outside the documented *.yml pattern must not be read.
    (project.cwd / "notes.txt").write_text("not a project", encoding="utf-8")
    run_cli()
    for name in ("first", "second"):
        assert (project.cwd / name / "src" / "DetectorConstruction.cc").is_file()


def test_file_option_selects_one_yaml_even_with_a_broken_sibling(project):
    (project.cwd / "broken.yml").write_text("world: [", encoding="utf-8")
    project.run()
    assert project.cc.is_file()


def test_empty_project_and_namespace_use_documented_defaults(project):
    project.config.update(projectname="", namespace="")
    project.run()
    assert project.cc.is_file() and project.root.name == "TestProject"
    assert "namespace G4 {" in project.cc.read_text(encoding="utf-8")
    assert "project(TestProject)" in (project.root / "CMakeLists.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("problem, detail", [
    ("missing-world", "world"),
    ("unknown-shape", "UnknownSolid"),
])
def test_invalid_geometry_returns_an_error(project, problem, detail):
    if problem == "missing-world":
        del project.config["world"]
    else:
        project.config["world"]["shape"] = "UnknownSolid"
    result = project.run(check=False)
    assert result.returncode != 0
    assert detail in (result.stdout + result.stderr)
    assert not project.cc.exists()


def test_construction_only_requires_an_existing_source(project):
    result = project.run("--construction-only", check=False)
    assert result.returncode != 0
    assert "DetectorConstruction.cc" in result.stdout + result.stderr
    assert not project.cc.exists()


def test_failed_update_leaves_existing_source_unchanged(project):
    project.run()
    previous = b'// Work in progress: no Construct() yet.\n#include "Manual.hpp"\n'
    project.cc.write_bytes(previous)
    project.config["includes"] = ["Extra.hpp"]
    result = project.run("-c", check=False)
    assert result.returncode != 0
    assert "Construct" in result.stderr
    assert project.cc.read_bytes() == previous
