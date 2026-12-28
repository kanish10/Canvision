#!/usr/bin/env python3
"""Compare `cangen decode` with cantools, an independent DBC implementation.

usage: compare_cantools.py CANGEN_BINARY FRAMES_PER_MESSAGE FILE.dbc...

cangen's own `verify` compares two decoders by the same author. This closes
that gap: a shared misreading of the DBC format would show up here.
"""

import math
import random
import subprocess
import sys

import cantools


def parse(text: str) -> float:
    return {"inf": math.inf, "-inf": -math.inf, "NaN": math.nan}.get(text) or float(text)


def same(a: float, b: float) -> bool:
    if math.isnan(a) or math.isnan(b):
        return math.isnan(a) and math.isnan(b)
    return a == b or math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def main() -> int:
    binary, frames, paths = sys.argv[1], int(sys.argv[2]), sys.argv[3:]
    rng = random.Random(1)
    files = messages = values = 0
    unreadable, bad = [], []
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                db = cantools.database.load_string(f.read(), "dbc", strict=False)
        except Exception as error:
            unreadable.append(f"{path}: {type(error).__name__}")
            continue
        files += 1
        by_line = {}
        for m in db.messages:
            digits = 8 if m.is_extended_frame else 3
            for _ in range(frames):
                data = rng.randbytes(m.length)
                by_line[f"{m.frame_id:0{digits}X}#{data.hex()}"] = (m, data)
        run = subprocess.run(
            [binary, "decode", path],
            input="\n".join(by_line) + "\n",
            capture_output=True,
            text=True,
            check=True,
        )
        seen = set()
        for line in run.stdout.splitlines():
            frame, name, *fields = line.split(" ")
            if name == "unknown" or fields[:1] == ["wrong"]:
                continue
            message, data = by_line[frame]
            if message.name != name:
                continue  # duplicate IDs: the two tools may keep a different one
            ours = {k: parse(v) for k, v in (f.split("=") for f in fields)}
            try:
                theirs = message.decode(data, decode_choices=False)
            except Exception:
                # cantools rejects selector values that no signal uses.
                continue
            seen.add(name)
            values += len(theirs)
            if ours.keys() != theirs.keys():
                bad.append(f"{path} {name}: {ours.keys() ^ theirs.keys()}")
                continue
            bad += [
                f"{path} {name}.{k}: cangen {ours[k]}, cantools {v}, frame {frame}"
                for k, v in theirs.items()
                if not same(ours[k], float(v))
            ]
        messages += len(seen)
    for line in bad[:20] + unreadable:
        print(line)
    print(
        f"{files} file(s), {messages} messages, {values} values compared with "
        f"cantools {cantools.__version__}, {len(bad)} mismatch(es), "
        f"{len(unreadable)} file(s) cantools could not read"
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
