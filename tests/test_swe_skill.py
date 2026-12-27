"""Runs the three skill scripts against a small throwaway git repository."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/swe/scripts"
SOURCE = """\
class PriceError(ValueError):
    pass


def apply_discount(price, percent):
    if percent > 100:
        raise PriceError("percent is too high")
    return price - price * percent
"""
TEST = """\
from shop.pricing import apply_discount


def test_discount():
    assert apply_discount(200, 10) == 180
"""


@pytest.fixture
def repo(tmp_path):
    files = {
        "shop/__init__.py": "",
        "shop/pricing.py": SOURCE,
        "shop/cart.py": "def total(items):\n    return sum(items)\n",
        "tests/test_pricing.py": TEST,
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "start"], check=True)
    return tmp_path


def run(repo, script, **args):
    command = [sys.executable, str(SCRIPTS / script)]
    for key, value in args.items():
        command += [f"--{key}", value]
    path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"
    env = {
        **os.environ,
        "SWE_WORKSPACE": str(repo),
        "PATH": path,
        "PYTHONPATH": str(repo),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return subprocess.run(command, env=env, capture_output=True, text=True).stdout


def test_locate_ranks_the_defining_file_first(repo):
    out = run(repo, "locate.py", query="`apply_discount` returns a negative price")
    ranked = out.split("Most likely source files:")[1].split()
    assert ranked[0] == "shop/pricing.py"
    assert "tests/test_pricing.py" in out.split("Related test files")[1]


def test_edit_ignores_indentation(repo):
    out = run(
        repo,
        "edit.py",
        path="shop/pricing.py",
        old="return price - price * percent",
        new="return price - price * percent / 100",
    )
    assert out.startswith("EDIT OK")
    out = run(
        repo,
        "edit.py",
        path="shop/pricing.py",
        old="if percent > 100:\n    raise PriceError(\"percent is too high\")",
        new="if percent > 100:\n    raise PriceError(\"percent must be at most 100\")",
    )
    assert "ignoring indentation" in out
    assert "        raise PriceError(\"percent must" in (repo / "shop/pricing.py").read_text()


@pytest.mark.parametrize(
    "path, old, new, reason",
    [
        ("shop/pricing.py", "percent", "pct", "appears"),
        ("shop/pricing.py", "    pass", "    pass)", "SyntaxError"),
        ("shop/pricing.py", "return nothing", "x", "not found"),
        ("tests/test_pricing.py", "180", "181", "test file"),
        ("shop/missing.py", "a", "b", "does not exist"),
    ],
)
def test_edit_refuses_unsafe_changes(repo, path, old, new, reason):
    out = run(repo, "edit.py", path=path, old=old, new=new)
    assert out.startswith("EDIT FAILED") and reason in out
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True
    )
    assert status.stdout == ""


def test_check_runs_related_tests(repo):
    assert run(repo, "check.py").startswith("CHECK FAIL: no changes yet")
    source = repo / "shop/pricing.py"
    source.write_text(SOURCE.replace("raise PriceError", "raise  PriceError"))
    assert "tests failed" in run(repo, "check.py")
    source.write_text(SOURCE.replace("* percent", "* percent / 100"))
    assert run(repo, "check.py").startswith("CHECK OK")


def test_check_flags_edited_tests(repo):
    (repo / "tests/test_pricing.py").write_text(TEST.replace("180", "-1800"))
    out = run(repo, "check.py")
    assert out.startswith("CHECK FAIL") and "test files edited" in out
