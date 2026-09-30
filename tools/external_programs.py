"""The only code in this project permitted to launch another program.

Everything else in the project — the application and every tool — runs in its own process. A lint
rule bans the process-launching APIs everywhere, and this module is the single declared exception
to it (``pyproject.toml``, ``[tool.ruff.lint.per-file-ignores]``), so that the full list of
programs the project can start is readable in one place and cannot grow without a change here.

It is build-time only and is not shipped: the packaging specification collects the application
package, and this file lives outside it.

Three programs are permitted, because for each of them there is no in-process alternative:

* **ruff**, the linter and formatter. It is a compiled binary with no Python interface.
* **Inno Setup's compiler**, which builds the installer. It is a native Windows program with no
  Python interface.
* **The built application itself**, for its self-check. The purpose of that step is to test the
  artefact that will be installed rather than the source tree, which by definition means running
  it.

Each is named by an absolute path resolved here, never by a name looked up on ``PATH``, and no
command passes through a shell, so no argument is ever interpreted as a command.
"""

from __future__ import annotations

import os
import subprocess
from enum import Enum
from pathlib import Path

#: Where Inno Setup's compiler is installed, in the order they are tried. A per-user install is
#: preferred, since that is what a developer without administrator rights will have.
_ISCC_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
)


class Program(Enum):
    """The programs this project may start. There are no others."""

    RUFF = "ruff"
    INNO_SETUP = "Inno Setup compiler"
    BUILT_APPLICATION = "built application"


class ProgramNotFoundError(RuntimeError):
    """A permitted program is not installed where it is expected."""


def locate(program: Program, *, built_application: Path | None = None) -> Path:
    """Return the absolute path of a permitted program.

    Args:
        program: Which program.
        built_application: The executable produced by the build. Required for, and only used
            with, :attr:`Program.BUILT_APPLICATION`.

    Returns:
        The path to execute.

    Raises:
        ProgramNotFoundError: If the program is not where it should be.
    """
    if program is Program.RUFF:
        # The linter ships its binary inside its Python package and exposes where it is, so the
        # binary that runs is the one pinned in the development environment.
        from ruff.__main__ import find_ruff_bin  # noqa: PLC0415  (deferred: dev dependency)

        path = Path(find_ruff_bin())
    elif program is Program.INNO_SETUP:
        found = next((candidate for candidate in _ISCC_CANDIDATES if candidate.is_file()), None)
        if found is None:
            message = "Inno Setup (ISCC.exe) is not installed"
            raise ProgramNotFoundError(message)
        path = found
    else:
        if built_application is None:
            message = "The built application's path must be given"
            raise ProgramNotFoundError(message)
        path = built_application

    if not path.is_file():
        message = f"The {program.value} was not found at {path}"
        raise ProgramNotFoundError(message)
    return path.resolve()


def run(
    program: Program,
    arguments: list[str],
    *,
    cwd: Path,
    built_application: Path | None = None,
) -> int:
    """Run a permitted program to completion and return its exit code.

    Output goes straight to this process's console, so a build log shows it in order.

    Args:
        program: Which program.
        arguments: Its arguments. Passed as a list with no shell, so none is interpreted as a
            command.
        cwd: Working directory.
        built_application: The executable produced by the build, when *program* is that.

    Returns:
        The program's exit code.

    Raises:
        ProgramNotFoundError: If the program is not where it should be.
    """
    executable = locate(program, built_application=built_application)
    # An absolute path from the allow-list above, and an argument list with no shell.
    completed = subprocess.run([str(executable), *arguments], cwd=str(cwd), check=False)
    return completed.returncode
