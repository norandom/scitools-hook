# Tasks: protect cycles.py before it is reduced

One task per test. Each test is first shown failing on the planted fault and passing on the
unchanged code (`lesscode-core step pin`; the receipts are in `pins/`). All tests go into
`tests/analysis/structure/test_cycles_protect.py`; `src/scitools_hook/analysis/structure/cycles.py`
is not changed.

- [ ] 1. The message names the members, then the references that close the cycle
  - Fixes: the message of a new three-file cycle reads, in full, "3 files form a dependency cycle
    that did not exist before the change: a.py, b.py, c.py; closed by a.py -> b.py (2 refs),
    b.py -> c.py (1 ref), c.py -> a.py (3 refs)", and an architecture cycle's message names its
    nodes before "closed by".
  - Faults: `arg_swap@145:25`
  - Pins: `pins/pin-<n>.json`
  - _Boundary: tests/analysis/structure/test_cycles_protect.py; test files only_
  - _Requirements: 1.1_

- [ ] 2. Proposals to write off, for the owner of the code
  - `arg_swap@138:8`, in `write-offs.json`, with its kind and reason.
  - _Requirements: 1.2_

## Result, 2026-11-25

Not judged yet.
