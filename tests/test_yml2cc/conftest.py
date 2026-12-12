"""Run the actual generator against a fresh YAML and output tree for each test."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


GENERATOR = Path(__file__).resolve().parents[2] / "yml2cc.py"


@pytest.fixture
def run_cli(tmp_path):
    def invoke(*args, cwd=None, check=True, seed=None):
        env = os.environ.copy()
        if seed is not None:
            env["PYTHONHASHSEED"] = str(seed)
        result = subprocess.run(
            [sys.executable, str(GENERATOR), *args],
            cwd=tmp_path if cwd is None else cwd,
            env=env, capture_output=True, text=True, timeout=30,
        )
        if check:
            assert result.returncode == 0, result.stdout + result.stderr
        return result

    return invoke


class Project:
    def __init__(self, cwd, run_cli):
        self.cwd = cwd
        self._run_cli = run_cli
        self.config = {
            "namespace": "Demo",
            "projectname": "demo",
            "world": {"material": "G4_AIR", "shape": "G4Box", "parameters": "1*m, 2*m, 3*m"},
        }

    @property
    def root(self):
        return self.cwd / (self.config["projectname"] or "TestProject")

    @property
    def cc(self):
        return self.root / "src" / "DetectorConstruction.cc"

    def run(self, *args, check=True, seed=None, cwd=None):
        path = self.cwd / "construct.yml"
        path.write_text(yaml.safe_dump(self.config, sort_keys=False), encoding="utf-8")
        return self._run_cli("-f", str(path), *args, check=check, seed=seed, cwd=cwd)


@pytest.fixture
def project(tmp_path, run_cli):
    return Project(tmp_path, run_cli)
