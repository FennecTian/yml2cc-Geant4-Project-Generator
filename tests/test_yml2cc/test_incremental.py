"""CLI regressions for updating a DetectorConstruction.cc that contains hand edits."""

import re
import runpy
from pathlib import Path

import pytest


OLD_BODY = "    return nullptr; // previous geometry\n"
SIGNATURE = "G4VPhysicalVolume* DetectorConstruction::Construct() {\n"
FOOTER = "// Outside Construct(): keep this comment and helper.\nint calibrationRun() { return 17; }\n"


def write_old_source(project, preamble="", before_construct=""):
    """Install an existing translation unit with a known Construct() boundary."""
    project.cc.parent.mkdir(parents=True, exist_ok=True)
    project.cc.write_text(
        '#include "DetectorConstruction.hh"\n'
        + preamble + "\nnamespace Demo {\n"
        + before_construct + SIGNATURE + OLD_BODY + "}\n"
        + FOOTER + "} // namespace Demo\n",
        encoding="utf-8",
    )


def test_update_preserves_manual_includes_and_replaces_only_geometry(project):
    manual = (
        '// Manually maintained dependencies\n'
        '#  include  "geometry/config.v2.h"   // keep relative path and comment\n'
        '#include <CLHEP/Vector/ThreeVector.h>\n'
        '#include "Calibration.hpp" /* used by a hand-written helper */\n'
    )
    write_old_source(project, preamble=manual)
    project.config["includes"] = [
        "geometry/config.v2.h", "<CLHEP/Vector/ThreeVector.h>", "G4TwoVector",
        "G4TwoVector.hh", "<array>",
    ]
    project.config["world"]["parameters"] = "11*mm, 22*mm, 33*mm"

    project.run("--construction-only")
    updated = project.cc.read_text(encoding="utf-8")
    headers, body = updated.split(SIGNATURE)
    assert manual in headers
    for token in ['"geometry/config.v2.h"', '<CLHEP/Vector/ThreeVector.h>',
                  '"Calibration.hpp"', '"G4TwoVector.hh"', '<array>']:
        assert headers.count(token) == 1, f"expected exactly one include of {token}"
    assert '#include "G4Box.hh"' in headers  # automatically required by the new world
    assert OLD_BODY not in body
    assert "11*mm, 22*mm, 33*mm" in body
    assert FOOTER + "} // namespace Demo\n" in body


@pytest.mark.parametrize(
    "manual",
    [
        pytest.param(
            "#if defined(ENABLE_A)\n#ifndef DISABLE_B\n"
            '#include "Options.hpp"\n#endif\n#else\n// alternate configuration\n#endif\n',
            id="nested-conditional",
        ),
        pytest.param(
            '#ifdef ENABLE_B\n#include "Options.hpp"\nconstexpr int option = 1;\n#endif\n',
            id="conditional-with-declaration",
        ),
        pytest.param('/* Disabled includes:\n#include "Options.hpp"\n*/\n', id="block-comment"),
        pytest.param(
            '// Manually disabled \\\n#include "Options.hpp"\n',
            id="line-spliced-comment",
        ),
        pytest.param(
            '#define LABEL(include) \\\n    #include "Options.hpp"\n',
            id="macro-continuation",
        ),
    ],
)
def test_update_adds_an_unconditional_include_outside_the_manual_block(project, manual):
    write_old_source(project, preamble=manual)
    project.config["includes"] = ["Options.hpp"]
    project.run("-c")
    prefix = project.cc.read_text(encoding="utf-8").split("namespace Demo {")[0]
    assert manual in prefix, "manual block was moved apart or rewritten"
    # The second directive must be outside all the guards/comments/continuations above.
    remaining = prefix.replace(manual, "", 1)
    assert remaining.splitlines().count('#include "Options.hpp"') == 1


def test_removal_from_yaml_is_nondestructive_and_second_update_is_idempotent(project):
    project.config["includes"] = ["LegacyParameters.hpp", "<vector>"]
    project.run()
    manual_header = project.root / "include" / "LegacyParameters.hpp"
    manual_header.write_text("constexpr int calibration = 17;\n", encoding="utf-8")
    # Both files are generated in full mode and commonly edited afterwards.
    for name, comment in [("main.cc", b"// custom startup\n"), ("vis.mac", b"# custom view\n")]:
        with (project.root / name).open("ab") as stream:
            stream.write(comment)
    protected = {
        path: path.read_bytes()
        for path in (manual_header, project.root / "main.cc", project.root / "vis.mac")
    }

    project.config["includes"] = ["<vector>", "NewParameters.hpp"]
    project.run("-c")
    first = project.cc.read_bytes()
    project.run("-c")
    assert project.cc.read_bytes() == first
    for path, expected in protected.items():
        assert path.read_bytes() == expected, f"{path.name} was changed by -c"
    for token in (b'"LegacyParameters.hpp"', b'<vector>', b'"NewParameters.hpp"'):
        assert first.splitlines().count(b"#include " + token) == 1


def test_existing_line_spliced_include_is_not_duplicated(project):
    # C++ line splicing makes this a single unconditional #include directive.
    original = '#include \\\n    "Options.hpp" // manual formatting\n'
    write_old_source(project, preamble=original)
    project.config["includes"] = ["Options.hpp"]
    project.run("-c")
    preamble = project.cc.read_text(encoding="utf-8").split("namespace Demo {")[0]
    assert original in preamble
    assert preamble.count('"Options.hpp"') == 1


def test_update_selects_construct_even_if_construct_sd_and_field_comes_first(project):
    project.run()
    # Model a valid hand-edited Geant4 class that overrides both callbacks.
    header = project.root / "include" / "DetectorConstruction.hh"
    text, matches = re.subn(
        r"(\bConstruct\s*\(\s*\)\s*override\s*;)",
        r"\1\n        void ConstructSDandField() override;", header.read_text(encoding="utf-8"),
    )
    assert matches == 1
    header.write_text(text, encoding="utf-8")
    callback = "void DetectorConstruction::ConstructSDandField() {\n    // Custom readout.\n}\n"
    write_old_source(project, before_construct=callback)

    project.run("-c")
    updated = project.cc.read_text(encoding="utf-8")
    assert callback in updated, "the independent sensitive-detector callback was overwritten"
    assert OLD_BODY not in updated
    assert "return worldPV;" in updated.split(SIGNATURE)[1]


def test_renew_construct_code_accepts_the_legacy_set_of_header_names():
    generator = Path(__file__).resolve().parents[2] / "yml2cc.py"
    renew = runpy.run_path(str(generator))["renew_construct_code"]
    original = '#include "G4Box.hh" // hand edited\n' + SIGNATURE + OLD_BODY + "}\n"
    body = "    return worldPV;\n"
    updated = renew(original, {"G4Box", "G4Tubs"}, body)
    assert updated.count('"G4Box.hh"') == 1
    assert '#include "G4Box.hh" // hand edited\n' in updated
    assert updated.splitlines().count('#include "G4Tubs.hh"') == 1
    assert OLD_BODY not in updated
    assert body in updated.split(SIGNATURE)[1]
