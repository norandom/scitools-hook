"""One ``check`` run, end to end: git -> shadows -> databases -> snapshots -> rules -> result.

This is the module every other one on the project was built for. It owns no rule and no
adapter; what it owns is the *order* things happen in, and almost every decision below exists
because doing it in a different order produces a confident, green, fictional answer.

**What to analyse, and how it is read, is now :mod:`scitools_hook.runner.pipeline`.** Task 8.4
promoted the planning and observation steps there so ``explain`` could stand on the same ones
rather than grow a second, drifting copy; the reasons they are shaped the way they are --
requirement 4.9's empty-selection short circuit, the resolved-hash rule for the before side,
and the two bounded extraction passes -- are documented in that module. What stays here is
requirement 4.9's *answer*: a run with nothing to analyse returns an empty ``RunResult``
rather than raising, because ``DatabaseManager.ensure_side`` raises ``AnalysisFailedError``
(exit 5) for a repository with no analysable file and requirement 4.9 says that case is
"nothing was analyzed, exit 0". Getting it wrong turns an innocuous commit -- a README edit, a
version bump, a rename of a text file -- into a hard failure of the tool.

**The evaluator order is part of the contract**: thresholds, then ``attach_before``, then the
ratchet, then structure, then CodeCheck, then ``classify``. Without ``attach_before`` between
the first two, no threshold finding can ever be pre-existing and requirement 4.6 silently
stops working. Hints are attached last, after classification, so that every finding carries
one in every output format (req 7.2) whatever an evaluator left behind.

**A selected file that failed to parse is itself a blocking finding** (req 2.6, task 11.11).
Requirement 2.6 asks for parse errors to be reported while every rule still runs, and that
stays true -- but a file Understand could not read has no entities, so it breaks no threshold,
trips no structural rule and lets the commit through. Measured on this repository: one PEP 695
type-parameter list took ``config/models.py`` from 15 classes to 3 in the database, hid 12
findings and fabricated 2, and the run exited 0. A gate that certifies a file it never read has
the one failure mode a gate must not have, so :meth:`CheckPipeline._unparsed` raises an
``analysis.parse_error`` finding for it.

**Only the after side, and only files in the selection.** After only, because a before-side
error that this change *fixed* would otherwise block the very commit that fixed it -- the
before side is history, and its parse errors are a fact about the comparison
(:attr:`~scitools_hook.models.snapshot.ProjectSnapshot.unparsed_files` publishes them for the
ratchet), not about the code being committed. In the selection only, because task 10.4
measured four parse errors in the *interpreter's own standard library* on a clean run of this
repository: those are Understand following an import out of the project, nothing a commit can
fix, and blocking on them would make the Gate unusable. Both halves stay reported either way,
which is what requirement 2.6 asks for.

**The lean-code family is raised in :meth:`CheckPipeline.run`, not among the evaluators**, and
that is a measurement rather than a preference. Its step answers three things at once: findings
(ordinary structural findings, classified, scoped and hinted with every other one -- lean-code
req 9.6), notes (what a rule could not measure, said **once per run** on the diagnostics
channel exactly as ``_unused`` says its own -- 1.6, 2.5), and the change's net delta, which is
a measurement rather than a judgement and so goes on the result (7.1). Keeping that delta from
``_evaluate`` to ``run`` would have meant naming ``NetDelta`` inside ``CheckPipeline``, as a
per-run attribute or in a widened return type; ``CountClassCoupled`` charges annotation types
on Python (measured, ``[scope.api_fakes]`` in ``scitools-hook.toml``), this class stands at 29
couplings against a maximum of 12, and the ratchet refuses the thirtieth. Held as a local in
``run`` it costs none, and the pipeline gains no per-run mutable state -- the better shape
anyway, since a delta that outlives the run it describes is a bug waiting to happen. The delta
itself is taken whether or not a lean rule is on: requirement 7.1 asks for it "when a check has
a before side" and names no rule, while 7.6 scopes itself explicitly with "when lean-code rules
are enabled", which is the author scoping by enablement where they meant it; and it needs no
extraction of its own, so requirement 9.4's cost rule does not reach it either.

**Adaptive tightening is confined to whole-project runs**, and that is a reading of
requirement 8.3 rather than an omission. A staged run's snapshot holds the affected entities
only, so its maximum for a metric is a maximum over a handful of files; feeding that to
``analysis.baseline.tighten`` would lower a project-wide baseline to whatever the smallest
commit happened to touch and fail everything on the next run. Requirement 8.3 fires when a run
"finds that the current maximum for a threshold is lower than the recorded baseline", and a
bounded run finds no such thing. Applying the baseline (req 8.2) and attributing it (req 8.5)
happen on every run; only the tightening waits for a run that actually saw the project.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Final

from scitools_hook import __version__
from scitools_hook.analysis import baseline as baseline_rules
from scitools_hook.analysis.accuracy import evaluate_accuracy
from scitools_hook.analysis.classify import classify
from scitools_hook.analysis.codecheck import map_violations
from scitools_hook.analysis.ratchet import (
    attach_before,
    evaluate_ratchet,
    unparsed_files,
)
from scitools_hook.analysis.structure.calls import (
    evaluate_reachable_complexity,
    find_call_cycles,
)
from scitools_hook.analysis.structure.coupling import (
    evaluate_coupling,
    namespace_targets,
    new_dependencies,
    without_namespace_targets,
)
from scitools_hook.analysis.structure.cycles import find_new_cycles
from scitools_hook.analysis.structure.definitions import find_duplicate_definitions
from scitools_hook.analysis.structure.fan import evaluate_fan
from scitools_hook.analysis.structure.layers import evaluate_layers
from scitools_hook.analysis.structure.unused import find_unused_routines
from scitools_hook.analysis.thresholds import (
    ThresholdOutcome,
    evaluate_thresholds,
    with_floor,
)
from scitools_hook.config.fingerprint import analysis_fingerprint
from scitools_hook.config.models import SeverityMap, ThresholdSpec
from scitools_hook.models.baseline import Baseline
from scitools_hook.models.change import AffectedSet
from scitools_hook.models.findings import (
    PARSE_ERROR_RULE,
    EffectiveThreshold,
    Finding,
    RunResult,
    TightenedLimit,
    structure_rule,
)
from scitools_hook.models.git import CommitRange
from scitools_hook.models.snapshot import ParseError, ProjectSnapshot, RenameMap, Side
from scitools_hook.models.understand import AnalyzeResult
from scitools_hook.paths import classify_file
from scitools_hook.report.hints import HintCatalogue, construct_of
from scitools_hook.runner.baseline_store import BaselineStore
from scitools_hook.runner.companions import for_run, keep_inspection
from scitools_hook.runner.context import RunContext
from scitools_hook.runner.lean import evaluate as evaluate_lean
from scitools_hook.runner.pipeline import (
    RINGS,
    SERVED_FROM_CACHE,
    AnalysisPlan,
    BeforeSource,
    Engine,
    PlanMode,
    Selection,
    SelectionMode,
    plan_range,
    plan_selection,
)
from scitools_hook.understand.codecheck import CodeCheckRunner, unusable_list_file_name
from scitools_hook.understand.database import DatabaseManager
from scitools_hook.understand.snapshot import SnapshotExtractor
from scitools_hook.understand.snapshot_cache import BeforeCache, SnapshotCache

__all__ = ["CheckPipeline", "Selection", "SelectionMode"]
"""``Selection`` is re-exported: it is the runner's entry vocabulary, and task 8.4 moved it
to :mod:`scitools_hook.runner.pipeline` so ``explain`` could share it without importing
``check``."""


@dataclass(frozen=True, slots=True)
class Observed:
    """Everything one run read, before any rule has judged it.

    It exists so the evaluators can be handed *one* argument for "what was read" -- the two
    snapshots, what the change affected, and what each database failed to parse -- rather than
    a growing parameter list. ``before`` is ``None`` in whole-project mode, which has no
    comparison to make (req 4.8).
    """

    after: ProjectSnapshot
    before: ProjectSnapshot | None
    affected: AffectedSet
    analyses: Mapping[Side, AnalyzeResult]

    @property
    def unreadable(self) -> tuple[ParseError, ...]:
        """What the **after** database could not read: the code this commit proposes.

        After only, and that is the load-bearing half of task 11.11. A parse error on the
        before side is a fact about history: the change may be the very edit that *fixed* it,
        and a gate that blocked on it would refuse the rewrite its own hint asked for. What
        the before side could not read still matters -- it makes a metric comparison between
        the two sides meaningless -- but that is the ratchet's question, and
        :attr:`~scitools_hook.models.snapshot.ProjectSnapshot.unparsed_files` answers it.
        """
        return tuple(self.analyses["after"].parse_errors)


PARTIAL_VIEW_NOTE: Final = (
    "adaptive mode is on, but this run looked at the change rather than the whole project, "
    "so no baseline value was tightened; run `scitools-hook check --all` to tighten limits"
)
"""Requirement 8.3 needs a project-wide maximum; a bounded run has not seen one (note 4.5)."""


class CheckPipeline:
    """Runs the gate over one selection and answers with the whole of what it found."""

    def __init__(
        self,
        ctx: RunContext,
        dbm: DatabaseManager,
        extractor: SnapshotExtractor,
        codecheck: CodeCheckRunner | None,
        baseline_store: BaselineStore,
    ) -> None:
        self.ctx = ctx
        self._dbm = dbm
        self._engine = Engine(dbm, extractor, ctx.progress)
        self._codecheck = codecheck
        self._store = baseline_store
        self._hints = HintCatalogue(ctx.settings.hints)
        self._before_unparsed: Sequence[str] = ()
        """Files the before side could not read; set per run, read by ``_finish``."""
        self._inspection: Path | None = None
        """Where CodeCheck's own SARIF was kept, set per run, read by :meth:`_companions`.

        CodeCheck runs in a throwaway directory that is deleted the moment the run ends, so
        the document has to be taken out of it there and then; a path recorded and read
        later would name a directory that no longer exists.
        """

    def run(self, selection: Selection | CommitRange) -> RunResult:
        """Evaluate ``selection`` and return everything the run produced (req 4.1-4.11).

        A :class:`~scitools_hook.runner.pipeline.CommitRange` is judged exactly as a selection
        is, against the same rules and the same ratchet. It is what a pre-push hook asks:
        nothing is staged at push time and the working tree is beside the point, so the only
        honest question is what the commits being pushed did to the code.
        """
        started = time.monotonic()
        repo = self.ctx.require_repo()
        languages = self.ctx.settings.project.languages
        plan = (
            plan_range(selection, repo, languages)
            if isinstance(selection, CommitRange)
            else plan_selection(selection, repo, languages)
        )
        if not plan.files:
            return self._nothing_analyzed(selection, repo.root, started)
        analyses = self._engine.analyse(plan)
        source = _before_hooks(self.ctx, self._dbm, plan)
        seen = _observe(self._engine, plan, analyses, source)
        after, before, affected = seen.after, seen.before, seen.affected
        specs = list(self.ctx.availability.thresholds)
        stored, unreadable = self._store.load(specs)
        effective, issues = baseline_rules.apply(specs, stored)
        # The statement floor of a metric that declares one, from `[lean]` (req 6.3). Stamped
        # on the thresholds here because this is where the settings and the effective limits
        # are both in hand, and because it is what both evaluators read: neither
        # `evaluate_thresholds` nor `evaluate_ratchet` can take another parameter without
        # breaking this project's own five-parameter limit.
        effective = with_floor(effective, self.ctx.settings.lean.verbosity_min_statements)
        # Requirement 8.6: a baseline that cannot be read, and an entry no configured
        # threshold owns, are both reported and then stepped over -- the run continues on the
        # configured limits for exactly the thresholds those entries would have narrowed.
        self._report(
            issue.message if issue.key is None else f"{issue.key}: {issue.message}"
            for issue in (*unreadable, *issues)
        )
        # The lean-code family, in one call: findings for `_evaluate` to classify with the
        # rest, notes said once per run, and the change's net delta for the result. It is
        # raised here rather than among the evaluators for the reason the module docstring
        # records (lean-code req 1.6, 2.5, 7.1, 9.4, 9.6).
        # The after side's accuracy travels with it: the snapshot carries none, and the
        # dead-code rules refuse a run that parsed too little to know (`runner.lean.evaluate`).
        figures = _figures(analyses)
        lean = evaluate_lean(self.ctx.settings.lean, after, before, affected, figures.get("after"))
        self._report(lean.notes)
        findings, outcome = self._evaluate(plan, seen, effective, lean.findings)
        return RunResult(
            tool_version=__version__,
            understand_version=self.ctx.understand.version,
            repo_root=str(repo.root),
            selection=_describe(selection),
            started_at=self.ctx.started_at,
            seconds=time.monotonic() - started,
            effective_thresholds=[_effective_spec(item) for item in effective],
            findings=findings,
            ignored_counts=outcome.ignored_counts,
            unavailable_metrics=_merge_metrics(
                self.ctx.availability.unavailable, outcome.unavailable
            ),
            parse_errors=_merge_parse_errors(analyses),
            tightened=self._adapt(plan.mode, after, specs, stored),
            highest=outcome.highest,
            accuracy=figures,
            understand_sarif=for_run(
                self.ctx.settings,
                self._dbm.paths(),
                repo.root,
                analyses["after"].sarif_path,
                self._inspection,
            ),
            analyzed_files=len({key.path for key in after.entities}),
            blocking_count=sum(1 for finding in findings if finding.blocking),
            warning_count=sum(1 for finding in findings if finding.severity == "warning"),
            preexisting_count=sum(1 for finding in findings if finding.preexisting),
            net_delta=lean.net_delta,
        )

    # --- the rules ----------------------------------------------------------------

    def _evaluate(
        self,
        plan: AnalysisPlan,
        seen: Observed,
        effective: Sequence[EffectiveThreshold],
        lean: Sequence[Finding],
    ) -> tuple[list[Finding], ThresholdOutcome]:
        """Every evaluator, in the order the design fixes, then classification and hints.

        ``attach_before`` sits between the thresholds and the ratchet on purpose: it is what
        fills ``Finding.before``, and without it ``classify`` can never call a finding
        pre-existing (req 4.6, note 4.2). The unparsed files come **first**, before any rule:
        they are the statement that the rules below cover less than they appear to.

        ``lean`` is the lean-code family's findings, already evaluated by :meth:`run` (see the
        comment there for why they are raised outside this method). They arrive beside the
        structural findings they are, so that ``classify``, the severity map and the hint
        catalogue reach them exactly as they reach every other structural rule (req 9.6).
        """
        after, before, affected = seen.after, seen.before, seen.affected
        outcome = evaluate_thresholds(
            after,
            affected.keys,
            effective,
            self.ctx.availability.unavailable,
            self.ctx.settings.ignore,
            # Path scopes. Without this argument the whole `[scope.*]` feature is inert: the
            # configuration parses, validates and prints, and changes no finding -- which is
            # the worst shape a feature can have, because it looks configured.
            self.ctx.settings.scope,
        )
        self._report(f"{rule}: {why}" for rule, why in sorted(outcome.reducer_failures.items()))
        findings = self._unparsed(plan.files, seen.unreadable)
        findings.extend(outcome.findings)
        if before is not None:
            floor = self.ctx.settings.lean.verbosity_min_statements
            findings = attach_before(findings, before, floor)
            findings.extend(
                evaluate_ratchet(after, before, affected.keys, effective, self.ctx.settings.scope)
            )
        findings.extend(self._structure(after, before, affected))
        findings.extend(lean)
        findings.extend(
            evaluate_accuracy(_figures(seen.analyses), self.ctx.settings.analysis.accuracy_floor)
        )
        findings.extend(self._violations(affected.files & plan.files))
        # What the before side could not read decides which violations are newly *measured*
        # rather than newly written; `_finish` hands it to `classify`. Set here because this
        # is where both snapshots are in hand, and cleared for a run with no before side --
        # `check --all`, where every violation is absolute and nothing can be pre-existing.
        self._before_unparsed = () if before is None else sorted(unparsed_files(before))
        return self._finish(findings, effective), outcome

    # --- the files that were never read --------------------------------------------

    def _unparsed(self, selected: Collection[str], errors: Sequence[ParseError]) -> list[Finding]:
        """One blocking finding per **selected** file the analysis could not read (req 2.6).

        Grouped per file rather than per error, because the answer an operator acts on is
        "this file was not checked" and the errors after the first are the cascade of it. A
        file outside ``selected`` contributes nothing here and stays in the run's reported
        parse errors: task 10.4 measured four such errors in the interpreter's standard
        library, and a gate that blocked a commit over ``inspect.py`` would be turned off.
        """
        by_file: dict[str, list[ParseError]] = {}
        for error in errors:
            path = error.path.as_posix()
            if path in selected:
                by_file.setdefault(path, []).append(error)
        return [self._unreadable_finding(path, by_file[path]) for path in sorted(by_file)]

    def _unreadable_finding(self, path: str, errors: Sequence[ParseError]) -> Finding:
        """The finding for one unreadable file, carrying the construct its hint keys on.

        ``severity`` is left at the model default and ``blocking`` to ``classify``, like every
        other evaluator's finding: an operator who really must ship past this has the same
        lever as for any rule (``severity."analysis.parse_error" = "warning"``), and nothing
        here decides that on their behalf.
        """
        first = errors[0]
        count = "1 parse error" if len(errors) == 1 else f"{len(errors)} parse errors"
        where = "" if first.line is None else f" at line {first.line}"
        return Finding(
            kind="parse",
            rule=PARSE_ERROR_RULE,
            scope="file",
            path=path,
            line=first.line,
            limit_source="rule",
            message=(
                f"Understand could not read {path}: {count}, the first{where}: "
                f"{first.message}. The analysis stops where the parse stops, so the code "
                f"after it is absent from the database and no rule ran on it -- this file "
                f"cannot be reported as checked."
            ),
            details={"errors": len(errors), "construct": self._construct(path, first.line)},
        )

    def _construct(self, path: str, line: int | None) -> str:
        """Which construct the parse stopped at, read from the shadow that was analysed.

        From the source rather than from ``und``'s message, because the message does not
        always say: measured against Build 1204, a PEP 695 type-parameter list answers
        ``expected token '(' at token [`` and a PEP 695 ``type X = int`` answers ``expected
        newline at token X`` -- which names the alias, not the construct. The shadow is read,
        not the working tree: the shadow is the exact content that was analysed, and for a
        staged run the working tree may already have moved on. An unreadable line yields no
        construct and the finding falls back to the generic parse hint.
        """
        if line is None:
            return ""
        return construct_of(_source_line(self._dbm.paths().after_tree / path, line))

    def _structure(
        self, after: ProjectSnapshot, before: ProjectSnapshot | None, affected: AffectedSet
    ) -> list[Finding]:
        """Cycles, layers, fan and coupling (req 6.1-6.6).

        ``keys_files`` is the affected files **and their neighbourhood**: requirement 4.10's
        "remaining affected files" land in the neighbourhood after a deletion, so a fan rule
        given only ``files`` would evaluate nothing at all on a deletions-only change.
        """
        rules = self.ctx.settings.structure
        was_files = None if before is None else before.file_edges
        was_arch = None if before is None else before.arch_edges
        findings = find_new_cycles(was_files, after.file_edges, rules.file_cycles, "file")
        findings += find_new_cycles(was_arch, after.arch_edges, rules.arch_cycles, "arch")
        findings += evaluate_layers(after.file_edges, was_files, _node_of(after), rules.layers)
        findings += evaluate_fan(
            after,
            before,
            affected.files | affected.neighbourhood,
            {key for key in affected.keys if key.scope == "class"},
            rules.fan,
        )
        if rules.max_new_dependencies_per_file is not None:
            empty = namespace_targets(after)
            findings += new_dependencies(
                without_namespace_targets(was_files, empty),
                without_namespace_targets(after.file_edges, empty) or [],
                affected.files,
                rules.max_new_dependencies_per_file,
                rules.new_dependencies_severity,
            )
        if rules.duplicate_definitions is not None:
            findings += find_duplicate_definitions(
                after.definitions,
                affected.files,
                rules.duplicate_definitions,
                rules.duplicate_definitions_severity,
                rules.duplicate_definitions_ignore,
            )
        # Call-graph rules, both off unless configured. Without these two statements the whole
        # feature is inert: the settings parse, validate and print, and change no finding --
        # which is the worst shape a feature can have, because it looks configured.
        routines = {key for key in affected.keys if key.scope == "routine"}
        findings += evaluate_reachable_complexity(
            after, routines, rules.reachable_complexity, rules.reachable_complexity_severity
        )
        if rules.call_cycles is not None:
            findings += find_call_cycles(after, routines, rules.call_cycles)
        findings += self._unused(after, affected)
        return findings + evaluate_coupling(after.arch_edges, rules.coupling)

    def _unused(self, after: ProjectSnapshot, affected: AffectedSet) -> list[Finding]:
        """Affected routines nothing in the project references (requirements 6.1, 6.4).

        Off unless configured, because the rule's false positives are a property of the
        language rather than of the analysis: a dunder, a collected test, an entry point
        named in packaging metadata and a decorated handler all have no reference to find.

        A snapshot with no reference measurement reports the rule once and evaluates
        nothing (requirement 6.4). That is a warm cache holding an extraction from before
        the rule was turned on, and calling every affected routine dead there would be the
        worst answer available.
        """
        rules = self.ctx.settings.structure
        if rules.unused_routines is None:
            return []
        found = find_unused_routines(
            after, affected.keys, rules.unused_routines, rules.unused_ignore
        )
        self._report([found.unavailable] if found.unavailable else [])
        return found.findings

    def _violations(self, checked: Collection[str]) -> list[Finding]:
        """The configured CodeCheck configuration, run over the selected files (req 6.9).

        ``checked`` is the intersection of the affected files with the ones the selection
        named, which is requirement 6.9's "the staged files" in both directions: a file the
        change never touched but that gained a dependency is affected (req 4.2) yet has no new
        CodeCheck violation to report, and a deleted file is in neither set. In whole-project
        mode both sets are the project, so the intersection is the project.

        The paths handed to ``und`` are the shadow's, absolute, and every one is held against
        the list-file predicate first: a name carrying ``#``, a comma, a ``*``, a line break or
        edge whitespace cannot be asked about at all, so it is excluded and said out loud
        rather than passed through to name a different file or none.
        """
        config = self.ctx.settings.codecheck.config
        if self._codecheck is None or config is None:
            return []
        tree = self._dbm.paths().after_tree
        listed = self._listable(sorted(checked), tree)
        if not listed:
            return []
        with TemporaryDirectory(prefix="scitools-hook-codecheck-") as scratch:
            rows = self._codecheck.run(self._dbm.paths().after_db, config, listed, Path(scratch))
            self._inspection = keep_inspection(
                Path(scratch),
                self._dbm.paths().root,
                self.ctx.progress.note,
                self.ctx.settings.understand.sarif,
            )
        return map_violations(rows, self.ctx.settings.codecheck.severity, tree)

    def _listable(self, paths: Sequence[str], tree: Path) -> list[str]:
        """The shadow paths ``und``'s list file can carry, the rest reported and dropped."""
        listed: list[str] = []
        for path in paths:
            name = str(tree / path)
            problem = unusable_list_file_name(name)
            if problem is None:
                listed.append(name)
            else:
                self._report([f"CodeCheck cannot be asked about {path}: it {problem}"])
        return listed

    def _finish(
        self, findings: Sequence[Finding], effective: Sequence[EffectiveThreshold]
    ) -> list[Finding]:
        """Classify every finding, then give each one its remediation hint (req 4.6, 4.7, 7.2)."""
        # `parse` carries the acknowledged-unreadable files. Without it an acknowledgement is
        # accepted by the loader and ignored by the run. `ratchet` carries `strict` and the
        # `below_limit_severity` ceiling; passing the settings object rather than `strict`
        # alone is what wires task 11.15's ceiling to the run instead of leaving it inert.
        classified = classify(
            findings,
            self.ctx.settings.ratchet,
            self._severities(effective),
            self.ctx.settings.parse,
            self._before_unparsed,
        )
        return [_guided(finding, self._hints) for finding in classified]

    def _severities(self, effective: Sequence[EffectiveThreshold]) -> SeverityMap:
        """The severity of every rule ``classify`` may need to override (req 3.7).

        Only two entries are load-bearing. Every other evaluator builds its findings with the
        severity its own configuration carries -- a layer or coupling rule has one *per rule*,
        so a single ``structure.layer`` entry here would flatten them all -- but
        ``evaluate_fan`` keeps the design's five-parameter signature and therefore carries no
        severity at all. Its findings default to a warning, and an operator's
        ``structure.fan_severity`` reaches them only through this map (note 4.4).
        """
        fan = self.ctx.settings.structure.fan_severity
        severities: SeverityMap = {item.rule: item.spec.severity for item in effective}
        severities[structure_rule("fan_in")] = fan
        severities[structure_rule("fan_out")] = fan
        return severities

    # --- the baseline --------------------------------------------------------------

    def _adapt(
        self,
        mode: PlanMode,
        after: ProjectSnapshot,
        specs: Sequence[ThresholdSpec],
        stored: Baseline | None,
    ) -> list[TightenedLimit]:
        """Lower the baseline to what this run observed, when the run saw the project (8.3).

        The observed values come from a fresh ``capture`` over the snapshot, never from
        ``ThresholdOutcome.highest``: that is a maximum over the affected entities alone, so a
        commit touching one simple file would tighten a project-wide baseline to that file's
        value and fail everything on the next run (note 4.5).
        """
        if not self.ctx.settings.baseline.adaptive or stored is None:
            return []
        if mode != "all":
            self._report([PARTIAL_VIEW_NOTE])
            return []
        floor = self.ctx.settings.lean.verbosity_min_statements
        observed = baseline_rules.capture(after, specs, self.ctx.started_at, floor)
        tightened, lowered = baseline_rules.tighten(stored, observed.values)
        if lowered:
            self._store.save(tightened)
        return lowered

    # --- small services -------------------------------------------------------------

    def _nothing_analyzed(
        self, selection: Selection | CommitRange, root: Path, started: float
    ) -> RunResult:
        """The result of a run that found nothing to analyse (req 4.9).

        The configuration is still reported -- the effective thresholds and the metrics this
        repository's languages cannot compute are true whether or not anything was read -- so
        the renderers can qualify "nothing to report" honestly instead of claiming a clean run.
        """
        return RunResult(
            tool_version=__version__,
            understand_version=self.ctx.understand.version,
            repo_root=str(root),
            selection=_describe(selection),
            started_at=self.ctx.started_at,
            seconds=time.monotonic() - started,
            effective_thresholds=list(self.ctx.availability.thresholds),
            unavailable_metrics=_merge_metrics(self.ctx.availability.unavailable, {}),
        )

    def _report(self, messages: Iterable[str]) -> None:
        """Say something on the diagnostics channel; findings never travel this way (req 7.7)."""
        for message in messages:
            self.ctx.progress.note(message)


def _guided(finding: Finding, hints: HintCatalogue) -> Finding:
    """One finding with its remediation hint, and with the worked example its rule ships (8.2).

    Every finding gets a hint; only the lean family has an example, because
    :meth:`~scitools_hook.report.hints.HintCatalogue.example` answers ``None`` for a rule with
    no key of its own and deliberately falls back to nothing. A generic example -- the
    neighbouring metric's code, another scope's shape -- would teach the wrong edit, so the
    absent key is the guard and ``details`` is left exactly as the evaluator built it.

    A module-level function rather than a method, and the reason is this repository's own
    gate: ``CheckPipeline`` sits at 15 non-stub methods against a limit of 15 and at 29 class
    couplings against 12, so a method here costs a blocked commit -- and ``dict`` and
    ``object`` below would be charged to the class as well, since ``CountClassCoupled``
    counts annotation types on Python (measured, ``[scope.api_fakes]``). It needs nothing
    from the instance but the catalogue, which it is handed.
    """
    update: dict[str, object] = {"hint": hints.hint(finding.rule, finding)}
    example = hints.example(finding.rule)
    if example is not None:
        update["details"] = {**finding.details, "example": example}
    return finding.model_copy(update=update)


def _observe(
    engine: Engine,
    plan: AnalysisPlan,
    analyses: Mapping[Side, AnalyzeResult],
    source: BeforeSource,
) -> Observed:
    """Read both sides, keeping renamed files' history on the before snapshot."""
    # Rename history lives at the old path, which the ordinary check narrows away
    # with deletions. Keep it in the before extraction for renamed-files req 1.1.
    after, before, affected = engine.observe(
        plan,
        analyses,
        before=source,
        include_deleted=any(change.status == "R" for change in plan.changes),
    )
    if before is not None:
        before = before.model_copy(update={"renames": RenameMap.of(plan.changes, after, before)})
    return Observed(after=after, before=before, affected=affected, analyses=analyses)


def _before_hooks(ctx: RunContext, dbm: DatabaseManager, plan: AnalysisPlan) -> BeforeSource:
    """The before side's cached document, and where to put the one a miss extracts (req 8.2).

    Two halves of the snapshot cache, handed to the engine so that neither the engine nor this
    pipeline names the cache itself -- both classes are past their coupling limits, and a
    module function costs neither of them anything.

    The cache is consulted for **this** side and not the other because this is the one whose
    answer a second run of the same change can reuse: the before database is the base commit,
    and nothing about it moves while the change is being iterated on. The after side changes
    with every edit, which is what the run is about.
    """
    if plan.before is None:
        return None, None
    cache = _before_cache(ctx, dbm)
    commit, files = plan.before, plan.files
    found = cache.get(commit, files, RINGS)
    if found is not None:
        ctx.progress.note(SERVED_FROM_CACHE)
        return found, None
    return None, lambda document: cache.put(commit, files, RINGS, document)


def _before_cache(ctx: RunContext, dbm: DatabaseManager) -> BeforeCache:
    """The before side's snapshot cache, with the half of the key this run fixes (req 8.2).

    The analysis fingerprint and the Understand build are properties of the run; the commit,
    the selection and the ring count are properties of each extraction. Binding the first pair
    here keeps them out of the engine, which knows nothing about settings.
    """
    return BeforeCache(
        store=SnapshotCache(dbm.paths().root),
        settings=analysis_fingerprint(ctx.settings),
        build=ctx.understand.version,
    )


def _figures(analyses: Mapping[Side, AnalyzeResult]) -> dict[str, float]:
    """Each side's resolution figure, with the sides that have none left out (req 7.1).

    Absent rather than zero. ``None`` is what a 6.5 install reports, what a build that was not
    asked reports, and what a pass with nothing to analyse reports -- and a project that
    resolved nothing must not read like any of them. A warm side answers from what the last
    whole-project pass recorded, which ``SyncState.accuracy`` carries for exactly this.
    """
    return {
        side: result.accuracy
        for side, result in sorted(analyses.items())
        if result.accuracy is not None
    }


# --- helpers ------------------------------------------------------------------------


def _source_line(path: Path, line: int) -> str:
    """One line of an analysed shadow file, or ``""`` when it cannot be read.

    ``classify_file`` runs first and the kind decides, because ``read_text`` on a FIFO blocks
    forever with no writer (measured in :mod:`scitools_hook.paths`) -- and a *hint* is never
    worth hanging a commit for. Decoding errors are replaced rather than raised: a file
    Understand could not parse is exactly the kind that may not be clean UTF-8, and the worst
    a mangled character can cost here is a construct that goes unrecognised.
    """
    if line < 1 or not classify_file(path).usable:
        return ""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return next(islice(handle, line - 1, line), "")
    except OSError:
        return ""


def _node_of(snapshot: ProjectSnapshot) -> Callable[[str], str | None]:
    """Maps a file to its architecture node, from the nodes the snapshot published (req 6.7)."""
    index = {member: node.path for node in snapshot.arch_nodes for member in node.members}
    return index.get


def _effective_spec(item: EffectiveThreshold) -> ThresholdSpec:
    """One threshold as it actually applied, so the report quotes the effective limit (8.2)."""
    return item.spec.model_copy(update={"limit": item.limit})


def _merge_metrics(*sources: Mapping[str, Sequence[str]]) -> dict[str, list[str]]:
    """Merge unavailable-metric maps, **language -> metrics** in every one of them (req 5.5).

    Two sources, and both are needed. The availability report names the shipped defaults this
    repository's languages cannot compute, which the evaluator filters out of its own answer
    because they are no longer among the specs it was given (note 2.4); the evaluator names
    what it discovered entity by entity, which the report cannot know.
    """
    merged: dict[str, set[str]] = {}
    for source in sources:
        for language, metrics in source.items():
            merged.setdefault(language, set()).update(metrics)
    return {language: sorted(metrics) for language, metrics in sorted(merged.items())}


def _merge_parse_errors(analyses: Mapping[Side, AnalyzeResult]) -> list[ParseError]:
    """Both sides' parse errors, after first, each distinct one once (req 2.6).

    Both, because a file the change did not touch can fail to parse on either side and either
    way entities are missing from the comparison. De-duplicated, because an error present in
    both databases is one coverage loss, not two.
    """
    merged: list[ParseError] = []
    seen: set[tuple[str, int | None, str]] = set()
    for side in ("after", "before"):
        for error in analyses.get(side, AnalyzeResult(seconds=0.0)).parse_errors:
            token = (str(error.path), error.line, error.message)
            if token not in seen:
                seen.add(token)
                merged.append(error)
    return merged


def _describe(selection: Selection | CommitRange) -> str:
    """One line naming what the run covered, for the run metadata (req 7.4)."""
    if isinstance(selection, CommitRange):
        dots = "..." if selection.from_merge_base else ".."
        return f"range: {selection.base}{dots}{selection.head}"
    if selection.mode == "files":
        return f"files: {', '.join(selection.files)}"
    return selection.mode
