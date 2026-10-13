# Implementation Plan: renamed-files-keep-history

- [x] 1. `module_prefix` and `RenameMap` (in `models/snapshot.py`, see the design amendment) with tests (R1.1, R1.2, R1.7).
- [x] 2. Ratchet: `_PreChange` and `pair_changed_signatures` consult the map; tests for the unchanged moved routine, the worsened one, the signature change across a move (R1.4, R1.5).
- [x] 3. `attach_before` consults the map and checks the parse-error rule on the old path; a moved pre-existing violation classifies pre-existing (R1.3, R2.2).
- [x] 4. `lean/net` pairs moved routines; a pure move nets zero (R1.6).
- [x] 5. `runner/check.py` builds the map once per run from the plan and passes it through; whole-project runs use the empty map (R2.1, R2.3, R2.4).
- [x] 6. Version 0.3.1; changelog or release note line if the repository keeps one.
