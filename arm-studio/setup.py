"""安裝時順便建置畫面。Node.js 由 nodejs-wheel-binaries 提供，使用者的電腦不用另外裝。"""

import os
import shutil
from pathlib import Path

from nodejs_wheel import executable, npm
from setuptools import setup
from setuptools.command.build_py import build_py

UI = Path(__file__).parent / "ui"
NODE_DIR = executable.ROOT_DIR if os.name == "nt" else os.path.join(executable.ROOT_DIR, "bin")


class BuildUi(build_py):
    def run(self):
        if not self.editable_mode:
            env = {
                **os.environ,
                "PATH": NODE_DIR + os.pathsep + os.environ.get("PATH", ""),
                "npm_config_registry": "https://registry.npmjs.org/",
            }
            had_modules = (UI / "node_modules").is_dir()
            for args in (["ci", "--ignore-scripts"], ["run", "build"]):
                if npm(args, cwd=UI, env=env) != 0:
                    raise SystemExit(f"`npm {' '.join(args)}` failed in {UI}")
            if not had_modules:  # 開發者自己裝的就留著
                shutil.rmtree(UI / "node_modules")
        super().run()


setup(cmdclass={"build_py": BuildUi})
