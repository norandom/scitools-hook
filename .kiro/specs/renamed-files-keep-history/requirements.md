# Requirements Document

## Project Description (Input)
A file that git reports as renamed (`R` in `--name-status -M`) keeps its entities' history: a routine or class that only moved is judged against its own before-side value, so pre-existing debt in a moved file stays pre-existing and the net line count of a pure move is zero. Measured 2026-10-13 on facdrone: moving 187 files into a workspace package made 109 routines that had been over the limits for months block the push as "added", and the net line count read +24,205 lines for a change that added none.

## Introduction

The gate keys every entity by `(scope, path, longname, parameters)` and the ratchet pairs a removed key with an added one only inside one family `(scope, path, longname)`, which a signature change leaves alone but a move does not: the path changes, and on Python so does the longname, because Understand qualifies it with the module's dotted name. The git layer already carries both ends of a rename (`StagedChange.old_path`), and the before side already analyses the old path (`analysis.affected` lists it under `deleted_files`). What is missing is the translation between the two sides.

## Requirements

### Requirement 1: A moved entity is compared with itself

**Objective:** As an operator moving code between packages, I want a routine that only moved to be judged by its own history, so that a move cannot create blocking findings the code did not earn.

#### Acceptance Criteria

1. When the change renames a file (`StagedChange.status == "R"`), every entity of the new path shall be looked up on the before side under the old path, with its longname translated from the old module prefix to the new one, before it is called added.
2. The module prefix of a file on one side shall be derived from that side's snapshot alone: the shortest prefix left when an entity's own `name` is removed from the end of a longname of that file (`a.b.Foo` with name `Foo` gives `a.b`; `a.b.Foo.bar` with name `bar` gives `a.b.Foo`, which is longer and loses). A file with no entity on one side translates nothing.
3. A threshold finding on a moved entity whose before-side value already broke the limit shall be classified pre-existing, exactly as the same finding on an unmoved entity is.
4. The ratchet shall compare a moved entity's after value with its before value and report only a value that got worse, as for an unmoved entity.
5. A signature change inside a move (the family differs in path and longname, the parameters differ too) shall pair through the translated family when the one-removed-one-added rule holds there.
6. The net line and statement count of the change shall pair a moved routine with its before-side record, so a pure move nets zero.
7. An entity of a renamed file that has no translated match on the before side shall stay added (new code written into a moved file is still new).

### Requirement 2: Nothing else changes

#### Acceptance Criteria

1. A change without renames shall produce findings byte-identical to today's; every existing test shall pass unchanged.
2. The translation shall not touch the before side's parse-error rule: an entity whose old file the before side could not parse stays unknown, not pre-existing.
3. The affected set shall still list the old path under `deleted_files` and the new path under `files` (the dependency neighbourhood needs both); only the entity lookup learns about the rename.
4. The JSON and SARIF report shapes shall not change.
