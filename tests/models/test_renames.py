"""Snapshot-derived rename identity, without a real Understand database (req 1.1-1.7).

The paths deliberately disagree with the module prefixes: deriving a module from the
filesystem would join the wrong names while still passing a same-directory move.
"""

import pytest

from scitools_hook.models.git import StagedChange
from scitools_hook.models.snapshot import (
    EntityKey,
    EntityRecord,
    EntityRef,
    ProjectSnapshot,
    RenameMap,
    Side,
    module_prefix,
)

OLD = "src/old/mod.py"
NEW = "pkg/new/mod.py"
MOVE = StagedChange(status="R", old_path=OLD, path=NEW)


def test_snapshot_rename_history_is_run_local_and_copied_shallowly() -> None:
    """Attaching history changes neither stored snapshots nor their entity mapping."""
    was, now = ref(OLD, "old.mod.f", "f"), ref(NEW, "pkg.new.mod.f", "f")
    before, after = snapshot("before", was), snapshot("after", now)
    renames = RenameMap.of([MOVE], after, before)
    copied = before.model_copy(update={"renames": renames})
    constructed = ProjectSnapshot(side="before", entities=before.entities, renames=renames)
    assert copied.entities is before.entities
    assert copied.renames is renames
    assert before.renames == RenameMap.EMPTY
    for value in (copied, constructed):
        assert "renames" not in value.model_dump()
        assert value.model_dump() == before.model_dump()
        assert value.model_dump_json() == before.model_dump_json()
        assert (
            ProjectSnapshot.model_validate_json(value.model_dump_json()).renames == RenameMap.EMPTY
        )


def ref(path: str, longname: str, name: str, parameters: str = "") -> EntityRef:
    """An explicitly named routine; the fallback must read the ref, not split its key."""
    return EntityRef(
        key=EntityKey(scope="routine", path=path, longname=longname, parameters=parameters),
        kind="Function",
        name=name,
    )


def snapshot(side: Side, *refs: EntityRef) -> ProjectSnapshot:
    """Only these entities exist, so an absent match cannot hide in the shared fixture."""
    return ProjectSnapshot(
        side=side,
        entities={r.key: EntityRecord(ref=r, language="Python") for r in refs},
    )


def test_module_prefix_of_a_top_level_entity() -> None:
    """Requirement 1.2 takes the module from the snapshot, independently of its path."""
    assert module_prefix([ref(OLD, "old.mod.f", "f")]) == "old.mod"


def test_module_prefix_chooses_the_shortest_among_nested_entities() -> None:
    """A member's class prefix loses to a top-level declaration, in either order (1.2)."""
    refs = [ref(OLD, "old.mod.Foo.bar", "bar"), ref(OLD, "old.mod.Foo", "Foo")]
    assert module_prefix(refs) == "old.mod"
    assert module_prefix(reversed(refs)) == "old.mod"


def test_module_prefix_without_qualified_entities_is_unknown() -> None:
    """An empty side and an unqualified ref supply no dotted module evidence (1.2)."""
    assert module_prefix([]) is None
    assert module_prefix([ref(OLD, "f", "f")]) is None


def test_rename_map_joins_the_old_path_and_module_prefix() -> None:
    """The same routine survives both parts of its identity moving (1.1)."""
    was, now = ref(OLD, "old.mod.f", "f"), ref(NEW, "pkg.new.mod.f", "f")
    renames = RenameMap.of([MOVE], snapshot("after", now), snapshot("before", was))
    assert renames.before_key(now.key) == was.key
    assert renames.translate(now.key) == was.key


def test_an_unmatched_new_entity_stays_unmapped() -> None:
    """Code added inside a moved file is still new code (1.7)."""
    was = ref(OLD, "old.mod.f", "f")
    now, added = ref(NEW, "pkg.new.mod.f", "f"), ref(NEW, "pkg.new.mod.g", "g")
    renames = RenameMap.of([MOVE], snapshot("after", now, added), snapshot("before", was))
    assert renames.before_key(added.key) is None
    assert renames.before_key(now.key) == was.key


