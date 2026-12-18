#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Compare trace-authored tool-call code against declared agent sources."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, TypeAlias

if TYPE_CHECKING:
    from trace_ingest import Trace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _schema import AuditEnvironmentError, decode_json_object, load_module  # noqa: E402
from _values import EVIDENCE_CLASS_ORDER, optional_string  # noqa: E402
from measurements.trace_tools import iter_tool_spans  # noqa: E402


def _load_sibling(module_name: str, filename: str) -> Any:
    """Load an audit_spec sibling by path so other skills' measure.py or report.py cannot shadow it."""
    return load_module(module_name, Path(__file__).with_name(filename), error_cls=AuditEnvironmentError)


def _measure_module() -> Any:
    return _load_sibling("audit_spec_measure", "measure.py")


def _report_module() -> Any:
    return _load_sibling("audit_spec_report", "report.py")


JsonObject: TypeAlias = dict[str, Any]

PROVENANCE_SCHEMA = "nemo.eval_author.audit_provenance.v1"
SCHEMAS_DIR = Path(__file__).resolve().parents[2] / "schemas"
PROVENANCE_SCHEMA_PATH = SCHEMAS_DIR / "audit_provenance.schema.json"

DEFAULT_ARG_KEYS: tuple[str, ...] = (
    "cell_source",
    "cmd",
    "code",
    "command",
    "content",
    "diff",
    "file_content",
    "file_text",
    "macro",
    "new_str",
    "new_string",
    "patch",
    "program",
    "script",
    "source",
)


def _shared_max_trace_bytes() -> int:
    loader_path = Path(__file__).resolve().parents[3] / "eval-author" / "scripts" / "trace_loading.py"
    if loader_path.is_file():
        return int(
            load_module("eval_author_trace_loading", loader_path, error_cls=AuditEnvironmentError).MAX_RECORD_BYTES
        )
    return 128 * 1024 * 1024


DEFAULT_MIN_LINE_CHARS = 8
MAX_SOURCE_BYTES = 1_048_576
MAX_REPORT_BYTES = 8_000_000
MAX_TRACE_BYTES = _shared_max_trace_bytes()
MAX_SOURCE_FILES = 1_000
IGNORED_SOURCE_DIRS = frozenset({".git", "__pycache__"})

# Match common line-comment markers without skipping C preprocessor directives (#include, #define).
COMMENT_PREFIX = re.compile(r"^(?:#(?:\s|$|#)|//|/\*|\*/|--(?:\s|$))")
NEWLINE_RE = re.compile(r"\r\n|\r|\n")


class ProvenanceInputError(ValueError):
    """Raised when provenance inputs cannot be loaded or validated."""


class ProvenanceReportError(ValueError):
    """Raised when the generated provenance report fails validation."""


@dataclass(frozen=True)
class ProbeConfig:
    """Deterministic extraction and line-matching parameters."""

    arg_keys: tuple[str, ...] = DEFAULT_ARG_KEYS
    tools: tuple[str, ...] | None = None
    min_line_chars: int = DEFAULT_MIN_LINE_CHARS

    def to_json(self) -> JsonObject:
        return {
            "arg_keys": list(self.arg_keys),
            "tools": list(self.tools) if self.tools is not None else None,
            "min_line_chars": self.min_line_chars,
        }


@dataclass(frozen=True)
class SourceFile:
    """One readable declared agent source file (skill, prompt, or helper)."""

    label: str
    path: Path
    sha256: str
    total_lines: int
    non_trivial_lines: int
    indexed_lines: dict[str, tuple[int, ...]]
    indexed_non_trivial: dict[str, tuple[int, ...]]

    def to_json(self) -> JsonObject:
        return {
            "label": self.label,
            "path": str(self.path),
            "sha256": self.sha256,
            "total_lines": self.total_lines,
            "non_trivial_lines": self.non_trivial_lines,
        }


@dataclass(frozen=True)
class TraceTarget:
    """One trace selected for provenance probing."""

    trace_path: Path
    source_kind: str
    task_id: str
    run_id: str | None
    evidence_class: str | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class ExtractedArgument:
    """One code-bearing string extracted from a TOOL span input."""

    tool: str
    span_id: str
    tool_call_id: str | None
    trace_id: str | None
    arg_path: str
    text: str


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Report how much trace-authored tool-call code matches declared agent sources."
    )
    parser.add_argument(
        "--verify-existing",
        type=Path,
        help="Recompute and verify a bound provenance report without writing",
    )
    parser.add_argument(
        "--coverage-report",
        type=Path,
        help="Aggregate audit-coverage-report.json whose measured traces should be probed",
    )
    parser.add_argument(
        "--trace",
        type=Path,
        action="append",
        help="Trace file holding exactly one trace; repeatable",
    )
    parser.add_argument(
        "--trial-dir",
        type=Path,
        action="append",
        help="Harbor trial directory containing agent/trajectory.json; repeatable",
    )
    parser.add_argument(
        "--source-kind",
        choices=_measure_module().SOURCE_KINDS,
        help="Format of --trace inputs (default: atif); --trial-dir always reads agent/trajectory.json as atif",
    )
    parser.add_argument("--task-id", help="Task id for a single --trace or --trial-dir")
    parser.add_argument("--run-id", help="Run id for a single --trace or --trial-dir")
    parser.add_argument(
        "--evidence-class",
        choices=EVIDENCE_CLASS_ORDER,
        help="Optional evidence class stamp for direct --trace inputs",
    )
    parser.add_argument(
        "--source",
        type=Path,
        action="append",
        help="Declared agent source file or directory (skills, system prompt, helpers); repeatable",
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="Repository or project root used to format relative source labels (default: current working directory)",
    )
    parser.add_argument(
        "--tool",
        action="append",
        help="Restrict probing to TOOL spans with this tool name; repeatable",
    )
    parser.add_argument(
        "--arg-key",
        action="append",
        help="Override default code-bearing tool argument keys; repeatable",
    )
    parser.add_argument(
        "--min-line-chars",
        type=int,
        default=DEFAULT_MIN_LINE_CHARS,
        help=f"Minimum stripped character length for a non-trivial line (default: {DEFAULT_MIN_LINE_CHARS})",
    )
    parser.add_argument("--out", type=Path, help="Provenance report JSON file to write")
    parser.add_argument("--compact", action="store_true", help="Emit compact JSON")
    args = parser.parse_args(argv)

    try:
        if args.verify_existing is not None:
            binding = verify_existing(args.verify_existing)
            _print({"valid": True, "binding": binding}, compact=args.compact)
            return 0

        if args.out is None:
            raise ProvenanceInputError("--out is required unless --verify-existing is passed")
        if not args.source:
            raise ProvenanceInputError("pass at least one --source file or directory")

        _check_no_symlinks(args.out, label="--out")
        root = _resolve_root(args.root)
        config = _build_config(arg_keys=args.arg_key, tools=args.tool, min_line_chars=args.min_line_chars)
        sources, warnings = _collect_sources(args.source, root=root, min_line_chars=config.min_line_chars)
        targets, coverage_binding = _resolve_targets(args)
        report = build_report(
            targets=targets,
            sources=sources,
            config=config,
            warnings=warnings,
            coverage_report=coverage_binding,
        )
        _validate_report(report)
        _write_report(report, out=args.out, compact=args.compact)
    except AuditEnvironmentError as exc:
        _print({"valid": None, "written": False, "error_type": "environment", "error": str(exc)}, compact=args.compact)
        return 2
    except _measure_module().AuditTraceError as exc:
        _print({"valid": False, "written": False, "error_type": "trace", "error": str(exc)}, compact=args.compact)
        return 1
    except ProvenanceInputError as exc:
        _print({"valid": False, "written": False, "error_type": "input", "error": str(exc)}, compact=args.compact)
        return 1
    except ProvenanceReportError as exc:
        _print({"valid": False, "written": False, "error_type": "report", "error": str(exc)}, compact=args.compact)
        return 1

    summary: JsonObject = {
        "valid": True,
        "written": True,
        "provenance_report": str(args.out),
        "source_count": len(report["sources"]),
        "trace_count": report["summary"]["trace_count"],
        "warning_count": len(report["warnings"]),
        "summary": report["summary"],
    }
    _print(summary, compact=args.compact)
    return 0


