"""Run the unit tests in groups, side by side: `make test`.

Most of their time is waiting for servers. Each group gets ports of its own through TEST_PORTS_FROM
(tests/unit/conftest.py), so no group, and no e2e run next to them, takes another's port. They are
separate processes, not threads or pytest-xdist: a second thread lets through the Ctrl-C that
`kankan` holds back, and tests that send one then fail.
"""

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIT = ROOT / "tests" / "unit"
# The slow files, spread so that the groups take about as long. All others run together.
SLOW = (
    ("many_agents",),
    ("project_settings",),
    ("previews", "logs"),
    ("status",),
    ("cleanup", "processes"),
)


def groups() -> list[list[Path]]:
    slow = [[UNIT / f"test_{name}.py" for name in names] for names in SLOW]
    listed = {path for group in slow for path in group}
    return [*slow, [path for path in sorted(UNIT.glob("test_*.py")) if path not in listed]]


def main() -> int:
    # A shell's background job ignores Ctrl-C, and the tests would inherit that.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    runs = []
    for number, group in enumerate(groups()):
        output = tempfile.TemporaryFile()  # noqa: SIM115 - read when its group has ended
        process = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *map(str, group)],
            cwd=ROOT,
            env=os.environ | {"TEST_PORTS_FROM": str(3200 + 100 * number)},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        runs.append((group, process, output))
    failed = False
    for group, process, output in runs:
        code = process.wait()
        output.seek(0)
        text = output.read().decode(errors="replace").rstrip()
        failed |= code != 0
        names = ", ".join(path.stem.removeprefix("test_") for path in group)
        print(f"{names}: {text.splitlines()[-1]}" if code == 0 else f"{names}: FAILED\n{text}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
