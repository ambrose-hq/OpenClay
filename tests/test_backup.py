"""The nightly backup, run with a stand-in for pg_dump."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "backup.sh"


@pytest.mark.parametrize("mode", ["once", "loop"])
@pytest.mark.parametrize("works", [True, False])
def test_a_failed_backup_never_replaces_a_good_one(tmp_path, mode, works):
    bin, backups = tmp_path / "bin", tmp_path / "backups"
    bin.mkdir()
    backups.mkdir()
    old = backups / "openclay-20200101T000000Z.dump"
    old.write_text("good")
    os.utime(old, (0, 0))
    # Like the real one, the stand-in creates its file before it can fail.
    fake = {
        "pg_dump": f'for a; do case $a in --file=*) echo data > "${{a#--file=}}";; esac; done; exit {int(not works)}',
        "sleep": f'echo "$1" > "{tmp_path}/slept"; kill $PPID',
    }
    for name, body in fake.items():
        (bin / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin / name).chmod(0o755)
    result = subprocess.run(
        ["sh", str(SCRIPT), mode],
        env={"PATH": f"{bin}:{os.environ['PATH']}", "BACKUP_DIR": str(backups)},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert ("backup written" in result.stdout) is works
    assert ("backup failed" in result.stderr) is not works
    assert old.exists() is not works
    assert len(list(backups.iterdir())) == 1
    if mode == "once":
        assert (result.returncode == 0) is works
    else:
        assert (tmp_path / "slept").read_text().strip() == ("86400" if works else "600")
