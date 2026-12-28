#!/usr/bin/env python3
"""Plant bugs in the code generator and confirm that `cangen verify` fails.

A comparison that always passes proves nothing, so this checks the checker.
Works on a temporary copy of the crate.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile

CRATE = pathlib.Path(__file__).resolve().parent.parent
MUTANTS = [
    ("big-endian first byte", "layout.rs", "left.min(bit + 1)", "left.min(bit.max(1))"),
    ("little-endian byte order", "layout.rs", "value_shift: signal.width - left,", "value_shift: left - width,"),
    ("big-endian shift", "layout.rs", "shift: bit + 1 - width,", "shift: 0,"),
    ("sign bit position", "cgen.rs", "1u64 << (signal.width - 1)", "1u64 << signal.width"),
    ("missing mask", "cgen.rs", "segment.shift + segment.width < 8", "segment.width < 7"),
    ("multiplexed pack overwrites", "cgen.rs", "(uint8_t)(d[{index}] | {value})", "(uint8_t)({value})"),
    ("32-bit math on wide signals", "cgen.rs", "if signal.width > 32 {\n        (\"uint64_t\"", "if signal.width > 64 {\n        (\"uint64_t\""),
    ("wrong multiplexer case", "cgen.rs", "case {case}u:", "case {case}u + 1u:"),
]


def verify(crate: pathlib.Path) -> bool:
    command = ["cargo", "run", "-q", "--release", "--", "verify", "tests/data/tricky.dbc", "--frames", "500"]
    return subprocess.run(command, cwd=crate, capture_output=True).returncode == 0


def main() -> int:
    survivors = 0
    with tempfile.TemporaryDirectory() as tmp:
        crate = pathlib.Path(tmp) / "cangen"
        shutil.copytree(CRATE, crate, ignore=shutil.ignore_patterns("target"))
        if not verify(crate):
            print("verify fails without any planted bug")
            return 1
        for name, file, old, new in MUTANTS:
            path = crate / "src" / file
            source = path.read_text()
            if source.count(old) != 1:
                print(f"cannot plant '{name}': the code has changed")
                return 1
            path.write_text(source.replace(old, new))
            caught = not verify(crate)
            path.write_text(source)
            survivors += not caught
            print(f"{'caught' if caught else 'MISSED'}  {name}")
    print(f"{len(MUTANTS) - survivors} of {len(MUTANTS)} planted bugs caught")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
