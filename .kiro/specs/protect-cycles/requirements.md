# Requirements: protect cycles.py before it is reduced

Written 2026-11-25 from a plan of lesscode (`step plan`, 22 planted faults in
`src/scitools_hook/analysis/structure/cycles.py`, 20 noticed).
Plan: `D:/BuildArtifacts/lesscode/brownfield-test-stage/stage-5.2/plan.json`. Base: `73a736e70791`.
Tests: the project's suite without the licensed tests (`pytest -m "not contract"`), run in a Linux
container (`D:/BuildArtifacts/lesscode/brownfield-test-stage/stage-5.2/run-cycles.json`).
Not approved yet: the owner of the code reviews once, at the end.

A planted fault is one small mistake made on purpose in a copy of the code. Where every test still
passes with the mistake in place, nothing would tell us if a later change made the same mistake.
The stage protects every function of the plan with an unnoticed fault: 1 function. Each
requirement says what could change unseen there today.

Protected already: `find_new_cycles` (6 of 6 noticed), `_closing` (3 of 3), `_cycles_of` (2 of
2), `_message` (1 of 1), `_render` (1 of 1).

The tests of the stage are in `tests/analysis/structure/test_cycles_protect.py`, a file of its
own beside `test_cycles.py`.

## Requirement 1: the message of a cycle finding (`_finding`)

Today nothing notices when the message of a cycle finding swaps the members and the references
that close the cycle, naming the references where the files belong and the files after
"closed by" (fault `arg_swap@145:25`). The existing test asks only that the members appear
somewhere in the message, and they still do, after "closed by". Nor does anything notice when
the first two keyword arguments of `Finding(...)` change places (`arg_swap@138:8`).

#### Acceptance Criteria
1. When a new cycle is reported, the project's tests shall fail if its message does not name the
   number of members and the members, then the references that close it, in that order.
2. The fault at 138:8 changes nothing a caller can see: `kind=` and `rule=` are keyword
   arguments, and Python binds them by name whatever their order. It is proposed for writing off.
