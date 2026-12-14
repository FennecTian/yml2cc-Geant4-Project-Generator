"""通过真实命令行检查生成的 Geant4 工程、几何与模型文件。"""

import re
import subprocess

import pytest


def cpp_statements(path):
    """消除生成代码中行末说明和换行带来的差异，保留参数与顺序。"""
    text = path.read_text(encoding="utf-8")
    return " ".join(re.sub(r"//[^\n]*", "", text).split())


def test_full_project_scaffold(project):
    project.run()

    required = {
        "CMakeLists.txt", "main.cc", "build_and_run.sh",
        "init_vis.mac", "vis.mac", "gui.mac",
        "src/DetectorConstruction.cc", "src/ActionInitialization.cc",
        "src/PrimaryGeneratorAction.cc", "include/DetectorConstruction.hh",
        "include/ActionInitialization.hh", "include/PrimaryGeneratorAction.hh",
    }
    assert required <= {str(f.relative_to(project.root)) for f in project.root.rglob("*")
                        if f.is_file() and f.stat().st_size > 0}

    name = project.config["projectname"]
    namespace = project.config["namespace"]
    cmake = (project.root / "CMakeLists.txt").read_text(encoding="utf-8")
    assert f"project({name})" in cmake
    assert f"add_executable({name} main.cc" in cmake
    assert f"target_link_libraries({name} " in cmake
    main = cpp_statements(project.root / "main.cc")
    assert f"new {namespace}::DetectorConstruction()" in main
    assert f"new {namespace}::ActionInitialization()" in main
    assert "new FTFP_BERT" in main
    assert f"namespace {namespace}" in cpp_statements(project.cc)

    # 直接执行 --help 同时检查权限和入口，不会编译或启动可视化。
    help_text = subprocess.run(
        [project.root / "build_and_run.sh", "--help"], cwd=project.cwd,
        capture_output=True, text=True, check=True, timeout=5,
    ).stdout
    assert "--reconstruction" in help_text and "--clear" in help_text


def test_nested_placements_materials_and_colours(project):
    crystal = {
        "material": {
            "name": "Crystal", "density": "2.64*g/cm3",
            "components": [{"element": "Li", "fraction": 1}, {"element": "F", "fraction": 1}],
        },
        "shape": "G4Orb", "parameters": "3*mm", "color": "White",
    }
    holder = {
        "material": "G4_WATER", "shape": "G4Tubs",
        "parameters": "0, 1*cm, 2*cm, 0, 360*deg",
        "position": ["4*cm", "3*cm", "2*cm"],
        "rotation": [{"z": "40*deg"}, {"x": "15*deg"}],
        "color": [0.2, 0.4, 0.8, 0.5], "subvolumes": {"crystal": crystal},
    }
    project.config["world"]["subvolumes"] = {"holder": holder}
    project.run()
    code = cpp_statements(project.cc)

    assert 'FindOrBuildMaterial("G4_WATER")' in code
    assert 'new G4Material("Crystal", 2.64*g/cm3, 2)' in code
    for element in ("Li", "F"):
        assert f'crystalMat->AddElement(nist->FindOrBuildElement("{element}", isotopes), 1)' in code
    assert 'new G4Tubs("holder", 0, 1*cm, 2*cm, 0, 360*deg)' in code
    assert 'new G4LogicalVolume(crystalSV, crystalMat, "crystalLV")' in code
    assert (code.index("yml2cc_holder_rotation_single.rotateZ(40*deg)")
            < code.index("yml2cc_holder_rotation_single.rotateX(15*deg)"))
    assert ('new G4PVPlacement( G4Transform3D(yml2cc_holder_rotation_single.inverse(), '
            'G4ThreeVector(4*cm, 3*cm, 2*cm)), holderLV, "holderPV", worldLV,') in code
    assert ('new G4PVPlacement( G4Transform3D(G4RotationMatrix(), G4ThreeVector(0, 0, 0)), '
            'crystalLV, "crystalPV", holderLV,') in code
    assert 'worldLV, "worldPV", nullptr,' in code
    assert "return worldPV;" in code
    assert "holderLV->SetVisAttributes(G4VisAttributes(G4Color(0.2, 0.4, 0.8, 0.5)))" in code
    assert "crystalLV->SetVisAttributes(G4VisAttributes(G4Color::White()))" in code


@pytest.mark.parametrize(("operation", "solid"), [
    ("union", "G4UnionSolid"),
    ("intersection", "G4IntersectionSolid"),
    ("subtraction", "G4SubtractionSolid"),
])
def test_boolean_solids_use_both_operands_and_transform(project, operation, solid):
    project.config["world"]["subvolumes"] = {"result": {
        "material": "G4_WATER", "shape": operation,
        "subshape1": {"name": "box", "shape": "G4Box", "parameters": "1*cm, 2*cm, 3*cm"},
        "subshape2": {"name": "orb", "shape": "G4Orb", "parameters": "4*mm"},
        "shape2position": ["2*mm", 0, 0], "shape2rotation": [{"y": "30*deg"}],
    }}
    project.run()
    code = cpp_statements(project.cc)

    assert f'#include "{solid}.hh"' in code
    assert 'new G4Box("box", 1*cm, 2*cm, 3*cm)' in code
    assert 'new G4Orb("orb", 4*mm)' in code
    assert "orbRotation.rotateY(30*deg)" in code
    assert "orbPosition = G4ThreeVector(2*mm, 0, 0)" in code
    assert (f'new {solid}("result", boxSV, orbSV, '
            'G4Transform3D(orbRotation.inverse(), orbPosition))') in code


@pytest.mark.parametrize("path_style", ["dot-relative", "absolute", "relative"])
def test_stl_resolves_against_yaml_and_reaches_project(project, path_style):
    # 从另一个目录启动生成器，区分相对 YAML 的路径和相对进程的路径。
    mesh = project.cwd / "models" / "sample.stl"
    mesh.parent.mkdir()
    face = (b"facet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\n"
            b"vertex 0 1 0\nendloop\nendfacet\n")
    original = b"solid m\xff\n" + face + b"endsolid m\xff\n"
    mesh.write_bytes(original)
    paths = {"dot-relative": "./models/sample.stl", "absolute": str(mesh),
             "relative": "models/sample.stl"}
    project.config["world"]["subvolumes"] = {"mesh": {
        "material": "G4_WATER", "shape": "STL", "file": paths[path_style],
        "scale": 2, "offset": [3, 2, 1],
    }}
    launch_dir = project.cwd / "launch"
    launch_dir.mkdir()
    result = project.run(cwd=launch_dir)

    copied = project.root / mesh.name
    assert copied.is_file(), f"{paths[path_style]} was not copied:\n{result.stdout}"
    sanitized = copied.read_bytes()
    assert sanitized.isascii() and face in sanitized
    assert mesh.read_bytes() == original
    assert (project.root / "include" / "CADMesh.hh").is_file()
    code = cpp_statements(project.cc)
    assert 'CADMesh::TessellatedMesh::FromSTL("./sample.stl")' in code
    assert "meshModel->SetScale(2)" in code
    assert "meshModel->SetOffset(3, 2, 1)" in code
    assert "meshModel->GetSolid()" in code
    cmake = (project.root / "CMakeLists.txt").read_text(encoding="utf-8")
    assert re.search(r"(?ms)^set\(SCRIPTS\b[^)]*?^\s*sample\.stl\s*$", cmake)
