"""Verify the entry point does not load optional audio metadata at import time."""

import builtins
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

original_import = builtins.__import__


def block_tinytag(name, *args, **kwargs):
    if name == "tinytag" or name.startswith("tinytag."):
        raise ModuleNotFoundError("Simulated missing tinytag")
    return original_import(name, *args, **kwargs)


builtins.__import__ = block_tinytag
try:
    import main
finally:
    builtins.__import__ = original_import

print("PASS: main imports without audio metadata installed")
