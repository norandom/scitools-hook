# Design Document: renamed-files-keep-history

## Overview

One new value, `RenameMap`, built once per run from the plan's `StagedChange` list and the two snapshots, and consulted wherever the code asks "does this after key exist on the before side": the ratchet's `_PreChange.record_of`, `attach_before`'s `_with_before`, `pair_changed_signatures`, and `lean/net._paired`. The map answers an after key with its before key, or `None`.

## Components

### Amended at implementation (2026-10-13)

The first cut threaded a `renames` argument through `evaluate_ratchet`, `attach_before`, `net_delta` and `runner.lean.evaluate`, and the repository's own gate refused it: two routines went from five parameters to six and `CheckPipeline.run` grew past its limits for plumbing alone. The landed shape keeps every signature as it was: `ProjectSnapshot` carries `renames: RenameMap` as a run-local field (`exclude=True`, never serialized, `EMPTY` on every loaded or constructed snapshot), `runner/check.py` sets it once on the before side with `model_copy` after `observe`, and each consumer reads `before.renames`. `module_prefix` and `RenameMap` live in `models/snapshot.py` beside `EntityKey`, which avoids an import cycle; there is no `analysis/renames.py`.

### `RenameMap` (in `models/snapshot.py`)

```python
@dataclass(frozen=True)
class RenameMap:
    """After key -> before key for entities of files git reported as renamed."""
    _by_after: Mapping[EntityKey, EntityKey]

    @classmethod
    def of(cls, changes: Iterable[StagedChange], after: ProjectSnapshot, before: ProjectSnapshot) -> Self: ...
    def before_key(self, key: EntityKey) -> EntityKey | None: ...
    def translate(self, key: EntityKey) -> EntityKey: ...   # the before key when known, else the key itself
    EMPTY: ClassVar[...]  # for callers without a plan (whole-project runs, tests)
```

`of` iterates the `R` changes. For each `(old_path, new_path)` it takes the entities of `new_path` from `after` and of `old_path` from `before`, derives the module prefix of each side with `module_prefix(entities)` (R1.2), and for every after entity whose longname starts with the after prefix forms the candidate before key `(scope, old_path, before_prefix + suffix, parameters)`; the pair is recorded when that key exists on the before side. Entities whose longname does not carry the prefix (Understand sometimes names a file-scope entity by the file) are matched by `(scope, old_path, name, parameters)` when exactly one before entity of that file has that name.

`module_prefix(records: Iterable[EntityRef]) -> str | None` implements R1.2 over the refs of one file and one side.

### Call sites

- `ratchet._PreChange`: gains a `renames: RenameMap` field; `of(after, before, renames=RenameMap.EMPTY)`; `record_of` tries the exact key, then `renames.before_key(key)`, then the signature pairing.
- `ratchet.pair_changed_signatures(after, before, renames=RenameMap.EMPTY)`: the removed side is grouped by family as today; the added side is grouped by the *translated* family (`renames.translate(key).family` for a key whose file was renamed, where the translation swaps path and prefix but keeps the parameters open). Implemented as: for an added key in a renamed file, its family is `(scope, old_path, before_prefix + suffix)`.
- `ratchet.attach_before(findings, before, minimum, renames=RenameMap.EMPTY)` → `_with_before` looks up `before.entities.get(key) or before.entities.get(renames.before_key(key))`; the parse-error rule (`blind`) is checked on the *old* path for a renamed file (R2.2).
- `lean/net._paired(...)`: the routine map of the before side is keyed by the translated key before pairing, so a moved routine pairs with itself (R1.6).
- `runner/check.py`: builds `RenameMap.of(plan.changes, after, before)` once and passes it to the three calls; `net_delta` receives it too. Whole-project runs pass `RenameMap.EMPTY`.

### Data

No model, config or report change. `RenameMap` is run-local.

## Testing strategy

- `tests/analysis/test_renames.py`: `module_prefix` on top-level and nested entities; `RenameMap.of` with a synthetic rename (old file `src/old/mod.py`, longnames `old.mod.f`, new `pkg/new/mod.py`, `pkg.new.mod.f`); unmatched new entity stays unmapped; a file with no before entities maps nothing.
- `tests/analysis/test_ratchet.py`: a moved routine whose value is unchanged yields no ratchet finding; one whose value got worse across the move is reported with its before value; a signature change across a move pairs.
- `tests/analysis/test_classify.py` or the ratchet tests: a threshold violation on a moved routine that already broke the limit before is `preexisting`.
- `tests/analysis/lean/test_net.py` (or where `net_delta` is tested): a pure move nets zero statements and lines.
- Existing tests unchanged and passing.
