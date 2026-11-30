"""Verify config.txt is found beside main.py when the working directory differs."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main

original_cwd = Path.cwd()
original_script = main.__file__
with tempfile.TemporaryDirectory() as directory:
    try:
        root = Path(directory)
        app_dir = root / "app"
        work_dir = root / "work"
        app_dir.mkdir()
        work_dir.mkdir()
        (app_dir / "config.txt").write_text("DISCORD_BOT_TOKEN=placeholder", encoding="utf-8")
        main.__file__ = str(app_dir / "main.py")
        os.chdir(work_dir)

        resolved = main.resolve_config_path(Path("config.txt"))
        if resolved != app_dir / "config.txt":
            raise AssertionError(f"Expected config beside main.py, got {resolved}")
    finally:
        os.chdir(original_cwd)
        main.__file__ = original_script

print("PASS: config.txt resolves beside main.py from a different working directory")