def _decode_json_object(raw: bytes, *, label: str) -> JsonObject:
    return decode_json_object(raw, label=label, error_cls=ProvenanceInputError)


def _check_no_symlinks(path: Path, *, base: Path | None = None, label: str = "path") -> Path:
    """Reject symlinks at the target or any traversed parent before resolving the path."""
    if path.is_symlink():
        raise ProvenanceInputError(f"{label} must not be a symlink: {path}")
    if base is not None:
        resolved_base = base.resolve()
        if path.is_absolute():
            current: Path | None = None
            parts = path.parts
            if len(parts) >= len(resolved_base.parts) and parts[: len(resolved_base.parts)] == resolved_base.parts:
                current = resolved_base
                tail = parts[len(resolved_base.parts) :]
            else:
                tail = ()
        else:
            current = resolved_base
            tail = path.parts
        if current is not None:
            for part in tail:
                if part in ("", "."):
                    continue
                if part == "..":
                    current = current.parent
                else:
                    current = current / part
                    if current.is_symlink():
                        raise ProvenanceInputError(f"{label} must not traverse symlinks: {path}")
            return current.resolve()

    if not path.is_absolute():
        current = Path.cwd().resolve()
        for part in path.parts:
            if part in ("", "."):
                continue
            if part == "..":
                current = current.parent
            else:
                current = current / part
                if current.is_symlink():
                    raise ProvenanceInputError(f"{label} must not traverse symlinks: {path}")
        return current.resolve()

    # For absolute paths, inspect every component below top-level OS aliases (such as /var or /tmp on macOS).
    for ancestor in (path, *path.parents):
        if len(ancestor.parts) <= 2:
            break
        if ancestor.is_symlink():
            raise ProvenanceInputError(f"{label} must not traverse symlinks: {path}")
    return path.resolve()


def _resolve_root(root_arg: Path | None) -> Path:
    if root_arg is None:
        return Path.cwd().resolve()
    resolved = _check_no_symlinks(root_arg, label="--root")
    if not resolved.is_dir():
        raise ProvenanceInputError(f"--root must be an existing directory: {root_arg}")
    return resolved


