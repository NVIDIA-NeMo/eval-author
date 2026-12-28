# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Process-isolated adapter to the externally provisioned Ratchet 4.1+ runtime."""

import argparse
import contextlib
import importlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--joint", type=Path, required=True)
    parser.add_argument("--consistency", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.runtime / "scripts"))
    cli = importlib.import_module("cli")
    claimset = importlib.import_module("claimset")
    gate = importlib.import_module("gate")
    retention_mod = importlib.import_module("retention")
    log = io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            cli.check(
                SimpleNamespace(
                    baseline=str(args.baseline),
                    config=str(args.config),
                    joint_clusters=str(args.joint),
                    consistency_clusters=str(args.consistency),
                    retention_run=None,
                    accept_provenance_change=False,
                    accept_artifact_mismatch=False,
                    show_all=False,
                )
            )
            code = 0
        except SystemExit as exc:
            code = exc.code
    report = {"exit_code": code, "metrics": None, "status": "incomplete"}
    if code in (0, 1):
        baseline = json.loads(args.baseline.read_text())
        old_runs, new_runs, _, _ = cli._split_joint(str(args.joint), baseline)
        ret_result = retention_mod.retention_test(old_runs, new_runs)
        consistency_runs, _, _ = claimset.load_clusters(str(args.consistency))
        result = gate.run_gate(baseline, ret_result, consistency_runs)
        r, c = result["retention"], result["consistency"]
        fail_line = r["fail_line"]
        report["metrics"] = {
            "retention": 1.0 - r["lost"],
            "retention_threshold": (1.0 - fail_line) if fail_line is not None else 0.0,
            "consistency": c["jac2"],
            "baseline_consistency": c["jac1"],
            "allowed_drop": c["th2"],
            "presence_passed": c["presence_ok"],
        }
        report["status"] = "regression" if code == 1 else "passed"
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
