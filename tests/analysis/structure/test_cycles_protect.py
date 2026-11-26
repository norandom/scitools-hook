"""Protection tests for ``analysis/structure/cycles.py``, written from planted faults.

They are lesscode's brownfield test stage (spec ``protect-cycles``): each one is shown failing on
a planted fault and passing on the code as it is, before the file is reduced.
"""

from __future__ import annotations

from scitools_hook.analysis.structure.cycles import find_new_cycles
from scitools_hook.models.snapshot import DepEdge


def edge(src: str, dst: str, refs: int = 1) -> DepEdge:
    """One dependency edge with a reference count."""
    return DepEdge(src=src, dst=dst, refs=refs)


def test_the_message_names_the_members_and_then_the_references_that_close_the_cycle() -> None:
    """The whole line, in its order: the count and the members, then "closed by" the edges."""
    before = [edge("a.py", "b.py", refs=2), edge("b.py", "c.py")]
    after = [*before, edge("c.py", "a.py", refs=3)]

    (finding,) = find_new_cycles(before, after, "error", "file")

    assert finding.message == (
        "3 files form a dependency cycle that did not exist before the change: "
        "a.py, b.py, c.py; closed by a.py -> b.py (2 refs), b.py -> c.py (1 ref), "
        "c.py -> a.py (3 refs)"
    )


def test_an_architecture_cycle_names_its_nodes_before_the_closing_references() -> None:
    """At the architecture level the members are nodes, and the inventory has no "before"."""
    after = [edge("Arch/cli", "Arch/core"), edge("Arch/core", "Arch/cli", refs=4)]

    (finding,) = find_new_cycles(None, after, "warning", "arch")

    assert finding.message == (
        "2 architecture nodes form a dependency cycle: Arch/cli, Arch/core; "
        "closed by Arch/cli -> Arch/core (1 ref), Arch/core -> Arch/cli (4 refs)"
    )