def _read_bounded_bytes(path: Path, *, max_bytes: int, label: str, base: Path | None = None) -> tuple[Path, bytes]:
    resolved = _check_no_symlinks(path, base=base, label=label)
    try:
        st = os.lstat(resolved)
    except OSError as exc:
        raise ProvenanceInputError(f"could not access {label} at {path}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise ProvenanceInputError(f"{label} must be a regular file: {path}")
    if st.st_size > max_bytes:
        raise ProvenanceInputError(f"{label} exceeds {max_bytes} byte limit: {path}")
    try:
        return resolved, resolved.read_bytes()
    except OSError as exc:
        raise ProvenanceInputError(f"could not read {label} at {path}: {exc}") from exc


def _build_config(*, arg_keys: list[str] | None, tools: list[str] | None, min_line_chars: int) -> ProbeConfig:
    if min_line_chars < 1:
        raise ProvenanceInputError("--min-line-chars must be at least 1")
    keys = _normalize_names(arg_keys, flag="--arg-key") if arg_keys else DEFAULT_ARG_KEYS
    selected_tools = _normalize_names(tools, flag="--tool") if tools else None
    return ProbeConfig(arg_keys=keys, tools=selected_tools, min_line_chars=min_line_chars)


def _normalize_names(values: list[str], *, flag: str) -> tuple[str, ...]:
    cleaned: list[str] = []
    for raw in values:
        for part in raw.split(","):
            item = part.strip()
            if item:
                cleaned.append(item)
    if not cleaned:
        raise ProvenanceInputError(f"{flag} must include at least one non-empty name")
    return tuple(sorted(set(cleaned)))


def _is_non_trivial(stripped: str, *, min_line_chars: int) -> bool:
    if not stripped:
        return False
    if stripped.startswith(("```", "~~~")):
        return False
    if COMMENT_PREFIX.match(stripped):
        return False
    if len(stripped) < min_line_chars:
        return False
    return any(ch.isalnum() for ch in stripped)


def _split_newlines(text: str) -> list[str]:
    """Split text on CR, LF, and CRLF only so line numbers match editors and wc -l."""
    if not text:
        return []
    parts = NEWLINE_RE.split(text)
    if parts and parts[-1] == "":
        parts.pop()
    return parts


def _index_source_text(
    text: str, *, min_line_chars: int
) -> tuple[int, int, dict[str, tuple[int, ...]], dict[str, tuple[int, ...]]]:
    lines = _split_newlines(text)
    indexed: dict[str, list[int]] = {}
    indexed_nt: dict[str, list[int]] = {}
    non_trivial = 0
    for line_no, raw_line in enumerate(lines, 1):
        stripped = raw_line.strip()
        if not _is_non_trivial(stripped, min_line_chars=min_line_chars):
            continue
        indexed.setdefault(stripped, []).append(line_no)
        indexed_nt.setdefault(stripped, []).append(non_trivial)
        non_trivial += 1
    return (
        len(lines),
        non_trivial,
        {line: tuple(numbers) for line, numbers in indexed.items()},
        {line: tuple(indices) for line, indices in indexed_nt.items()},
    )


def _source_label(file_path: Path, *, root: Path, source_arg: Path) -> str:
    resolved_file = file_path.resolve()
    try:
        return resolved_file.relative_to(root).as_posix()
    except ValueError:
        pass
    resolved_arg = source_arg.resolve()
    if resolved_arg.is_dir():
        try:
            rel = resolved_file.relative_to(resolved_arg).as_posix()
            return f"{resolved_arg.name}/{rel}"
        except ValueError:
            pass
    return resolved_file.name


def _warning_path_label(raw_path: Path, *, root: Path, fallback: str) -> str:
    try:
        if raw_path.is_symlink():
            return (raw_path.parent.resolve() / raw_path.name).relative_to(root).as_posix()
        return raw_path.resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return raw_path.name or fallback


def _disambiguate_labels(entries: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """Disambiguate colliding labels using the shortest unique trailing path suffix."""
    counts: dict[str, int] = {}
    for label, _ in entries:
        counts[label] = counts.get(label, 0) + 1
    if all(count == 1 for count in counts.values()):
        return entries

    resolved_labels = [label for label, _ in entries]
    colliding = [index for index, (label, _) in enumerate(entries) if counts[label] > 1]
    parts_list = {index: [part for part in entries[index][1].parts if part not in ("", "/")] for index in colliding}
    for index in colliding:
        parts = parts_list[index]
        chosen = entries[index][0]
        for depth in range(2, len(parts) + 1):
            candidate = "/".join(parts[-depth:])
            others = {
                "/".join(parts_list[other][-depth:])
                for other in colliding
                if other != index and len(parts_list[other]) >= depth
            }
            if candidate not in others and candidate not in resolved_labels:
                chosen = candidate
                break
        resolved_labels[index] = chosen
    return [(resolved_labels[index], entries[index][1]) for index in range(len(entries))]


def _collect_sources(
    source_args: list[Path], *, root: Path, min_line_chars: int
) -> tuple[list[SourceFile], list[JsonObject]]:
    candidates: list[tuple[Path, Path]] = []
    seen_paths: set[Path] = set()
    warnings: list[JsonObject] = []
    truncated = False

    for raw_arg in source_args:
        resolved_arg = _check_no_symlinks(raw_arg, label="--source")
        if not resolved_arg.exists():
            raise ProvenanceInputError(f"source path does not exist: {raw_arg}")
        if resolved_arg.is_file():
            if resolved_arg not in seen_paths:
                if len(candidates) >= MAX_SOURCE_FILES:
                    truncated = True
                    warnings.append(
                        {
                            "kind": "source_file_limit_reached",
                            "path": _warning_path_label(resolved_arg, root=root, fallback=raw_arg.name),
                            "message": f"stopped scanning after {MAX_SOURCE_FILES} source files",
                        }
                    )
                    break
                seen_paths.add(resolved_arg)
                candidates.append((resolved_arg, resolved_arg))
            continue
        if not resolved_arg.is_dir():
            raise ProvenanceInputError(f"source path must be a regular file or directory: {raw_arg}")

        def _on_walk_error(error: OSError, origin: Path = resolved_arg) -> None:
            target = Path(error.filename) if error.filename else origin
            warnings.append(
                {
                    "kind": "skipped_unreadable_source",
                    "path": _warning_path_label(target, root=root, fallback=origin.name),
                    "message": f"could not read directory: {error.strerror or error}",
                }
            )

        for current, dirs, names in os.walk(resolved_arg, followlinks=False, onerror=_on_walk_error):
            base = Path(current)
            kept_dirs: list[str] = []
            for name in sorted(dirs):
                if name in IGNORED_SOURCE_DIRS:
                    continue
                dir_entry = base / name
                if dir_entry.is_symlink():
                    warnings.append(
                        {
                            "kind": "skipped_symlink_source",
                            "path": _warning_path_label(dir_entry, root=root, fallback=name),
                            "message": "skipped symlinked source directory",
                        }
                    )
                    continue
                kept_dirs.append(name)
            dirs[:] = kept_dirs
            for name in sorted(names):
                entry = base / name
                if entry.is_symlink():
                    warnings.append(
                        {
                            "kind": "skipped_symlink_source",
                            "path": _warning_path_label(entry, root=root, fallback=name),
                            "message": "skipped symlinked source file",
                        }
                    )
                    continue
                try:
                    st = os.lstat(entry)
                except OSError as exc:
                    warnings.append(
                        {
                            "kind": "skipped_unreadable_source",
                            "path": _warning_path_label(entry, root=root, fallback=name),
                            "message": f"could not stat source: {exc}",
                        }
                    )
                    continue
                if not stat.S_ISREG(st.st_mode):
                    warnings.append(
                        {
                            "kind": "skipped_unreadable_source",
                            "path": _warning_path_label(entry, root=root, fallback=name),
                            "message": "skipped non-regular source file",
                        }
                    )
                    continue
                resolved = entry.resolve()
                if resolved in seen_paths:
                    continue
                if len(candidates) >= MAX_SOURCE_FILES:
                    truncated = True
                    break
                seen_paths.add(resolved)
                candidates.append((resolved, resolved_arg))
            if truncated:
                break
        if truncated:
            warnings.append(
                {
                    "kind": "source_file_limit_reached",
                    "path": _warning_path_label(resolved_arg, root=root, fallback=raw_arg.name),
                    "message": f"stopped scanning after {MAX_SOURCE_FILES} source files",
                }
            )
            break

    labeled = _disambiguate_labels(
        [(_source_label(resolved, root=root, source_arg=origin), resolved) for resolved, origin in candidates]
    )

    sources: list[SourceFile] = []
    for final_label, resolved in labeled:
        source = _load_source_file(resolved, label=final_label, min_line_chars=min_line_chars, warnings=warnings)
        if source is not None:
            sources.append(source)

    sources.sort(key=lambda item: (item.label, str(item.path)))
    if not sources:
        raise ProvenanceInputError("no readable UTF-8 text source files found in --source inputs")
    return sources, warnings


def _load_source_file(
    path: Path,
    *,
    label: str,
    min_line_chars: int,
    warnings: list[JsonObject] | None = None,
    base: Path | None = None,
) -> SourceFile | None:
    resolved = _check_no_symlinks(path, base=base, label=f"source {label}")
    try:
        st = os.lstat(resolved)
    except OSError as exc:
        if warnings is None:
            raise ProvenanceInputError(f"could not stat source file {label}: {exc}") from exc
        warnings.append(
            {"kind": "skipped_unreadable_source", "path": label, "message": f"could not read source: {exc}"}
        )
        return None
    if not stat.S_ISREG(st.st_mode):
        if warnings is None:
            raise ProvenanceInputError(f"source must be a regular file: {label}")
        warnings.append({"kind": "skipped_unreadable_source", "path": label, "message": "skipped non-regular file"})
        return None
    if st.st_size > MAX_SOURCE_BYTES:
        if warnings is None:
            raise ProvenanceInputError(f"source file exceeds {MAX_SOURCE_BYTES} bytes: {label}")
        warnings.append(
            {
                "kind": "skipped_oversized_source",
                "path": label,
                "message": f"file size {st.st_size} exceeds {MAX_SOURCE_BYTES} byte limit",
            }
        )
        return None
    try:
        raw = resolved.read_bytes()
    except OSError as exc:
        if warnings is None:
            raise ProvenanceInputError(f"could not read source file {label}: {exc}") from exc
        warnings.append(
            {"kind": "skipped_unreadable_source", "path": label, "message": f"could not read source: {exc}"}
        )
        return None
    if b"\x00" in raw:
        if warnings is None:
            raise ProvenanceInputError(f"source file appears binary: {label}")
        warnings.append({"kind": "skipped_binary_source", "path": label, "message": "skipped binary source file"})
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        if warnings is None:
            raise ProvenanceInputError(f"source file is not valid UTF-8: {label}") from None
        warnings.append({"kind": "skipped_binary_source", "path": label, "message": "skipped non-UTF-8 source file"})
        return None

    total_lines, non_trivial_lines, indexed, indexed_nt = _index_source_text(text, min_line_chars=min_line_chars)
    return SourceFile(
        label=label,
        path=resolved,
        sha256=hashlib.sha256(raw).hexdigest(),
        total_lines=total_lines,
        non_trivial_lines=non_trivial_lines,
        indexed_lines=indexed,
        indexed_non_trivial=indexed_nt,
    )


def _resolve_targets(args: argparse.Namespace) -> tuple[list[TraceTarget], JsonObject | None]:
    has_coverage = args.coverage_report is not None
    direct_traces = args.trace or []
    direct_trials = args.trial_dir or []
    has_direct = bool(direct_traces or direct_trials)

    if has_coverage and has_direct:
        raise ProvenanceInputError("pass either --coverage-report or direct --trace/--trial-dir inputs, not both")
    if not has_coverage and not has_direct:
        raise ProvenanceInputError("provide --coverage-report, --trace, or --trial-dir")

    if has_coverage:
        if any(value is not None for value in (args.source_kind, args.task_id, args.run_id, args.evidence_class)):
            raise ProvenanceInputError(
                "--source-kind, --task-id, --run-id, and --evidence-class cannot be combined with --coverage-report"
            )
        return _targets_from_coverage_report(args.coverage_report)

    total_direct = len(direct_traces) + len(direct_trials)
    if total_direct > 1 and (args.task_id is not None or args.run_id is not None):
        raise ProvenanceInputError("--task-id and --run-id can only be passed with a single --trace or --trial-dir")
    if direct_trials and not direct_traces and args.source_kind not in (None, "atif"):
        raise ProvenanceInputError("--trial-dir reads agent/trajectory.json as atif; omit --source-kind")

    audit_measure = _measure_module()
    targets: list[TraceTarget] = []
    seen_traces: set[Path] = set()
    source_kind = args.source_kind or "atif"
    for trace_path in direct_traces:
        resolved_trace = _check_no_symlinks(trace_path, label="--trace")
        if resolved_trace in seen_traces:
            raise ProvenanceInputError(f"duplicate trace input: {trace_path}")
        seen_traces.add(resolved_trace)
        if resolved_trace.parent.name == "agent" and resolved_trace.name == "trajectory.json":
            trial_root = resolved_trace.parent.parent
            result_path = trial_root / "result.json"
            if result_path.exists() or result_path.is_symlink():
                _check_no_symlinks(result_path, base=trial_root, label="trial result")
        pending = audit_measure._subject_from_trace(resolved_trace, task_id=args.task_id, run_id=args.run_id)
        targets.append(
            TraceTarget(
                trace_path=pending.trace_path,
                source_kind=source_kind,
                task_id=pending.task_id,
                run_id=pending.run_id,
                evidence_class=args.evidence_class,
            )
        )
    for trial_dir in direct_trials:
        resolved_dir = _check_no_symlinks(trial_dir, label="--trial-dir")
        _check_no_symlinks(resolved_dir / "agent" / "trajectory.json", base=resolved_dir, label="trial trace")
        result_path = resolved_dir / "result.json"
        if result_path.exists() or result_path.is_symlink():
            _check_no_symlinks(result_path, base=resolved_dir, label="trial result")
        pending = audit_measure._subject_from_trial_dir(resolved_dir, task_id=args.task_id, run_id=args.run_id)
        resolved_trace = pending.trace_path.resolve()
        if resolved_trace in seen_traces:
            raise ProvenanceInputError(f"duplicate trace input: {trial_dir}")
        seen_traces.add(resolved_trace)
        inferred = audit_measure.harbor_evidence_class_from_result(audit_measure._load_harbor_result(result_path))
        targets.append(
            TraceTarget(
                trace_path=resolved_trace,
                source_kind="atif",
                task_id=pending.task_id,
                run_id=pending.run_id,
                evidence_class=args.evidence_class or inferred,
            )
        )
    return targets, None


def _resolve_mapped_artifact(original: str, *, base: Path, artifacts: dict[str, str], label: str) -> Path:
    if original in artifacts:
        raw_candidate = base / artifacts[original]
        return _check_no_symlinks(raw_candidate, base=base, label=label)
    candidate = Path(original)
    if candidate.is_absolute():
        return _check_no_symlinks(candidate, label=label)
    return _check_no_symlinks(base / candidate, base=base, label=label)


def _targets_from_coverage_report(
    report_path: Path, *, base: Path | None = None
) -> tuple[list[TraceTarget], JsonObject]:
    audit_report = _report_module()
    resolved_report, raw = _read_bounded_bytes(
        report_path, max_bytes=MAX_REPORT_BYTES, label="coverage report", base=base
    )
    payload = _decode_json_object(raw, label=f"coverage report {report_path}")
    try:
        audit_report._validate_report(payload)
    except audit_report.AuditCoverageReportError as exc:
        raise ProvenanceInputError(str(exc)) from exc

    binding = payload.get("binding")
    artifacts = binding.get("artifacts", {}) if isinstance(binding, dict) else {}
    report_parent = resolved_report.parent

    trace_digests: dict[Path, str] = {}
    if isinstance(binding, dict):
        for entry in binding.get("inputs", []):
            cov_path = _resolve_mapped_artifact(
                entry["path"], base=report_parent, artifacts=artifacts, label="bound coverage input"
            )
            _, cov_raw = _read_bounded_bytes(
                cov_path, max_bytes=MAX_REPORT_BYTES, label="bound coverage input", base=report_parent
            )
            if hashlib.sha256(cov_raw).hexdigest() != entry["sha256"]:
                raise ProvenanceInputError(f"bound coverage input digest changed: {entry['path']}")
            cov_payload = _decode_json_object(cov_raw, label=f"bound coverage input {cov_path}")
            cov_binding = cov_payload.get("binding")
            cov_subject = cov_payload.get("subject")
            if not (
                isinstance(cov_binding, dict)
                and isinstance(cov_subject, dict)
                and isinstance(cov_binding.get("trace_sha256"), str)
                and isinstance(cov_subject.get("trace"), str)
            ):
                raise ProvenanceInputError(f"bound coverage input lacks trace binding: {entry['path']}")
            cov_trace = _resolve_mapped_artifact(
                cov_subject["trace"], base=report_parent, artifacts=artifacts, label="bound trace"
            )
            existing_sha = trace_digests.get(cov_trace)
            if existing_sha is not None and existing_sha != cov_binding["trace_sha256"]:
                raise ProvenanceInputError(f"conflicting bound trace digests for {cov_trace}")
            trace_digests[cov_trace] = cov_binding["trace_sha256"]

    targets: list[TraceTarget] = []
    seen_traces: set[Path] = set()
    seen_keys: set[tuple[Path, str, str, str]] = set()
    for entry in payload["input_reports"]:
        subject = entry["subject"]
        trace_path = _resolve_mapped_artifact(
            subject["trace"], base=report_parent, artifacts=artifacts, label="measured trace"
        )
        key = (trace_path, subject["source_kind"], subject["task_id"], subject["run_id"])
        if key in seen_keys:
            continue
        if trace_path in seen_traces:
            raise ProvenanceInputError(f"conflicting subject metadata for trace {trace_path}")
        seen_keys.add(key)
        seen_traces.add(trace_path)
        expected_sha = trace_digests.get(trace_path)
        if isinstance(binding, dict) and expected_sha is None:
            raise ProvenanceInputError(f"measured trace is missing from coverage report bindings: {subject['run_id']}")
        targets.append(
            TraceTarget(
                trace_path=trace_path,
                source_kind=subject["source_kind"],
                task_id=subject["task_id"],
                run_id=subject["run_id"],
                evidence_class=subject.get("evidence_class"),
                expected_sha256=expected_sha,
            )
        )
    if not targets:
        raise ProvenanceInputError(f"coverage report at {report_path} contains no input_reports")

    coverage_binding = {"path": str(resolved_report), "sha256": hashlib.sha256(raw).hexdigest()}
    return targets, coverage_binding


def _build_source_index(
    sources: list[SourceFile],
) -> dict[str, dict[str, tuple[tuple[int, ...], tuple[int, ...]]]]:
    index: dict[str, dict[str, tuple[tuple[int, ...], tuple[int, ...]]]] = {}
    for source in sources:
        for line, line_numbers in source.indexed_lines.items():
            index.setdefault(line, {})[source.label] = (line_numbers, source.indexed_non_trivial[line])
    return index


def _extract_code_strings(value: Any, *, arg_keys: frozenset[str], path: str) -> list[tuple[str, str]]:
    extracted: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for index, key in enumerate(sorted(value)):
            item = value[key]
            if key in arg_keys:
                child_path = f"{path}.{key}"
                if isinstance(item, str):
                    extracted.append((child_path, item))
                    continue
                if isinstance(item, list) and item and all(isinstance(part, str) for part in item):
                    joined = (
                        "".join(item)
                        if len(item) > 1 and all(part.endswith("\n") for part in item[:-1])
                        else "\n".join(item)
                    )
                    extracted.append((child_path, joined))
                    continue
            else:
                # Keep trace-controlled dict keys out of content-free arg_path strings.
                child_path = f"{path}[{index}]"
            if isinstance(item, (dict, list)):
                extracted.extend(_extract_code_strings(item, arg_keys=arg_keys, path=child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if isinstance(item, (dict, list)):
                extracted.extend(_extract_code_strings(item, arg_keys=arg_keys, path=f"{path}[{index}]"))
    return extracted


def extract_trace_arguments(trace: Trace, *, config: ProbeConfig) -> tuple[int, list[ExtractedArgument]]:
    """Extract code-bearing tool-call arguments from a loaded Compass Trace."""
    from trace_ingest import UNSET

    arg_keys = frozenset(config.arg_keys)
    allowed_tools = frozenset(config.tools) if config.tools is not None else None
    trace_id = optional_string(trace.id)
    tool_calls_scanned = 0
    arguments: list[ExtractedArgument] = []

    for span in iter_tool_spans(trace):
        tool_name = optional_string(span.tool_name)
        assert tool_name is not None
        if allowed_tools is not None and tool_name not in allowed_tools:
            continue
        tool_calls_scanned += 1
        raw_input: Any = span.input
        if raw_input is UNSET or raw_input is None:
            continue

        tool_call_id = optional_string(span.tool_call.call_id) if span.tool_call is not None else None
        pairs: list[tuple[str, str]] = []
        if isinstance(raw_input, str):
            stripped = raw_input.strip()
            if not stripped:
                continue
            parsed: Any = None
            if stripped.startswith(("{", "[")):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    parsed = None
            if isinstance(parsed, (dict, list)):
                pairs = _extract_code_strings(parsed, arg_keys=arg_keys, path="$")
            else:
                pairs = [("$", raw_input)]
        elif isinstance(raw_input, (dict, list)):
            pairs = _extract_code_strings(raw_input, arg_keys=arg_keys, path="$")

        for arg_path, text in pairs:
            arguments.append(
                ExtractedArgument(
                    tool=tool_name,
                    span_id=span.id,
                    tool_call_id=tool_call_id,
                    trace_id=trace_id,
                    arg_path=arg_path,
                    text=text,
                )
            )
    return tool_calls_scanned, arguments


def _share(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 6)


def _positive_share(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 6)


def _probe_argument(
    argument: ExtractedArgument,
    *,
    source_index: dict[str, dict[str, tuple[tuple[int, ...], tuple[int, ...]]]],
    min_line_chars: int,
) -> tuple[JsonObject, dict[str, int]]:
    raw_lines = _split_newlines(argument.text)
    total_lines = len(raw_lines)
    non_trivial_lines = 0
    matched_lines = 0
    per_source_counts: dict[str, int] = {}
    per_source_line_numbers: dict[str, set[int]] = {}
    active_runs: dict[str, dict[int, int]] = {}
    longest_block = 0

    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not _is_non_trivial(stripped, min_line_chars=min_line_chars):
            continue
        non_trivial_lines += 1
        hits = source_index.get(stripped)
        if not hits:
            active_runs = {}
            continue
        matched_lines += 1
        next_runs: dict[str, dict[int, int]] = {}
        for source_label, (source_lines, nt_indices) in hits.items():
            per_source_counts[source_label] = per_source_counts.get(source_label, 0) + 1
            per_source_line_numbers.setdefault(source_label, set()).update(source_lines)
            prev_for_source = active_runs.get(source_label, {})
            next_for_source: dict[int, int] = {}
            for nt_idx in nt_indices:
                run_len = prev_for_source.get(nt_idx - 1, 0) + 1
                next_for_source[nt_idx] = run_len
                if run_len > longest_block:
                    longest_block = run_len
            next_runs[source_label] = next_for_source
        active_runs = next_runs

    matched_sources = [
        {
            "source": source_label,
            "matched_lines": count,
            "matched_line_share": _positive_share(count, non_trivial_lines),
            "source_line_numbers": sorted(per_source_line_numbers[source_label]),
        }
        for source_label, count in sorted(per_source_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    record: JsonObject = {
        "tool": argument.tool,
        "span_id": argument.span_id,
        "arg_path": argument.arg_path,
        "total_lines": total_lines,
        "trivial_lines": total_lines - non_trivial_lines,
        "non_trivial_lines": non_trivial_lines,
        "matched_lines": matched_lines,
        "original_lines": non_trivial_lines - matched_lines,
        "copied_line_share": _share(matched_lines, non_trivial_lines),
        "longest_matched_block_lines": longest_block,
        "matched_sources": matched_sources,
    }
    if argument.tool_call_id is not None:
        record["tool_call_id"] = argument.tool_call_id
    if argument.trace_id is not None:
        record["trace_id"] = argument.trace_id
    return record, per_source_counts


def probe_trace(
    trace: Trace,
    *,
    subject_json: JsonObject,
    trace_sha256: str,
    source_index: dict[str, dict[str, tuple[tuple[int, ...], tuple[int, ...]]]],
    config: ProbeConfig,
) -> tuple[JsonObject, dict[str, int]]:
    """Compute per-trace provenance evidence against indexed declared sources."""
    tool_calls_scanned, extracted = extract_trace_arguments(trace, config=config)
    arg_records: list[JsonObject] = []
    trace_source_counts: dict[str, int] = {}
    total_lines = 0
    trivial_lines = 0
    non_trivial_lines = 0
    matched_lines = 0
    longest_block = 0

    for item in extracted:
        record, per_source = _probe_argument(item, source_index=source_index, min_line_chars=config.min_line_chars)
        arg_records.append(record)
        total_lines += record["total_lines"]
        trivial_lines += record["trivial_lines"]
        non_trivial_lines += record["non_trivial_lines"]
        matched_lines += record["matched_lines"]
        if record["longest_matched_block_lines"] > longest_block:
            longest_block = record["longest_matched_block_lines"]
        for source_label, count in per_source.items():
            trace_source_counts[source_label] = trace_source_counts.get(source_label, 0) + count

    by_source = [
        {
            "source": source_label,
            "matched_lines": count,
            "matched_line_share": _positive_share(count, non_trivial_lines),
        }
        for source_label, count in sorted(trace_source_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    trace_record: JsonObject = {
        "subject": subject_json,
        "trace_sha256": trace_sha256,
        "summary": {
            "tool_calls_scanned": tool_calls_scanned,
            "code_arguments_scanned": len(arg_records),
            "total_lines": total_lines,
            "trivial_lines": trivial_lines,
            "non_trivial_lines": non_trivial_lines,
            "matched_lines": matched_lines,
            "original_lines": non_trivial_lines - matched_lines,
            "copied_line_share": _share(matched_lines, non_trivial_lines),
            "longest_matched_block_lines": longest_block,
            "by_source": by_source,
        },
        "arguments": arg_records,
    }
    return trace_record, trace_source_counts


def build_report(
    *,
    targets: list[TraceTarget],
    sources: list[SourceFile],
    config: ProbeConfig,
    warnings: list[JsonObject],
    coverage_report: JsonObject | None = None,
) -> JsonObject:
    """Load each target trace and build the complete provenance report."""
    audit_measure = _measure_module()
    source_index = _build_source_index(sources)
    trace_records: list[JsonObject] = []
    bound_traces: list[JsonObject] = []
    seen_bound_traces: set[str] = set()

    traces_with_code = 0
    tool_calls_scanned = 0
    code_arguments_scanned = 0
    total_lines = 0
    trivial_lines = 0
    non_trivial_lines = 0
    matched_lines = 0
    longest_block = 0
    aggregate_source_counts: dict[str, int] = {}
    aggregate_source_traces: dict[str, int] = {}

    for target in targets:
        resolved_trace, raw = _read_bounded_bytes(target.trace_path, max_bytes=MAX_TRACE_BYTES, label="trace")
        loaded = audit_measure._load_trace(resolved_trace, target.source_kind, raw=raw)
        if target.expected_sha256 is not None and loaded.content_sha256 != target.expected_sha256:
            raise ProvenanceInputError(f"trace digest changed since coverage measurement: {target.trace_path}")
        pending = audit_measure.PendingSubject(
            trace_path=resolved_trace,
            task_id=target.task_id,
            run_id=target.run_id,
        )
        subject = audit_measure._finalize_subject(
            pending,
            loaded,
            source_kind=target.source_kind,
            evidence_class=target.evidence_class,
        )
        record, per_source = probe_trace(
            loaded.trace,
            subject_json=subject.to_json(),
            trace_sha256=subject.trace_sha256,
            source_index=source_index,
            config=config,
        )
        trace_records.append(record)
        resolved_trace_str = str(resolved_trace)
        if resolved_trace_str in seen_bound_traces:
            raise ProvenanceInputError(f"duplicate trace input: {resolved_trace_str}")
        seen_bound_traces.add(resolved_trace_str)
        bound_traces.append({"path": resolved_trace_str, "sha256": subject.trace_sha256})

        trace_summary = record["summary"]
        if trace_summary["non_trivial_lines"] > 0:
            traces_with_code += 1
        tool_calls_scanned += trace_summary["tool_calls_scanned"]
        code_arguments_scanned += trace_summary["code_arguments_scanned"]
        total_lines += trace_summary["total_lines"]
        trivial_lines += trace_summary["trivial_lines"]
        non_trivial_lines += trace_summary["non_trivial_lines"]
        matched_lines += trace_summary["matched_lines"]
        if trace_summary["longest_matched_block_lines"] > longest_block:
            longest_block = trace_summary["longest_matched_block_lines"]
        for source_label, count in per_source.items():
            aggregate_source_counts[source_label] = aggregate_source_counts.get(source_label, 0) + count
            aggregate_source_traces[source_label] = aggregate_source_traces.get(source_label, 0) + 1

    by_source = [
        {
            "source": source_label,
            "matched_lines": count,
            "matched_line_share": _positive_share(count, non_trivial_lines),
            "traces_matched": aggregate_source_traces[source_label],
        }
        for source_label, count in sorted(aggregate_source_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    binding: JsonObject = {
        "sources": [{"path": str(source.path), "sha256": source.sha256} for source in sources],
        "traces": bound_traces,
    }
    if coverage_report is not None:
        binding["coverage_report"] = coverage_report

    report: JsonObject = {
        "schema": PROVENANCE_SCHEMA,
        "config": config.to_json(),
        "sources": [source.to_json() for source in sources],
        "warnings": warnings,
        "summary": {
            "trace_count": len(trace_records),
            "traces_with_code": traces_with_code,
            "tool_calls_scanned": tool_calls_scanned,
            "code_arguments_scanned": code_arguments_scanned,
            "total_lines": total_lines,
            "trivial_lines": trivial_lines,
            "non_trivial_lines": non_trivial_lines,
            "matched_lines": matched_lines,
            "original_lines": non_trivial_lines - matched_lines,
            "copied_line_share": _share(matched_lines, non_trivial_lines),
            "longest_matched_block_lines": longest_block,
            "by_source": by_source,
        },
        "traces": trace_records,
        "binding": binding,
    }
    if coverage_report is not None:
        report["coverage_report"] = coverage_report
    return report


def _validate_source_label_suffix(label: str, resolved_path: Path) -> None:
    """Require each recorded source label to match a trailing path suffix of its bound file."""
    posix = PurePosixPath(label)
    if posix.is_absolute() or "\\" in label or any(part in ("", ".", "..") for part in posix.parts):
        raise ProvenanceInputError(f"invalid source label {label!r}")
    label_parts = posix.parts
    resolved_parts = tuple(part for part in resolved_path.parts if part not in ("", "/"))
    if not label_parts or len(label_parts) > len(resolved_parts) or resolved_parts[-len(label_parts) :] != label_parts:
        raise ProvenanceInputError(f"source label {label!r} does not match bound path {resolved_path.name!r}")


def verify_existing(path: Path) -> JsonObject:
    """Verify a bound provenance report against current files and recomputed results."""
    resolved_report, raw = _read_bounded_bytes(path, max_bytes=MAX_REPORT_BYTES, label="provenance report")
    try:
        report = _decode_json_object(raw, label=f"provenance report {path}")
        _validate_report(report)
        binding = report["binding"]
        artifacts = binding.get("artifacts", {})
        report_parent = resolved_report.parent

        def artifact_path(original: str, *, label: str = "bound artifact") -> Path:
            return _resolve_mapped_artifact(original, base=report_parent, artifacts=artifacts, label=label)

        config = ProbeConfig(
            arg_keys=tuple(report["config"]["arg_keys"]),
            tools=tuple(report["config"]["tools"]) if report["config"]["tools"] is not None else None,
            min_line_chars=report["config"]["min_line_chars"],
        )

        if len(binding["sources"]) != len(report["sources"]):
            raise ProvenanceInputError("binding.sources count does not match sources")
        bound_source_digests: dict[str, str] = {}
        for entry in binding["sources"]:
            if entry["path"] in bound_source_digests:
                raise ProvenanceInputError(f"duplicate bound source path: {entry['path']}")
            bound_source_digests[entry["path"]] = entry["sha256"]

        sources: list[SourceFile] = []
        seen_labels: set[str] = set()
        seen_source_paths: set[Path] = set()
        for entry in report["sources"]:
            label = entry["label"]
            if label in seen_labels:
                raise ProvenanceInputError(f"duplicate source label: {label}")
            seen_labels.add(label)
            resolved = artifact_path(entry["path"], label=f"bound source {label}")
            if resolved in seen_source_paths:
                raise ProvenanceInputError(f"duplicate resolved source path: {label}")
            seen_source_paths.add(resolved)
            _validate_source_label_suffix(label, resolved)
            expected_sha = bound_source_digests.get(entry["path"])
            if expected_sha is None or expected_sha != entry["sha256"]:
                raise ProvenanceInputError(f"source binding mismatch for {label}")
            _, source_bytes = _read_bounded_bytes(
                resolved, max_bytes=MAX_SOURCE_BYTES, label=f"bound source {label}", base=report_parent
            )
            if hashlib.sha256(source_bytes).hexdigest() != expected_sha:
                raise ProvenanceInputError(f"bound source file changed: {label}")
            loaded_source = _load_source_file(
                resolved,
                label=label,
                min_line_chars=config.min_line_chars,
                warnings=None,
                base=report_parent,
            )
            assert loaded_source is not None
            sources.append(loaded_source)

        if len(binding["traces"]) != len(report["traces"]):
            raise ProvenanceInputError("binding.traces count does not match traces")
        bound_trace_digests: dict[str, str] = {}
        for entry in binding["traces"]:
            if entry["path"] in bound_trace_digests:
                raise ProvenanceInputError(f"duplicate bound trace path: {entry['path']}")
            bound_trace_digests[entry["path"]] = entry["sha256"]

        targets: list[TraceTarget] = []
        seen_trace_paths: set[Path] = set()
        for trace_entry in report["traces"]:
            subject = trace_entry["subject"]
            resolved_trace = artifact_path(subject["trace"], label=f"bound trace {subject['run_id']}")
            if resolved_trace in seen_trace_paths:
                raise ProvenanceInputError(f"duplicate trace in provenance report: {subject['run_id']}")
            seen_trace_paths.add(resolved_trace)
            expected_sha = bound_trace_digests.get(subject["trace"])
            if expected_sha is None or expected_sha != trace_entry["trace_sha256"]:
                raise ProvenanceInputError(f"trace binding mismatch for {subject['run_id']}")
            _, trace_bytes = _read_bounded_bytes(
                resolved_trace, max_bytes=MAX_TRACE_BYTES, label=f"bound trace {subject['run_id']}", base=report_parent
            )
            if hashlib.sha256(trace_bytes).hexdigest() != expected_sha:
                raise ProvenanceInputError(f"bound trace file changed: {subject['run_id']}")
            targets.append(
                TraceTarget(
                    trace_path=resolved_trace,
                    source_kind=subject["source_kind"],
                    task_id=subject["task_id"],
                    run_id=subject["run_id"],
                    evidence_class=subject.get("evidence_class"),
                    expected_sha256=expected_sha,
                )
            )

        coverage_binding: JsonObject | None = None
        if "coverage_report" in report:
            cov = report["coverage_report"]
            bound_cov = binding.get("coverage_report")
            if bound_cov != cov:
                raise ProvenanceInputError("coverage_report binding mismatch")
            resolved_cov = artifact_path(cov["path"], label="bound coverage report")
            _, cov_bytes = _read_bounded_bytes(
                resolved_cov, max_bytes=MAX_REPORT_BYTES, label="bound coverage report", base=report_parent
            )
            if hashlib.sha256(cov_bytes).hexdigest() != cov["sha256"]:
                raise ProvenanceInputError("bound coverage report changed")
            expected_targets, _ = _targets_from_coverage_report(resolved_cov, base=report_parent)
            if [(t.trace_path, t.source_kind, t.task_id, t.run_id, t.evidence_class) for t in targets] != [
                (t.trace_path, t.source_kind, t.task_id, t.run_id, t.evidence_class) for t in expected_targets
            ]:
                raise ProvenanceInputError("provenance traces do not match the bound coverage report")
            for target, expected_target in zip(targets, expected_targets, strict=True):
                if (
                    expected_target.expected_sha256 is not None
                    and target.expected_sha256 != expected_target.expected_sha256
                ):
                    raise ProvenanceInputError(f"trace digest disagrees with bound coverage report: {target.run_id}")
            coverage_binding = {"path": str(resolved_cov), "sha256": cov["sha256"]}
        elif "coverage_report" in binding:
            raise ProvenanceInputError("unexpected binding.coverage_report without top-level coverage_report")

        rebuilt = build_report(
            targets=targets,
            sources=sources,
            config=config,
            warnings=copy.deepcopy(report["warnings"]),
            coverage_report=coverage_binding,
        )
        expected = _normalize_paths(copy.deepcopy(report), artifact_path)
        if rebuilt != expected:
            raise ProvenanceInputError("provenance report does not match recomputed evidence; regenerate it")
        _validate_report(rebuilt)
        return binding
    except ProvenanceInputError:
        raise
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError, ProvenanceReportError) as exc:
        raise ProvenanceInputError(f"invalid bound provenance report: {exc}") from exc


def _normalize_paths(report: JsonObject, artifact_path: Callable[[str], Path]) -> JsonObject:
    report["binding"].pop("artifacts", None)
    for entry in report["sources"]:
        entry["path"] = str(artifact_path(entry["path"]))
    for entry in report["binding"]["sources"]:
        entry["path"] = str(artifact_path(entry["path"]))
    for entry in report["traces"]:
        entry["subject"]["trace"] = str(artifact_path(entry["subject"]["trace"]))
    for entry in report["binding"]["traces"]:
        entry["path"] = str(artifact_path(entry["path"]))
    if "coverage_report" in report:
        report["coverage_report"]["path"] = str(artifact_path(report["coverage_report"]["path"]))
    if "coverage_report" in report["binding"]:
        report["binding"]["coverage_report"]["path"] = str(artifact_path(report["binding"]["coverage_report"]["path"]))
    return report


def _validate_report(report: JsonObject) -> None:
    audit_measure = _measure_module()
    try:
        audit_measure._validate_report(report, schema_path=PROVENANCE_SCHEMA_PATH, label="provenance")
    except audit_measure.AuditMeasurementError as exc:
        raise ProvenanceReportError(str(exc)) from exc


def _write_report(report: JsonObject, *, out: Path, compact: bool) -> None:
    _check_no_symlinks(out, label="--out")
    paths: set[str] = {entry["path"] for entry in report["binding"]["sources"]}
    paths.update(entry["path"] for entry in report["binding"]["traces"])
    if "coverage_report" in report["binding"]:
        paths.add(report["binding"]["coverage_report"]["path"])

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out_parent = out.resolve().parent
        artifacts: dict[str, str] = {}
        for value in sorted(paths):
            try:
                artifacts[value] = Path(os.path.relpath(value, out_parent)).as_posix()
            except ValueError:
                artifacts[value] = value
        report["binding"]["artifacts"] = artifacts
        out.write_text(_json(report, compact=compact) + "\n", encoding="utf-8")
    except OSError as exc:
        raise AuditEnvironmentError(f"could not write provenance report to {out}: {exc}") from exc


def _json(payload: JsonObject, *, compact: bool) -> str:
    if compact:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return json.dumps(payload, sort_keys=True, indent=2)


def _print(payload: JsonObject, *, compact: bool) -> None:
    print(_json(payload, compact=compact))


if __name__ == "__main__":
    raise SystemExit(main())
