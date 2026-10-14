"""The Python import paths both shadow databases are analysed under (``[project]``).

Kept apart from ``test_database.py`` because that module is past the file-level function
count already; the harness is the same one.
"""

from __future__ import annotations

from test_database import Harness, harness  # noqa: F401 - the fixture is used by name

from scitools_hook.config.defaults import default_settings
from scitools_hook.understand.und_cli import ALL


def test_changed_python_import_paths_rebuild_both_databases(harness: Harness) -> None:  # noqa: F811 - the fixture, by name
    """An import path decides which entity every Python reference lands on, and an
    incremental ``analyze`` re-reads only the changed files, so the databases analysed under
    other paths are discarded and the next pass is a full one under the new ones."""
    harness.ensure()
    assert _import_paths_written(harness) == []

    resolved = default_settings()
    resolved.project.python_import_paths = ["src", "packages/kernel"]
    moved = harness.restart(settings=resolved)
    moved.ensure()

    assert moved.last("analyze").arguments["selection"] == ALL
    assert _import_paths_written(moved) == [
        [str(harness.paths.after_tree / "src"), str(harness.paths.after_tree / "packages/kernel")]
    ]
    assert moved.state().python_import_paths == ["src", "packages/kernel"]

    again = moved.restart(settings=resolved)
    again.ensure()
    assert again.last("analyze").arguments["selection"] != ALL


def _import_paths_written(harness: Harness) -> list[list[str]]:  # noqa: F811
    """Every ``settings -PythonImportPaths`` the stub saw, as the path lists it was given."""
    return [
        call.arguments["argv"][2:]
        for call in harness.calls("run")
        if call.arguments["argv"][:2] == ["settings", "-PythonImportPaths"]
    ]
