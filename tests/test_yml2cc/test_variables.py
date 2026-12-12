"""检查 variables 的多行文本与列表写法生成一致的变量区。"""

import pytest


STATEMENTS = ["G4double halfSize = 5.0 * m;", "G4double fullSize = halfSize * 2;"]


def variables_block(project):
    text = project.cc.read_text(encoding="utf-8")
    start = text.index("// YML2CC BEGIN VARIABLES:")
    end = text.index("// YML2CC END VARIABLES:")
    return text[start:end]


def test_multiline_text_matches_list_output(project):
    project.config["variables"] = STATEMENTS
    project.config["world"]["parameters"] = "fullSize, fullSize, fullSize"
    project.run()
    expected = project.cc.read_bytes()

    project.config["variables"] = "\n".join(STATEMENTS) + "\n"
    project.cc.unlink()
    project.run()
    assert project.cc.read_bytes() == expected


def test_text_variables_keep_line_order(project):
    project.config["variables"] = "\n".join(STATEMENTS)
    project.config["world"]["parameters"] = "fullSize, fullSize, fullSize"
    project.run()
    block = variables_block(project)
    assert block.index(STATEMENTS[0]) < block.index(STATEMENTS[1])
    assert "fullSize, fullSize, fullSize" in project.cc.read_text(encoding="utf-8")


@pytest.mark.parametrize("invalid", [{"a": 1}, 42], ids=["mapping", "number"])
def test_variables_rejects_other_types(project, invalid):
    project.config["variables"] = invalid
    result = project.run(check=False)
    assert result.returncode != 0
    assert "variables" in (result.stdout + result.stderr).lower()


def test_text_variables_are_inserted_verbatim(project):
    body = "// sizes\nG4double halfSize = 5.0 * m;\n\nG4double fullSize = halfSize * 2;"
    project.config["variables"] = body
    project.config["world"]["parameters"] = "fullSize, fullSize, fullSize"
    project.run()
    assert body in variables_block(project)


def test_only_list_style_reports_missing_semicolons(project):
    project.config["variables"] = ["G4double halfSize = 5.0 * m"]
    result = project.run()
    assert "semicolon" in result.stdout + result.stderr

    project.config["variables"] = "G4double halfSize = 5.0 * m\n"
    result = project.run()
    assert "semicolon" not in result.stdout + result.stderr
