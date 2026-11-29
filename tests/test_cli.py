"""Tests for the minimal CodeLens-Local CLI entrypoint."""

from __future__ import annotations

import subprocess
import sys

import pytest

from codelens import __version__
from codelens.cli import main


def test_cli_no_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    """Running with no arguments prints help and exits cleanly."""
    exit_code = main([])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "CodeLens-Local" in captured.out
    assert "--version" in captured.out


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Running with --version prints the package version and exits with 0."""
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


def test_codelens_executable_help() -> None:
    """The installed `codelens` console script responds to --help."""
    result = subprocess.run(
        ["codelens", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "codelens" in result.stdout
    assert "--version" in result.stdout


def test_python_module_entrypoint() -> None:
    """Running `python -m codelens.cli --version` works as expected."""
    result = subprocess.run(
        [sys.executable, "-m", "codelens.cli", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert __version__ in result.stdout
