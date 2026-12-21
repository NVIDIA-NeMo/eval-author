# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from provenance import Assessment

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _schema import (  # noqa: E402
    decode_json_object,
    load_audit_spec,
    load_module,
    trace_loading_module,
    validate_audit_spec,
)

VERSION = 1
FINDING_REFERENCE = re.compile(r"\{(F[1-9][0-9]*)\}")
SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas/report_content.schema.json"
CONTENT_PATH = ".eval-author/.working/audit/report-content.json"
DEFAULT_CODE_PROVENANCE_PATH = ".eval-author/audit-provenance-report.json"
MAX_BYTES = 8_000_000
MAX_SOURCES = 1000


class ContentError(ValueError):
    def __init__(self, errors: list[dict]):
        self.errors = errors
        super().__init__("\n".join(f"{row['field']}: {row['rule']}. {row['fix']}" for row in errors))


def is_published_path(path: str) -> bool:
    """Publishing the audit rewrites the suite README section, report.html, and the Markdown reports, and
    retires the legacy report, so none can be bound as evidence: their digests change once it publishes."""
    suite = suite_report_module()
    folded = path.casefold()
    directory = suite.MARKDOWN_DIR.casefold()
    published = {name.casefold() for name in (suite.SUITE_README, suite.REPORT_HTML, suite.LEGACY_AUDIT_MARKDOWN)}
    return folded in published or folded == directory or folded.startswith(directory + "/")


def issue(path: str, rule: str, fix: str) -> dict:
    return {"field": path, "rule": rule, "fix": fix}


def core_scripts() -> Path:
    scripts = Path(__file__).resolve().parents[3] / "eval-author/scripts"
    if not scripts.is_dir():
        raise ValueError("Install the sibling eval-author skill to read task evidence")
    return scripts


def core_module():
    scripts = core_scripts()
    sys.path.insert(0, str(scripts))
    return load_module("audit_verifier_evidence", scripts / "audit_verifier_evidence.py")


def suite_report_module():
    """The core skill's suite report, which owns the report locations; audit_spec has its own report module."""
    return load_module("eval_author_suite_report", core_scripts() / "report.py")


def local(repo: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if (
        relative.is_absolute()
        or name == "."
        or relative.as_posix() != name
        or any(part in {"..", "~"} for part in relative.parts)
        or any(char in name for char in ("\\", "\n", "\r", "\x00"))
        or ":" in relative.parts[0]
    ):
        raise ValueError("Use a canonical repository-relative path")
    path = repo / name
    if any(parent.is_symlink() for parent in (path, *path.parents)):
        raise ValueError("Source paths must not traverse symlinks")
    if not path.resolve().is_relative_to(repo):
        raise ValueError("Source path is outside the repository")
    return path


def read_bytes(path: Path, *, max_bytes: int = MAX_BYTES) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError(f"Select a regular file of at most {max_bytes} bytes: {path}")
    return path.read_bytes()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def trace_max_bytes() -> int:
    return int(trace_loading_module().MAX_RECORD_BYTES)


def sha_file(path: Path, *, max_bytes: int = MAX_BYTES) -> str:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
        raise ValueError(f"Select a regular file of at most {max_bytes} bytes: {path}")
    digest = hashlib.sha256()
    read_total = 0
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            read_total += len(chunk)
            if read_total > max_bytes:
                raise ValueError(f"Select a regular file of at most {max_bytes} bytes: {path}")
            digest.update(chunk)
    return digest.hexdigest()


def decode(data: bytes) -> dict:
    return decode_json_object(data, label="JSON", error_cls=ValueError)


def shape_errors(content: dict) -> list[dict]:
    from jsonschema import Draft202012Validator, FormatChecker

    schema = json.loads(SCHEMA_PATH.read_text())
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    return [
        issue(
            "content" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error.absolute_path),
            "schema",
            error.message,
        )
        for error in sorted(validator.iter_errors(content), key=lambda e: (str(list(e.absolute_path)), e.message))
    ]


