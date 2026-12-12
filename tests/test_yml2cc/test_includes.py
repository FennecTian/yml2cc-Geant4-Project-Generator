"""从 YAML 和生成的 C++ 两端检查完整生成模式下的 includes。"""

import re

import pytest


def include_tokens(path):
    """保留分隔符、后缀、顺序及重复项，让断言可区分每种 C++ 引用。"""
    return re.findall(
        r"^[ \t]*#[ \t]*include[ \t]*(.*?)[ \t]*$",
        path.read_text(encoding="utf-8"),
        re.MULTILINE,
    )


def test_full_generation_merges_normalized_headers_in_order(project):
    # CADMesh 在字典序中早于 DetectorConstruction，借此检验首项的特殊顺序。
    (project.cwd / "mesh.stl").write_text("solid mesh\nendsolid mesh\n", encoding="ascii")
    project.config["world"]["subvolumes"] = {
        "mesh": {"material": "G4_Al", "shape": "stl", "file": "./mesh.stl"}
    }
    project.run()
    automatic = include_tokens(project.cc)
    assert automatic[0] == '"DetectorConstruction.hh"'
    assert automatic[1:] == sorted(automatic[1:])
    assert len(automatic) == len(set(automatic))
    assert {'"G4Box.hh"', '"CADMesh.hh"', '"G4LogicalVolume.hh"'} <= set(automatic)

    project.config["includes"] = [
        "G4Box", "  G4TwoVector  ", "<vector>", "geometry/config.v2.h",
        "CADMesh.hh", "GeometryParameters.hpp", '"geometry/config.v2.h"',
        "G4TwoVector.hh", "<vector>", '"vector"', "vector", "<CLHEP/Vector/ThreeVector.h>",
        '"DetectorConstruction.hh"', "../headers/Config",
    ]
    project.run()
    assert include_tokens(project.cc) == automatic + [
        '"G4TwoVector.hh"', "<vector>", '"geometry/config.v2.h"', '"GeometryParameters.hpp"',
        '"vector"', '"vector.hh"', "<CLHEP/Vector/ThreeVector.h>", '"../headers/Config"',
    ]


def test_full_include_order_is_stable_across_hash_seeds(project):
    project.config["includes"] = ["Last.hh", "<array>", "First.h", "Last.hh"]
    project.run(seed=1)
    first = include_tokens(project.cc)
    assert first[-3:] == ['"Last.hh"', "<array>", '"First.h"']
    project.cc.unlink()  # 第二次执行必须重新生成源码。
    project.run(seed=42)
    assert include_tokens(project.cc) == first


@pytest.mark.parametrize("empty", [None, []], ids=["null", "empty-list"])
def test_empty_and_omitted_includes_generate_the_same_source(project, empty):
    project.config.pop("includes", None)
    project.run(seed=1)
    baseline = project.cc.read_bytes()
    assert '"G4Box.hh"' in include_tokens(project.cc)
    project.config["includes"] = empty
    project.cc.unlink()
    project.run(seed=1)
    assert project.cc.read_bytes() == baseline


def test_custom_header_only_used_by_detector_construction(project):
    name = "LocalDimensions.hpp"
    (project.cwd / name).write_text(
        "#pragma once\nnamespace Geometry { constexpr double radius = 25.0; }\n",
        encoding="utf-8",
    )
    project.config["includes"] = [name]
    project.config["world"]["parameters"] = "Geometry::radius * mm, 2*m, 3*m"
    project.run()
    assert "Geometry::radius * mm" in project.cc.read_text(encoding="utf-8")
    generated_cpp = [
        p for p in project.root.rglob("*")
        if p.suffix in {".cc", ".cpp", ".hh", ".hpp", ".h"}
    ]
    assert [p for p in generated_cpp if f'"{name}"' in include_tokens(p)] == [project.cc]
    assert not list(project.root.rglob(name)), "includes 不会复制自定义头文件"


@pytest.mark.parametrize(
    "invalid", ["G4TwoVector", {"name": "G4TwoVector"}, 42],
    ids=["string", "mapping", "number"],
)
def test_top_level_includes_requires_a_list(project, invalid):
    project.config["includes"] = invalid
    result = project.run(check=False)
    assert result.returncode != 0
    diagnostic = (result.stdout + result.stderr).lower()
    assert "includes" in diagnostic and "list" in diagnostic, diagnostic


@pytest.mark.parametrize(
    "invalid",
    [
        None, 42, {"name": "A.h"}, [], "", "   ", "two names.h",
        "<unclosed", '"A.h', "<>", "A#B", "A\nB", "A\rB", "A\0B",
    ],
    ids=[
        "null", "number", "mapping", "list", "empty", "only-spaces", "internal-space",
        "open-angle", "open-quote", "empty-angle", "hash", "lf", "cr", "nul",
    ],
)
def test_invalid_header_reports_its_list_index(project, invalid):
    project.config["includes"] = ["First.h", "Second.h", invalid, "Fourth.h"]
    result = project.run(check=False)
    assert result.returncode != 0
    assert "includes[2]" in result.stdout + result.stderr
