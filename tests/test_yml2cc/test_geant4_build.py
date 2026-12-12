"""Compile both outputs using actual Geant4 and project-local C++ headers."""
import os
import subprocess

import pytest


@pytest.mark.skipif(os.environ.get("YML2CC_TEST_GEANT4") != "1",
                    reason="set YML2CC_TEST_GEANT4=1 to build with Geant4 and CMake")
def test_build_with_header_constants_before_and_after_update(project):
    include = project.root / "include" / "geometry"
    include.mkdir(parents=True)
    (include / "Dimensions.hpp").write_text(
        "#pragma once\nnamespace Dimensions { constexpr double x = 100.; }\n",
        encoding="utf-8",
    )
    project.config["includes"] = ["geometry/Dimensions.hpp", "<array>"]
    project.config["world"]["parameters"] = "Dimensions::x, std::array<double, 1>{200.}[0], 300."
    project.run()

    build = project.cwd / "build"

    def cmake(*args):
        result = subprocess.run(["cmake", *args], capture_output=True, text=True, timeout=180)
        assert result.returncode == 0, result.stdout + result.stderr

    cmake("-S", project.root, "-B", build)
    cmake("--build", build, "--target", "demo", "--parallel", "2")

    (include / "Height.h").write_text(
        "#pragma once\nnamespace Dimensions { constexpr double y = 250.; }\n",
        encoding="utf-8",
    )
    project.config["includes"].append("geometry/Height.h")
    project.config["world"]["parameters"] = "Dimensions::x, Dimensions::y, 300."
    project.run("--construction-only")
    assert "Dimensions::y" in project.cc.read_text(encoding="utf-8")
    cmake("--build", build, "--target", "demo", "--parallel", "2")
