"""The server's own updates, run with a real repository and stand-ins for Docker and GitHub."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "deploy" / "update.sh"

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


class Server:
    def __init__(self, tmp):
        self.main, self.live, self.bin, self.log = (tmp / name for name in ("main", "live", "bin", "log"))
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(tmp),
            **{f"GIT_{who}_{what}": "test@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
        }
        self.bin.mkdir()
        self.git(tmp, "init", "-q", "-b", "main", str(self.main))
        (self.main / "deploy").mkdir()
        shutil.copy(SCRIPT, self.main / "deploy")
        self.first = self.push("first")
        self.git(tmp, "clone", "-q", str(self.main), str(self.live))
        self.passed(self.first)
        self.docker("")

    def git(self, folder, *args):
        done = subprocess.run(["git", *args], cwd=folder, env=self.env, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def push(self, text):
        (self.main / "version").write_text(text)
        self.git(self.main, "add", "-A")
        self.git(self.main, "commit", "-q", "-m", text)
        return self.git(self.main, "rev-parse", "HEAD")

    def stand_in(self, name, body):
        (self.bin / name).write_text(f"#!/bin/sh\n{body}\n")
        (self.bin / name).chmod(0o755)

    def passed(self, commit):
        self.stand_in("curl", f"echo '{json.dumps({'workflow_runs': [{'head_sha': commit}] if commit else []})}'")

    def docker(self, broken):
        """Log every call with the version it ran on. `broken` is a shell test for calls that fail."""
        schema = 'case "$*" in *"alembic current") echo "0040 (head)";; esac'
        self.stand_in("docker", f'echo "$(cat version): $*" >> "{self.log}"\n{schema}\n{broken}\nexit 0')

    def update(self):
        """Run once: the exit code, the version now in place and the Docker calls."""
        self.log.write_text("")
        code = subprocess.run(["sh", "deploy/update.sh"], cwd=self.live, env=self.env, capture_output=True).returncode
        calls = [line.replace(COMPOSE, "") for line in self.log.read_text().splitlines()]
        return code, self.git(self.live, "rev-parse", "HEAD"), calls


COMPOSE = "compose -f docker-compose.yml -f deploy/compose.prod.yml --env-file deploy/.env "
SCHEMA = "exec -T api alembic current"
BACKUP = "exec -T backup sh /backup.sh once"
UNDO = ["stop api worker", BACKUP, "run --rm -T --no-deps api alembic downgrade 0040"]
START = ["up -d --wait --wait-timeout 300", "restart caddy backup"]


def test_a_tested_commit_goes_live_after_a_backup(server):
    second = server.push("second")
    server.passed(second)
    code, live, calls = server.update()
    assert (code, live) == (0, second)
    steps = ["build", BACKUP, *START]
    assert calls[:5] == [f"first: {SCHEMA}", *(f"second: {step}" for step in steps)]
    assert server.update() == (0, second, [])


def test_nothing_happens_until_tests_pass(server):
    second = server.push("second")
    server.passed(None)
    assert server.update() == (0, server.first, [])
    server.passed(server.first)
    assert server.update() == (0, server.first, [])
    # Tests passed for the second commit while a third is still being tested.
    server.push("third")
    server.passed(second)
    assert server.update()[:2] == (0, second)


def test_it_never_goes_back_to_an_older_commit(server):
    second = server.push("second")
    server.passed(second)
    server.update()
    server.push("third")
    server.passed(server.first)
    assert server.update() == (0, second, [])


@pytest.mark.parametrize("step", ["build", "backup.sh", "up -d"])
def test_a_bad_commit_is_undone_and_tried_only_once(server, step):
    second = server.push("second")
    server.passed(second)
    server.docker(f'case "$(cat version) $*" in second*"{step}"*) exit 1;; esac')
    code, live, calls = server.update()
    assert (code, live) == (1, server.first)
    assert calls[-3:] == [f"first: {call}" for call in ["build", *START]]
    # A failed build or backup must leave the running version alone.
    assert any(call.startswith("second: up") for call in calls) is (step == "up -d")
    # The database only changes when the new version starts, so undo it only then.
    undone = [f"second: {call}" for call in UNDO]
    assert (calls[-6:-3] == undone) is (step == "up -d")
    assert any("downgrade" in call for call in calls) is (step == "up -d")
    assert server.update() == (0, server.first, [])

    third = server.push("third")
    server.passed(third)
    assert server.update()[:2] == (0, third)


@pytest.mark.parametrize("step", ["build", "up -d"])
def test_an_update_that_was_cut_off_is_tried_again(server, step):
    second = server.push("second")
    server.passed(second)
    cut_off = 'kill -9 $PPID; sleep 0.2'  # As when the server restarts.
    server.docker(f'case "$(cat version) $*" in second*"{step}"*) {cut_off};; esac')
    assert server.update()[0] != 0
    server.docker("")
    code, live, calls = server.update()
    assert (code, live) == (0, second) and f"second: {START[0]}" in calls
    assert server.update() == (0, second, [])


def test_going_back_does_not_wait_for_a_good_copy(server):
    second = server.push("second")
    server.passed(second)
    server.docker(
        'case "$(cat version) $*" in second*"up -d"*) touch late; exit 1;; esac\n'
        'case "$*" in *backup.sh*) [ ! -e late ] || exit 1;; esac'
    )
    code, live, calls = server.update()
    assert (code, live) == (1, server.first)
    assert [f"second: {call}" for call in UNDO] == calls[-6:-3]


def test_going_back_is_finished_after_a_cut_off(server):
    second = server.push("second")
    server.passed(second)
    broken = 'case "$(cat version) $*" in second*"up -d"*) exit 1;; esac\n'
    server.docker(broken + 'case "$(cat version) $*" in first*build*) kill -9 $PPID; sleep 0.2;; esac')
    assert server.update()[0] != 0
    server.docker(broken)
    code, live, calls = server.update()
    assert (code, live) == (0, server.first)
    assert calls[-3:] == [f"first: {call}" for call in ["build", *START]]
    assert server.update() == (0, server.first, [])
