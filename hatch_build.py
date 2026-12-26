"""Builds the interface when the package is built from the source code.

This makes `uv tool install git+https://...` work. It needs Node.js 22.22 or newer.
"""

import shutil
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class BuildInterface(BuildHookInterface):
    def initialize(self, version, build_data):
        web = Path(self.root) / "web"
        # `uv sync` needs no interface, and the Docker build has made it before.
        if version == "editable" or not (web / "package.json").exists():
            return
        npm = shutil.which("npm")
        if npm is None:
            raise RuntimeError("Node.js 22.22 or newer is needed to build the interface.")
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=web, check=True)
        subprocess.run([npm, "run", "build"], cwd=web, check=True)
