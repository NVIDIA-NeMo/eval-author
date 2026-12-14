# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

import importlib

import pytest
from test_audit_report_content import SCRIPTS


@pytest.mark.parametrize(
    ("dockerfile", "sources", "unresolved"),
    [
        (b"FROM scratch\nWORKDIR /workspace\nCOPY orders.csv /workspace/orders.csv\n", ("orders.csv",), False),
        (
            b"# syntax=docker/dockerfile:1\nFROM scratch\n cOpY ./one \\\n# line comment\n two /dest/\n"
            b'ADD ["one", "three four", "/dest/"]\n',
            ("one", "two", "three four"),
            False,
        ),
        (b"FROM scratch\nCOPY /one ./two/ /dest/\n", ("one", "two"), False),
        (
            b"FROM scratch\nCOPY $DATA inventory.csv /dest/\nADD https://example.invalid/fixture /dest/\n",
            ("inventory.csv",),
            True,
        ),
        (b"FROM scratch\nCOPY ../outside . data/*.json /dest/\n", (), True),
        (b'FROM scratch\nCOPY --from=builder /other/source /dest/\nCOPY "ambiguous file" /dest/\n', (), True),
        (b'FROM scratch\nCOPY ["one", "/dest/",]\nCOPY /dest/\n', (), True),
        (b"FROM scratch\nCOPY known /dest/\nRUN <<EOF\nFROM scratch\nCOPY fake /dest/\nEOF\n", (), True),
        (b"FROM scratch\nRUN --mount=type=bind,source=files,target=/files /bin/true\n", (), True),
        (b"FROM scratch\nONBUILD COPY later /dest/\nCOPY stable /dest/\n", ("stable",), True),
        (b"# escape=`\nFROM scratch\nCOPY one /dest/\n", (), True),
        (b"# syntax=some-other/frontend:1\nFROM scratch\nCOPY one /dest/\n", (), True),
        (b"# ordinary comment\n# escape=`\nFROM scratch\nCOPY one /dest/\n", ("one",), False),
        (b"\n# escape=`\nFROM scratch\nCOPY one /dest/\n", ("one",), False),
        (b"FROM scratch\n# syntax=some-other/frontend:1\nCOPY one /dest/\n", ("one",), False),
        (b"FROM scratch\n\x0c\nCOPY one /dest/\n", ("one",), False),
        (b"FROM scratch\nCOPY known /dest/\nFROM broken declaration\n", (), True),
        (b"FROM scratch\nCPOY typo /dest/\nCOPY known /dest/\n", (), True),
        (b"COPY earlier /dest/\nFROM scratch\nCOPY known /dest/\n", (), True),
        (b"ARG BASE=scratch\nFROM ${BASE}\nCOPY known /dest/\n", ("known",), False),
        (b"COPY one /dest/\n", (), True),
        (b"COPY incomplete \\", (), True),
        (b"\xff", (), True),
    ],
)
def test_declared_inputs(monkeypatch, dockerfile: bytes, sources: tuple[str, ...], unresolved: bool) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    harbor_inputs = importlib.import_module("harbor_inputs")
    assert harbor_inputs.declared_inputs(dockerfile) == (sources, unresolved)


@pytest.mark.parametrize(
    ("earlier", "final", "expected", "unresolved"),
    [
        (b"COPY discarded /dest/", b"COPY required /dest/", ("required",), True),
        (b"COPY discarded /dest/", b"WORKDIR /dest", (), True),
        (b"COPY discarded /dest/", b"COPY --from=builder /dest /dest", (), True),
        (b"COPY $DYNAMIC /dest/", b"COPY required /dest/", ("required",), True),
        (b"WORKDIR /dest", b"COPY required /dest/", ("required",), False),
    ],
)
def test_declared_inputs_only_reports_final_stage_sources(
    monkeypatch, earlier: bytes, final: bytes, expected: tuple[str, ...], unresolved: bool
) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    harbor_inputs = importlib.import_module("harbor_inputs")
    dockerfile = b"FROM scratch AS builder\n" + earlier + b"\nFROM --platform=$TARGETPLATFORM scratch\n" + final
    assert harbor_inputs.declared_inputs(dockerfile) == (expected, unresolved)