def test_a_file_with_no_before_entities_maps_nothing() -> None:
    """No entities on one side means there is no module history to translate (1.2)."""
    now = ref(NEW, "pkg.new.mod.f", "f")
    renames = RenameMap.of([MOVE], snapshot("after", now), snapshot("before"))
    assert renames.before_key(now.key) is None
    assert renames.translate(now.key) == now.key


def test_a_new_signature_translates_its_family_without_claiming_an_exact_match() -> None:
    """The ratchet may pair new parameters; attachment must not excuse them (1.3, 1.5)."""
    was = ref(OLD, "old.mod.f", "f", "x")
    now = ref(NEW, "pkg.new.mod.f", "f", "x,y")
    renames = RenameMap.of([MOVE], snapshot("after", now), snapshot("before", was))
    assert renames.before_key(now.key) is None
    assert renames.translate(now.key) == was.key.model_copy(update={"parameters": "x,y"})


@pytest.mark.parametrize("ambiguous", [False, True])
def test_unqualified_names_require_a_unique_before_name(ambiguous: bool) -> None:
    """The fallback joins names only when the file offers one possible identity (1.1)."""
    old_refs = [ref(OLD, "old.mod.f", "f"), ref(OLD, "file-body", "body")]
    if ambiguous:
        old_refs.append(ref(OLD, "another-body", "body"))
    now = ref(NEW, "new-file-body", "body")
    after = snapshot("after", ref(NEW, "pkg.new.mod.f", "f"), now)
    renames = RenameMap.of([MOVE], after, snapshot("before", *old_refs))
    assert renames.before_key(now.key) == (None if ambiguous else old_refs[1].key)


def test_a_translated_miss_does_not_fall_back_to_an_unrelated_same_name() -> None:
    """A new member is not the old class's member merely because both are called f (1.7)."""
    before = snapshot("before", ref(OLD, "old.mod.anchor", "anchor"), ref(OLD, "old.mod.A.f", "f"))
    added = ref(NEW, "pkg.new.mod.B.f", "f")
    after = snapshot("after", ref(NEW, "pkg.new.mod.anchor", "anchor"), added)
    renames = RenameMap.of([MOVE], after, before)
    assert renames.before_key(added.key) is None


@pytest.mark.parametrize(
    "changes",
    [[], [StagedChange(status="M", old_path=OLD, path=NEW)], [StagedChange(status="R", path=NEW)]],
)
def test_only_a_git_rename_with_two_endpoints_translates(changes: list[StagedChange]) -> None:
    """Neither equal names nor an incomplete change record is rename evidence (2.1)."""
    now = ref(NEW, "pkg.new.mod.f", "f")
    renames = RenameMap.of(
        changes, snapshot("after", now), snapshot("before", ref(OLD, "old.mod.f", "f"))
    )
    assert renames.before_key(now.key) is None
    assert renames.translate(now.key) == now.key
    assert RenameMap.EMPTY.translate(now.key) == now.key


def test_a_file_record_without_a_module_prefix_matches_by_name() -> None:
    """File-scope longnames can be paths on both sides; the fallback keeps that debt (1.1)."""
    was = EntityRef(key=EntityKey(scope="file", path=OLD, longname=OLD), kind="File", name="mod.py")
    now = EntityRef(key=EntityKey(scope="file", path=NEW, longname=NEW), kind="File", name="mod.py")
    renames = RenameMap.of([MOVE], snapshot("after", now), snapshot("before", was))
    assert renames.before_key(now.key) == was.key


@pytest.mark.parametrize("changed", ["scope", "parameters", "ordinal"])
def test_the_name_fallback_does_not_weaken_entity_identity(changed: str) -> None:
    """One shared name alone must not excuse a different entity's debt (1.1, 1.7)."""
    was = ref(OLD, "old-file-body", "body", "x")
    now = ref(NEW, "new-file-body", "body", "x")
    updates = {"scope": "class", "parameters": "x,y", "ordinal": 1}
    now = now.model_copy(update={"key": now.key.model_copy(update={changed: updates[changed]})})
    renames = RenameMap.of([MOVE], snapshot("after", now), snapshot("before", was))
    assert renames.before_key(now.key) is None