def prose_fields(content: Any, schema: dict | None = None, path: str = "content", *, visible_only: bool = False):
    root = json.loads(SCHEMA_PATH.read_text())

    def walk(value, node, location):
        if "$ref" in node:
            node = {**root["$defs"][node["$ref"].split("/")[-1]], **node}
        if visible_only and node.get("x-report-visible") is False:
            return
        if node.get("x-prose") and isinstance(value, str):
            yield location, value
        elif isinstance(value, dict):
            for key, item in value.items():
                yield from walk(item, node.get("properties", {}).get(key, {}), location + "." + key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from walk(item, node.get("items", {}), f"{location}[{index}]")
        elif value is not None:
            for branch in node.get("anyOf", []):
                if branch.get("type") != "null":
                    yield from walk(value, branch, location)

    yield from walk(content, schema or root, path)


def prose_warnings(content: dict) -> list[dict]:
    pattern = re.compile(r"\b(?:delve|leverage|foster|it's worth noting|bottom line|grader|test case)\b", re.I)
    return [
        issue(path, "prose", f"Replace {match.group()!r} with direct wording or the report's defined term")
        for path, value in prose_fields(content)
        for match in pattern.finditer(value)
    ]


@dataclass
class Content:
    repo: Path
    path: Path
    data: dict
    digest: str
    paths: dict[str, Path] = field(default_factory=dict)
    values: dict[str, dict] = field(default_factory=dict)
    sources: dict[str, dict] = field(default_factory=dict)
    tasks: dict[str, dict] = field(default_factory=dict)
    spec: dict = field(default_factory=dict)
    aggregate: dict | None = None
    code_provenance: dict | None = None
    controls: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    provenance: dict[str, list[Assessment]] = field(default_factory=dict)

    def source(self, identifier: str) -> Path:
        if identifier not in self.paths:
            raise ValueError(f"Unknown saved source {identifier!r}")
        return self.paths[identifier]

    def result(self) -> dict:
        return {
            "valid": True,
            "validator_version": VERSION,
            "content_sha256": self.digest,
            "warnings": self.warnings,
            "bindings": [
                {"path": row["path"], "digest": row["sha256"], "kind": "task" if row["kind"] == "task" else "file"}
                for row in self.data["sources"]
            ],
            "evidence": [
                {"path": str(self.path.relative_to(self.repo)), "digest": self.digest},
                *[{"path": row["path"], "digest": row["sha256"]} for row in self.data["sources"]],
            ],
        }


def relative_to_repo(repo: Path, path: Path) -> str:
    """Resolve only the repository prefix, so a symlinked repo path still works and in-repo symlinks stay visible."""
    if not path.is_absolute():
        return path.as_posix()
    for base in (path, *path.parents):
        if base.exists() and base.resolve() == repo:
            return path.relative_to(base).as_posix()
    return path.relative_to(repo).as_posix()


def load(path: Path, repo: Path, *, lint: bool = False) -> Content:
    repo = repo.resolve(strict=True)
    try:
        path = local(repo, relative_to_repo(repo, path))
        raw = read_bytes(path)
        data = decode(raw)
    except (OSError, ValueError) as exc:
        raise ContentError([issue("content", "read", str(exc))]) from exc
    errors = shape_errors(data)
    if errors:
        raise ContentError(errors)
    model = Content(repo, path, data, sha(raw))
    errors = _sources(model)
    if errors:
        raise ContentError(errors)
    errors = _references(model)
    if errors:
        raise ContentError(errors)
    if lint:
        model.warnings.extend(prose_warnings(data))
    return model


def _sources(model: Content) -> list[dict]:
    errors = []
    seen_paths = set()
    for index, row in enumerate(model.data["sources"]):
        field_path = f"content.sources[{index}]"
        try:
            if row["id"] in model.sources or row["path"] in seen_paths:
                raise ValueError("Source IDs and paths must be unique")
            model.sources[row["id"]] = row
            seen_paths.add(row["path"])
            source = local(model.repo, row["path"])
            if is_published_path(row["path"]):
                raise ValueError(
                    "Generated suite reports cannot be source evidence: publishing the audit rewrites them. "
                    "Remove this source and cite the underlying tasks, runs, receipts, or measurements; "
                    "state findings in report-content.json"
                )
            if row["kind"] == "task":
                actual = core_module().task_evidence.task_digest(source)
            elif (
                row["kind"] in {"run", "document"}
                and not source.is_symlink()
                and source.is_file()
                and source.stat().st_size > MAX_BYTES
            ):
                # Large traces up to trace_loading.MAX_RECORD_BYTES bind by streaming digest without JSON decode.
                actual = sha_file(source, max_bytes=trace_max_bytes())
            else:
                raw = read_bytes(source)
                actual = sha(raw)
                if row["kind"] in {"receipt", "manifest", "measurement", "code_provenance", "run"}:
                    model.values[row["id"]] = decode(raw)
            if actual != row["sha256"]:
                raise ValueError("Saved source bytes changed. Review the change and update its digest")
            model.paths[row["id"]] = source
        except (OSError, ValueError) as exc:
            errors.append(issue(field_path, "source_binding", str(exc)))
    if errors:
        return errors
    try:
        audit_id = model.data["inputs"]["audit"]
        _kind(model, audit_id, "audit")
        # Bound audit sources must be selected before its loader follows their paths.
        import yaml
        from _markdown import extract_schema_block

        spec_path = model.source(audit_id)
        try:
            unvalidated = yaml.safe_load(extract_schema_block(spec_path))
        except yaml.YAMLError as exc:
            raise ValueError(f"Audit YAML does not parse: {exc}") from exc
        if not isinstance(unvalidated, dict) or not isinstance(unvalidated.get("sources", []), list):
            raise ValueError("Audit specification must be an object with a source list")
        unvalidated = validate_audit_spec(unvalidated)
        for source in unvalidated.get("sources", []):
            if source.get("sha256"):
                selected = (spec_path.parent / source["path"]).resolve()
                if selected not in model.paths.values():
                    raise ValueError(f"Select the audit's bound source before reading it: {source['path']}")
        model.spec = load_audit_spec(spec_path)
        if model.data["inputs"]["ethos"] is not None:
            _kind(model, model.data["inputs"]["ethos"], "ethos")
        measurement = model.data["inputs"]["measurement"]
        if measurement is not None:
            _kind(model, measurement, "measurement")
            _measurement(model, measurement)
        code_provenance = model.data["inputs"].get("code_provenance")
        if code_provenance is not None:
            _kind(model, code_provenance, "code_provenance")
            _code_provenance(model, code_provenance)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append(issue("content.inputs", "source_binding", str(exc)))
    return errors


def _kind(model: Content, identifier: str, kind: str):
    model.source(identifier)
    if model.sources[identifier]["kind"] != kind:
        raise ValueError(f"Source {identifier!r} must have kind {kind!r}")


def _measurement(model: Content, identifier: str):
    aggregate = model.values[identifier]
    path = model.source(identifier)
    binding = aggregate.get("binding")
    if not binding:
        raise ValueError("Unbound measurement report. Re-measure and aggregate before rendering current coverage")
    artifact_map = binding.get("artifacts", {})

    def selected(original: str) -> Path:
        candidate = (path.parent / artifact_map[original]) if original in artifact_map else Path(original)
        if not candidate.is_absolute():
            candidate = model.repo / candidate
        candidate = candidate.resolve()
        if candidate not in model.paths.values():
            raise ValueError(f"Select the bound measurement source before reading it: {candidate}")
        return candidate

    if selected(aggregate["audit"]["path"]) != model.source(model.data["inputs"]["audit"]):
        raise ValueError("Coverage measurements reference a different audit specification")
    for entry in binding["inputs"]:
        payload = decode(read_bytes(selected(entry["path"])))
        selected(payload["subject"]["trace"])
        for judgment in payload.get("binding", {}).get("judgments", []):
            selected(judgment["path"])
    module = load_module("audit_content_aggregation", Path(__file__).with_name("report.py"))
    module.verify_existing(path)
    model.aggregate = aggregate
    if aggregate.get("warnings"):
        model.warnings.append(
            issue("content.inputs.measurement", "measurement_warning", "Review the aggregate's warnings")
        )


def agent_measurement_inputs(model: Content) -> list[dict]:
    report = model.aggregate
    if report is None or "agent_under_test" not in report.get("coverage_by_evidence_class", {}):
        return []
    # The aggregate's agent bucket also folds in unlabeled inputs.
    return [row for row in report["input_reports"] if row["subject"].get("evidence_class") == "agent_under_test"]


def _code_provenance(model: Content, identifier: str):
    report = model.values[identifier]
    path = model.source(identifier)
    module = load_module("audit_content_code_provenance", Path(__file__).with_name("code_provenance.py"))
    module._validate_report(report)
    binding = report["binding"]
    artifacts = binding.get("artifacts", {})
    report_parent = path.parent

    def check_selected(original: str) -> Path:
        resolved = module._resolve_mapped_artifact(
            original, base=report_parent, artifacts=artifacts, label="bound provenance artifact"
        )
        if not resolved.is_relative_to(model.repo):
            raise ValueError("Code provenance artifacts must stay inside the repository")
        checked = local(model.repo, resolved.relative_to(model.repo).as_posix())
        if checked not in model.paths.values():
            raise ValueError(f"Select the bound code provenance source before reading it: {checked}")
        return checked

    for mapped_key in artifacts:
        check_selected(mapped_key)
    for entry in binding["sources"] + report["sources"]:
        check_selected(entry["path"])
    for entry in binding["traces"]:
        check_selected(entry["path"])
    for entry in report["traces"]:
        check_selected(entry["subject"]["trace"])
    if "coverage_report" in binding:
        check_selected(binding["coverage_report"]["path"])
    if "coverage_report" in report:
        resolved_cov = check_selected(report["coverage_report"]["path"])
        if model.aggregate is None:
            raise ValueError("Code provenance report binds a coverage report, so inputs.measurement must select it")
        if resolved_cov != model.source(model.data["inputs"]["measurement"]):
            raise ValueError("Code provenance report references a different coverage measurement report")
    module.verify_existing(path)
    model.code_provenance = report
    if report.get("warnings"):
        model.warnings.append(
            issue(
                "content.inputs.code_provenance",
                "code_provenance_warning",
                "Review the provenance probe's warnings",
            )
        )


def trace_path(model: Content, entry: dict) -> Path:
    """Resolve a measured input's trace through the aggregate's artifact map."""
    if model.aggregate is None:
        raise ValueError("Resolve a trace only after the measurement aggregate is loaded")
    aggregate_path = model.source(model.data["inputs"]["measurement"])
    artifacts = model.aggregate["binding"].get("artifacts", {})
    original = entry["subject"]["trace"]
    path = aggregate_path.parent / artifacts[original] if original in artifacts else Path(original)
    if not path.is_absolute():
        path = model.repo / path
    return path.resolve()


def _references(model: Content) -> list[dict]:
    errors: list[dict] = []
    data = model.data
    items = {row["name"]: row for row in model.spec["items"]}
    findings = {row["id"]: row for row in data["findings"]}
    runs = {row["id"]: row for row in data["runs"]}
    ids = set()

    def unique(value: str):
        if value in ids:
            raise ValueError(f"Duplicate stable ID {value!r}")
        ids.add(value)

    def known(values, mapping):
        for value in values:
            if value not in mapping:
                raise ValueError(f"Unknown reference {value!r}")

    def check(path, action):
        try:
            action()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(issue(path, "reference", str(exc)))

    def task(row):
        unique(row["id"])
        _kind(model, row["source"], "task")
        if row["revision"] != model.sources[row["source"]]["sha256"]:
            raise ValueError("Task revision must match the selected task source")
        known(row["run_ids"], runs)
        model.tasks[row["id"]] = row

    for index, row in enumerate(data["tasks"]):
        check(f"content.tasks[{index}]", lambda row=row: task(row))
    for index, row in enumerate(data["runs"]):

        def run(row=row):
            unique(row["id"])
            known([row["task_id"]], model.tasks)
            _kind(model, row["source"], "run")
            if row["source"] in model.values:
                native = model.values[row["source"]]
            else:
                native = decode(read_bytes(model.source(row["source"]), max_bytes=trace_max_bytes()))
            aliases = []
            if model.aggregate is not None:
                for entry in model.aggregate["input_reports"]:
                    if trace_path(model, entry) == model.source(row["source"]):
                        aliases.append(entry["subject"]["run_id"])
            if row["id"] not in {native.get("id"), native.get("session_id"), *aliases}:
                raise ValueError("Run ID must match the saved native run or ATIF session identity")
            if row["id"] not in model.tasks[row["task_id"]]["run_ids"]:
                raise ValueError("Task and run references must agree")

        check(f"content.runs[{index}]", run)
    mapped = [row["item"] for row in data["task_mappings"]]
    if len(mapped) != len(set(mapped)) or set(mapped) != set(items):
        errors.append(
            issue(
                "content.task_mappings", "item_coverage", "Map every declared audit item exactly once, with no extras"
            )
        )
    for index, row in enumerate(data["task_mappings"]):

        def mapping(row=row):
            unique(row["id"])
            known([row["item"]], items)
            known(row["evidence"], model.paths)
            task_ids = [ref["task_id"] for ref in row["tasks"]]
            known(task_ids, model.tasks)
            if len(set(task_ids)) != len(task_ids):
                raise ValueError("Map a task to an item only once")

        check(f"content.task_mappings[{index}]", mapping)
    for index, row in enumerate(data["findings"]):

        def finding(row=row):
            unique(row["id"])
            known(row["evidence"], model.paths)
            known(row["items"], items)
            for ref in row["tasks"]:
                known([ref["task_id"]], model.tasks)
                task = model.tasks[ref["task_id"]]
                current = ref["revision"] == task["revision"]
                historical = any(
                    value.get("task_sha256") == ref["revision"]
                    and _manifest_task(model, value) == model.source(task["source"])
                    for identifier, value in model.values.items()
                    if model.sources[identifier]["kind"] == "manifest"
                )
                if not current and not historical:
                    raise ValueError("Finding task revision needs the current task or a selected historical manifest")
            if row["basis"] == "executed_control" and not any(
                model.sources[ref]["kind"] == "receipt" for ref in row["evidence"]
            ):
                raise ValueError("An executed-control finding requires a saved receipt")
            if row["category"] == "missing_task" and row["status"] != "confirmed":
                raise ValueError(
                    "A missing-task finding must be confirmed; record an unproven or resolved gap elsewhere"
                )
            if row["category"] == "verifier_cheating" and not row["tasks"]:
                raise ValueError("A verifier cheating finding must identify an affected task revision")
            if row["advisory"] is not None and (row["category"] != "verifier_cheating" or row["status"] == "unproven"):
                raise ValueError("Advisory prose requires a confirmed or resolved verifier cheating finding")

        check(f"content.findings[{index}]", finding)
    orders = [row["order"] for row in data["recommendations"]]
    if orders != sorted(set(orders)):
        errors.append(issue("content.recommendations", "recommendation_order", "Use unique increasing order values"))
    for index, row in enumerate(data["recommendations"]):

        def recommendation(row=row):
            unique(row["id"])
            known([row["finding_id"]], findings)
            known(row["items"], items)
            if row.get("details") is not None and row["proposed_task"] is None:
                raise ValueError("Details describe a proposed task, so a recommendation with details needs one")
            if row["action"] in {"new_task", "revise_task"} and row["proposed_task"] is None:
                raise ValueError("A task proposal needs its concrete scenario and verifier requirements")
            if follow := row.get("follow_through"):
                known(follow["evidence"], model.paths)
                if follow["status"] == "implemented" and not follow["evidence"]:
                    raise ValueError("Implemented follow-through requires bound evidence of the change")

        check(f"content.recommendations[{index}]", recommendation)
    for index, row in enumerate(data["scope_notes"]):
        check(f"content.scope_notes[{index}].evidence", lambda row=row: known(row["evidence"], model.paths))
    for index, row in enumerate(data["verifier_review"]["checks"]):

        def review_check(row=row):
            unique(row["id"])
            known([row["task_id"]], model.tasks)
            known([row["definition"]], model.paths)
            known(row["finding_ids"], findings)
            if row["receipt"] is not None:
                _kind(model, row["receipt"], "receipt")
            if row["applicability"] == "not_applicable" and row["receipt"] is not None:
                raise ValueError("A not-applicable check cannot claim an executed receipt")

        check(f"content.verifier_review.checks[{index}]", review_check)
    if not errors:
        check("content.verifier_review", lambda: _controls(model))
    if not errors and model.tasks:
        excluded_by_task: dict[str, set[str]] = {}
        for index, row in enumerate(data["tasks"]):
            check(
                f"content.tasks[{index}].provenance_selection",
                lambda row=row: _task_provenance(model, row, excluded_by_task),
            )
        if not errors:
            _retain_excluded_controls(model, excluded_by_task)
    for path, value in prose_fields(data, visible_only=True):
        for match in FINDING_REFERENCE.finditer(value):
            if match[1] not in findings:
                errors.append(
                    issue(
                        path,
                        "unknown_finding_reference",
                        f"{match[0]} does not match a finding ID. Use the ID of an existing finding or remove the reference",
                    )
                )
    return errors


def _task_provenance(model: Content, task: dict, excluded_by_task: dict[str, set[str]]) -> None:
    from provenance import assess_task

    task_path = model.sources[task["source"]]["path"]
    excluded = excluded_by_task.setdefault(task_path, set())
    model.provenance[task["id"]] = assess_task(model, task, excluded_controls=excluded)


def _retain_excluded_controls(model: Content, excluded_by_task: dict[str, set[str]]) -> None:
    for row in model.controls:
        excluded = excluded_by_task.get(row.get("task"))
        if (
            excluded
            and row["classification"] in {"passed", "failed_control", "false_rejection"}
            and (row["path"] in excluded or row.get("result") in excluded)
        ):
            row.update(
                classification="stale",
                historical_classification=row["classification"],
                reason="Material sources changed after this control ran",
                provenance_excluded=True,
            )


def _manifest_task(model: Content, value: dict) -> Path | None:
    name = value.get("task_dir")
    if not isinstance(name, str):
        return None
    path = Path(name)
    if path.is_absolute():
        # A manifest saved before the repository was copied or moved names the earlier location.
        return core_module().Review(model.repo, []).relocated(path).resolve()
    return (model.repo / path).resolve()


def finding_controls(model: Content, finding: dict) -> list[dict]:
    receipts = {
        model.sources[identifier]["path"]
        for identifier in finding["evidence"]
        if model.sources[identifier]["kind"] == "receipt"
    }
    task_revisions = {
        (model.sources[model.tasks[ref["task_id"]]["source"]]["path"], ref["revision"]) for ref in finding["tasks"]
    }
    return [
        row
        for row in model.controls
        if row["path"] in receipts and (row.get("task"), row.get("task_revision")) in task_revisions
    ]


def _controls(model: Content):
    if not model.tasks:
        return
    core = core_module()
    task_paths = [model.source(task["source"]) for task in model.tasks.values()]
    review = core.Review(model.repo, list(model.paths.values()))
    selected = set(task_paths)
    for identifier, source in model.sources.items():
        if source["kind"] == "receipt":
            model.controls.append(
                core.inspect_receipt(
                    review, model.source(identifier), model.values[identifier], selected, verify_historical=True
                )
            )
        elif source["kind"] == "manifest":
            review.manifests[model.source(identifier)] = model.values[identifier]
    for path, manifest in list(review.manifests.items()):
        model.controls.extend(core.inspect_manifest(review, path, manifest, selected, model.controls))
    for task in task_paths:
        relative = task.relative_to(model.repo).as_posix()
        if not any(row.get("task") == relative and row["classification"] != "agent_run" for row in model.controls):
            model.controls.append(
                {
                    "task": relative,
                    "path": relative,
                    "classification": "unproven",
                    "reason": "No supported control receipts found for this task",
                }
            )
    model.evidence = [{"path": path, "digest": digest} for path, digest in sorted(review.evidence.items())]
    for record in model.controls:
        failed = record["classification"] in {"failed_control", "false_rejection"} or record.get(
            "historical_classification"
        ) in {"failed_control", "false_rejection"}
        if not failed:
            continue
        explained = any(
            any(model.sources[identifier]["path"] == record["path"] for identifier in finding["evidence"])
            and any(
                model.sources[model.tasks[ref["task_id"]]["source"]]["path"] == record.get("task")
                and ref["revision"] == record.get("task_revision")
                for ref in finding["tasks"]
            )
            for finding in model.data["findings"]
        )
        if not explained:
            raise ValueError(f"Add an explained finding tied to the task revision and receipt {record['path']}")
    for check in model.data["verifier_review"]["checks"]:
        if check["receipt"] is not None:
            path = model.sources[check["receipt"]]["path"]
            task_path = model.sources[model.tasks[check["task_id"]]["source"]]["path"]
            if not any(row.get("path") == path and row.get("task") == task_path for row in model.controls):
                raise ValueError(f"Check {check['id']} receipt belongs to a different task")
    for finding in model.data["findings"]:
        if (
            finding["category"] != "verifier_cheating"
            or finding["basis"] != "executed_control"
            or finding["status"] == "unproven"
        ):
            continue
        if not any(
            row["classification"] == "failed_control"
            or row["classification"] == "stale"
            and row.get("historical_classification") == "failed_control"
            for row in finding_controls(model, finding)
        ):
            raise ValueError(f"Finding {finding['id']} needs failed cheat-control evidence for its task revision")


def bind_code_provenance(
    content_path: Path,
    repo: Path,
    provenance_path: Path = Path(DEFAULT_CODE_PROVENANCE_PATH),
) -> dict:
    """Bind a verified code provenance report, its traces, and its sources into report-content.json."""
    resolved_repo = repo.resolve(strict=True)
    target_content = content_path if content_path.is_absolute() else resolved_repo / content_path
    if not target_content.resolve().is_relative_to(resolved_repo):
        raise ValueError("Report content path must stay inside the repository")
    rel_content = target_content.resolve().relative_to(resolved_repo).as_posix()
    local_content = local(resolved_repo, rel_content)

    target_prov = provenance_path if provenance_path.is_absolute() else resolved_repo / provenance_path
    if not target_prov.resolve().is_relative_to(resolved_repo):
        raise ValueError("Code provenance report must stay inside the repository")
    rel_prov = target_prov.resolve().relative_to(resolved_repo).as_posix()
    local_prov = local(resolved_repo, rel_prov)

    module = load_module("audit_content_code_provenance", Path(__file__).with_name("code_provenance.py"))
    module.verify_existing(local_prov)
    prov_raw = read_bytes(local_prov)
    prov_report = decode(prov_raw)
    binding = prov_report["binding"]
    artifacts = binding.get("artifacts", {})
    prov_parent = local_prov.parent

    def repo_relative(original: str) -> tuple[str, Path]:
        resolved = module._resolve_mapped_artifact(
            original, base=prov_parent, artifacts=artifacts, label="bound provenance artifact"
        )
        if not resolved.is_relative_to(resolved_repo):
            raise ValueError("Code provenance artifacts must stay inside the repository")
        rel = resolved.relative_to(resolved_repo).as_posix()
        return rel, local(resolved_repo, rel)

    required: list[tuple[str, str, Path]] = [(rel_prov, "code_provenance", local_prov)]
    seen_req: set[str] = {rel_prov}

    def add_required(original: str, kind: str) -> str:
        rel, checked = repo_relative(original)
        if rel not in seen_req:
            seen_req.add(rel)
            required.append((rel, kind, checked))
        return rel

    for entry in binding["traces"]:
        add_required(entry["path"], "run")
    for entry in prov_report["traces"]:
        add_required(entry["subject"]["trace"], "run")
    for entry in binding["sources"] + prov_report["sources"]:
        add_required(entry["path"], "document")
    cov_rel: str | None = None
    cov_checked: Path | None = None
    if "coverage_report" in binding:
        cov_rel, cov_checked = repo_relative(binding["coverage_report"]["path"])
    if "coverage_report" in prov_report:
        cov_rel, cov_checked = repo_relative(prov_report["coverage_report"]["path"])

    original_bytes = read_bytes(local_content)
    data = decode(original_bytes)
    sources: list[dict] = list(data.get("sources", []))
    by_path = {row["path"]: row for row in sources if isinstance(row, dict) and "path" in row}
    by_id = {row["id"]: row for row in sources if isinstance(row, dict) and "id" in row}
    used_ids = set(by_id)
    next_index = 1

    inputs = dict(data.get("inputs", {}))
    if cov_rel is not None and cov_checked is not None:
        measurement_id = inputs.get("measurement")
        if measurement_id is None:
            raise ValueError(
                f"This code provenance report binds a coverage report ({cov_rel}), "
                "but report-content.json has inputs.measurement unset. Bind the coverage measurement report "
                "and its inputs in report-content.json first, then rerun --bind-code-provenance."
            )
        measurement_row = by_id.get(measurement_id)
        measurement_path = None
        if measurement_row is not None and isinstance(measurement_row.get("path"), str):
            try:
                measurement_path = local(resolved_repo, measurement_row["path"])
            except ValueError:
                measurement_path = None
        if measurement_path != cov_checked:
            raise ValueError(
                f"This code provenance report binds {cov_rel}, which does not match inputs.measurement in "
                "report-content.json."
            )

    def _collect_referenced_ids(node: Any, known: set[str], found: set[str]) -> None:
        if isinstance(node, str):
            if node in known:
                found.add(node)
        elif isinstance(node, list):
            for item in node:
                _collect_referenced_ids(item, known, found)
        elif isinstance(node, dict):
            for item in node.values():
                _collect_referenced_ids(item, known, found)

    referenced_ids: set[str] = set()
    for section_key, section_value in data.items():
        if section_key == "sources":
            continue
        if section_key == "inputs" and isinstance(section_value, dict):
            filtered_inputs = {k: v for k, v in section_value.items() if k != "code_provenance"}
            _collect_referenced_ids(filtered_inputs, used_ids, referenced_ids)
        else:
            _collect_referenced_ids(section_value, used_ids, referenced_ids)

    protected_paths: set[Path] = set()
    audit_id = inputs.get("audit")
    if isinstance(audit_id, str) and audit_id in by_id:
        audit_row = by_id[audit_id]
        if isinstance(audit_row.get("path"), str):
            try:
                import yaml
                from _markdown import extract_schema_block

                spec_path = local(resolved_repo, audit_row["path"])
                audit_doc = yaml.safe_load(extract_schema_block(spec_path))
                if isinstance(audit_doc, dict) and isinstance(audit_doc.get("sources"), list):
                    for src_entry in audit_doc["sources"]:
                        if (
                            isinstance(src_entry, dict)
                            and src_entry.get("sha256")
                            and isinstance(src_entry.get("path"), str)
                        ):
                            protected_paths.add((spec_path.parent / src_entry["path"]).resolve())
            except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
                pass
    measurement_id = inputs.get("measurement")
    if isinstance(measurement_id, str) and measurement_id in by_id:
        meas_row = by_id[measurement_id]
        if isinstance(meas_row.get("path"), str):
            try:
                meas_path = local(resolved_repo, meas_row["path"])
                agg = decode(read_bytes(meas_path))
                agg_binding = agg.get("binding") or {}
                agg_artifacts = agg_binding.get("artifacts", {})

                def _resolve_meas(original: str, base: Path = meas_path.parent, amap: dict = agg_artifacts) -> Path:
                    cand = (base / amap[original]) if original in amap else Path(original)
                    if not cand.is_absolute():
                        cand = resolved_repo / cand
                    return cand.resolve()

                if isinstance(agg.get("audit"), dict) and isinstance(agg["audit"].get("path"), str):
                    protected_paths.add(_resolve_meas(agg["audit"]["path"]))
                for entry in agg_binding.get("inputs", []):
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                        continue
                    cov_file = _resolve_meas(entry["path"])
                    protected_paths.add(cov_file)
                    if cov_file.is_file() and not cov_file.is_symlink():
                        payload = decode(read_bytes(cov_file))
                        p_artifacts = (payload.get("binding") or {}).get("artifacts", {})
                        subj = payload.get("subject") or {}
                        if isinstance(subj.get("trace"), str):
                            protected_paths.add(_resolve_meas(subj["trace"], cov_file.parent, p_artifacts))
                            protected_paths.add(_resolve_meas(subj["trace"], meas_path.parent, agg_artifacts))
                        for judgment in (payload.get("binding") or {}).get("judgments", []):
                            if isinstance(judgment, dict) and isinstance(judgment.get("path"), str):
                                protected_paths.add(_resolve_meas(judgment["path"], cov_file.parent, p_artifacts))
                                protected_paths.add(_resolve_meas(judgment["path"], meas_path.parent, agg_artifacts))
            except (OSError, ValueError, KeyError, TypeError):
                pass

    def _is_protected_path(row_path: Any) -> bool:
        if not isinstance(row_path, str):
            return False
        try:
            return (resolved_repo / row_path).resolve() in protected_paths
        except OSError:
            return False

    required_paths = {rel for rel, _, _ in required}
    prev_prov_id = inputs.get("code_provenance")
    if prev_prov_id is not None:
        # Drop orphaned rows owned by a previous provenance bind when nothing else cites them by ID or path.
        sources = [
            row
            for row in sources
            if not (
                isinstance(row, dict)
                and isinstance(row.get("id"), str)
                and (row["id"].startswith("S_CP_") or row["id"] == prev_prov_id)
                and row["id"] not in referenced_ids
                and row.get("path") not in required_paths
                and not _is_protected_path(row.get("path"))
            )
        ]
        by_path = {row["path"]: row for row in sources if isinstance(row, dict) and "path" in row}
        used_ids = {row["id"] for row in sources if isinstance(row, dict) and "id" in row}

    def allocate_id(preferred: str | None = None) -> str:
        nonlocal next_index
        if preferred is not None and preferred not in used_ids:
            used_ids.add(preferred)
            return preferred
        while True:
            candidate = f"S_CP_{next_index}"
            next_index += 1
            if candidate not in used_ids:
                used_ids.add(candidate)
                return candidate

    added_sources = 0
    for rel, kind, checked in required:
        digest = sha_file(checked, max_bytes=trace_max_bytes()) if kind == "run" else sha(read_bytes(checked))
        existing = by_path.get(rel)
        if existing is not None:
            if existing["path"] == rel_prov:
                existing["kind"] = "code_provenance"
                existing["sha256"] = digest
            elif existing.get("sha256") != digest:
                if existing["id"] in referenced_ids:
                    raise ValueError(
                        f"Source {existing['id']} ({rel}) changed on disk and is cited elsewhere in "
                        "report-content.json. Review the change and update its digest before rebinding "
                        "code provenance."
                    )
                existing["sha256"] = digest
            continue
        source_id = allocate_id("S_CODE_PROVENANCE" if kind == "code_provenance" else None)
        row = {"id": source_id, "kind": kind, "path": rel, "sha256": digest}
        sources.append(row)
        by_path[rel] = row
        added_sources += 1

    if len(sources) > MAX_SOURCES:
        raise ValueError(
            f"Binding code provenance requires {len(sources)} total sources in report-content.json, "
            f"which exceeds the {MAX_SOURCES}-source cap. Narrow --source to specific skill or prompt files "
            "and rerun code_provenance.py."
        )

    data["sources"] = sources
    inputs["code_provenance"] = by_path[rel_prov]["id"]
    data["inputs"] = inputs

    local_content.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        validated = load(local_content, resolved_repo)
    except Exception:
        local_content.write_bytes(original_bytes)
        raise
    return {
        **validated.result(),
        "code_provenance_source_id": by_path[rel_prov]["id"],
        "added_sources": added_sources,
        "total_sources": len(sources),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--content", type=Path, default=Path(CONTENT_PATH))
    parser.add_argument("--lint-prose", action="store_true")
    parser.add_argument("--source-digest", type=str, help="Read the digest of one selected repository-relative source")
    parser.add_argument("--task-tree", action="store_true", help="Use the native task revision digest")
    parser.add_argument(
        "--bind-code-provenance",
        nargs="?",
        const=DEFAULT_CODE_PROVENANCE_PATH,
        default=None,
        help=f"Bind a verified code provenance report and its inputs into report-content.json (default: {DEFAULT_CODE_PROVENANCE_PATH})",
    )
    args = parser.parse_args(argv)
    if args.task_tree and args.source_digest is None:
        parser.error("--task-tree requires --source-digest")
    if args.source_digest is not None and args.bind_code_provenance is not None:
        parser.error("--source-digest and --bind-code-provenance cannot be combined")
    try:
        if args.source_digest is not None:
            source = local(args.repo.resolve(strict=True), args.source_digest)
            digest = (
                core_module().task_evidence.task_digest(source)
                if args.task_tree
                else sha_file(source, max_bytes=trace_max_bytes())
            )
            result = {"valid": True, "path": args.source_digest, "sha256": digest}
        elif args.bind_code_provenance is not None:
            result = bind_code_provenance(args.content, args.repo, Path(args.bind_code_provenance))
        else:
            result = load(args.content, args.repo, lint=args.lint_prose).result()
    except ContentError as exc:
        print(json.dumps({"valid": False, "errors": exc.errors}, indent=2))
        return 1
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(json.dumps({"valid": False, "errors": [issue("content", "environment", str(exc))]}, indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
