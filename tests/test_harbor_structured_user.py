# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import sys
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast

import pytest
from harbor.bridges.acp import build_acpx_config
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from litellm import ModelResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/eval-author/scripts"))
from harbor_structured_user import CustomerAction, StructuredACPUser, target_reply  # noqa: E402


class LocalEnvironment:
    def __init__(self, root: Path, acpx: str) -> None:
        self.root = root
        self.acpx = acpx
        self.commands: list[str] = []
        self.uploads: list[str] = []
        self.env = {**os.environ, "HOME": str(root / "home")}
        (root / "home").mkdir()

    async def upload_file(self, source: Path, target: str) -> None:
        self.uploads.append(Path(source).read_text())
        shutil.copyfile(source, target)

    async def exec(self, command: str, timeout_sec: float = 30) -> SimpleNamespace:
        self.commands.append(command)
        command = command.replace("acpx", self.acpx, 1)
        process = await asyncio.create_subprocess_shell(
            command, cwd=self.root, env=self.env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout_sec)
        return SimpleNamespace(return_code=process.returncode, stdout=stdout.decode(), stderr=stderr.decode())

    async def download_file(self, source: str, target: Path) -> None:
        shutil.copyfile(source, target)


def customer(tmp_path: Path, **kwargs: Any) -> StructuredACPUser:
    # Translation binds the customer to its validated scenario, written as indented JSON.
    scenario = tmp_path / "scenario.json"
    scenario.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "task_id": "quote-check",
                "goal": "Check exact delivery",
                "start_prompt": '  Customer says: "don\'t" $HOME `echo nope` \\n\nsecond line ☕  ',
                "user_facts": {"private": "never-copy-this", "notes": ["x" * 1000] * 300},
            },
            indent=2,
        )
    )
    logs = tmp_path / "user-agent"
    logs.mkdir()
    return StructuredACPUser(
        logs_dir=logs,
        environment_logs_dir=PurePosixPath(str(logs)),
        model_name="selected/customer-model",
        config=scenario,
        **kwargs,
    )


def test_native_structured_customer_preserves_text_and_session(tmp_path: Path, monkeypatch) -> None:
    acpx = os.environ.get("EVAL_AUTHOR_ACPX") or shutil.which("acpx")
    if acpx is None:
        pytest.skip("Requires ACPX 0.11.2")
    environment = LocalEnvironment(tmp_path, acpx)
    fixture = Path(__file__).parent / "fixtures/acp/counter.py"
    state = tmp_path / "state"
    config = build_acpx_config([sys.executable, str(fixture), str(state)], {"ttl": 1, "timeout": 10})
    (tmp_path / ".acpxrc.json").write_text(json.dumps(config))
    user = customer(tmp_path)
    replies = iter([{"action": "message", "message": "Yes, keep this exact.\n"}, {"action": "stop", "message": ""}])
    prompts = []

    async def choose(messages: list[dict[str, str]]) -> ModelResponse:
        prompts.append(list(messages))
        return ModelResponse(
            choices=[{"message": {"content": json.dumps(next(replies))}}],
            usage={"prompt_tokens": 7, "completion_tokens": 3},
        )

    monkeypatch.setattr(user, "_choose", choose)
    context = AgentContext()

    async def run() -> None:
        assert (await environment.exec("acpx sessions ensure")).return_code == 0
        try:
            await user.run("Ignored terminal prompt", cast(BaseEnvironment, environment), context)
        finally:
            await environment.exec("acpx sessions close")

    asyncio.run(run())
    assert len(list(state.iterdir())) == 1
    assert next(state.iterdir()).read_text() == "2"
    first = json.loads(environment.uploads[0])[0]["text"]
    assert prompts[0][-1]["content"] == f"turn=1 received={first}"
    assert prompts[1][-1]["content"] == "turn=2 received=Yes, keep this exact.\n"
    assert all("never-copy-this" not in text for text in environment.uploads)
    assert all("echo nope" not in command for command in environment.commands)
    assert context.n_input_tokens == 14 and context.n_output_tokens == 6
    metadata = context.metadata or {}
    assert metadata["customer_messages"] == metadata["model_responses"] == 2
    assert metadata["empty_polling_commands"] == 0
    assert metadata["termination"] == "customer_stopped"


@pytest.mark.parametrize("failure", ["invalid-action", "transport", "limit", "timeout"])
def test_failed_customer_retains_status_and_never_replays(tmp_path: Path, failure: str, monkeypatch) -> None:
    user = customer(tmp_path, max_messages=1)
    deliveries: list[str] = []

    async def deliver(text: str, environment: object, index: int) -> str:
        deliveries.append(text)
        if failure == "transport":
            raise RuntimeError("failed")
        if failure == "timeout":
            raise asyncio.TimeoutError()
        return "Need anything else?"

    async def choose(messages: list[dict[str, str]]) -> ModelResponse:
        content = '{"action":"message","message":"continue"}' if failure == "limit" else '{"action":"shell"}'
        return ModelResponse(choices=[{"message": {"content": content}}])

    monkeypatch.setattr(user, "_deliver", deliver)
    monkeypatch.setattr(user, "_choose", choose)
    with pytest.raises((ValueError, RuntimeError, asyncio.TimeoutError)):
        asyncio.run(user.run("", cast(BaseEnvironment, None), AgentContext()))
    assert len(deliveries) == 1
    status = json.loads((user.logs_dir / "simulation.json").read_text())
    assert status["termination"] == ("max_messages" if failure == "limit" else "incomplete")


@pytest.mark.parametrize(
    "output",
    [
        '{"result":{"stopReason":"cancelled"}}',
        '{"error":{"code":-1}}',
        '{"result":{}}',
    ],
)
def test_target_reply_requires_completed_turn(output: str) -> None:
    with pytest.raises(RuntimeError):
        target_reply(output)


def test_delivery_timeout_cancels_without_replaying(tmp_path: Path) -> None:
    user = customer(tmp_path)
    commands: list[str] = []

    class Environment:
        async def upload_file(self, source: Path, target: str) -> None:
            pass

        async def exec(self, command: str, timeout_sec: float) -> SimpleNamespace:
            commands.append(command)
            if command != "acpx cancel":
                raise asyncio.TimeoutError()
            return SimpleNamespace(return_code=0)

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(user.run("", cast(BaseEnvironment, Environment()), AgentContext()))
    assert len(commands) == 2
    assert commands[-1] == "acpx cancel"
    status = json.loads((user.logs_dir / "simulation.json").read_text())
    assert status["termination"] == "incomplete"
    assert status["customer_messages"] == status["model_responses"] == 0


@pytest.mark.parametrize(("options", "expected"), [({}, None), ({"api_key_env": "CUSTOMER_KEY"}, "customer-key")])
def test_customer_model_uses_the_provider_key_unless_one_is_selected(tmp_path: Path, monkeypatch, options, expected):
    import litellm

    monkeypatch.setenv("OPENAI_API_KEY", "openai-host-key")
    monkeypatch.setenv("CUSTOMER_KEY", "customer-key")
    calls: list[dict[str, Any]] = []

    async def acompletion(**kwargs: Any) -> ModelResponse:
        calls.append(kwargs)
        return ModelResponse()

    monkeypatch.setattr(litellm, "acompletion", acompletion)
    asyncio.run(customer(tmp_path, **options)._choose([{"role": "user", "content": "Next?"}]))
    assert calls[0].get("api_key") == expected


def test_missing_customer_model_fails_before_any_delivery(tmp_path: Path) -> None:
    scenario = tmp_path / "scenario.json"
    scenario.write_text('{"schema_version": 1}\n')
    with pytest.raises(ValueError, match="explicit customer model"):
        StructuredACPUser(logs_dir=tmp_path, config=scenario)


def test_stop_ends_the_conversation_even_with_a_closing_remark() -> None:
    stop = CustomerAction.model_validate_json('{"action": "stop", "message": "Thanks, that\'s all!"}')
    assert stop.action == "stop"
    with pytest.raises(ValueError, match="must contain text"):
        CustomerAction.model_validate_json('{"action": "message", "message": " "}')


def test_raw_customer_responses_stay_out_of_mounted_logs_until_the_run_ends(tmp_path: Path, monkeypatch) -> None:
    user = customer(tmp_path)
    replies = iter([{"action": "message", "message": "Still there?"}, {"action": "stop", "message": ""}])
    visible: list[list[str]] = []

    async def deliver(text: str, environment: object, index: int) -> str:
        visible.append(sorted(path.name for path in user.logs_dir.glob("model-response-*")))
        return "Yes."

    async def choose(messages: list[dict[str, str]]) -> ModelResponse:
        reply = {"content": json.dumps(next(replies)), "reasoning_content": "The private fact is never-copy-this."}
        return ModelResponse(choices=[{"message": reply}])

    monkeypatch.setattr(user, "_deliver", deliver)
    monkeypatch.setattr(user, "_choose", choose)
    asyncio.run(user.run("", cast(BaseEnvironment, None), AgentContext()))
    assert visible == [[], []]
    assert sorted(path.name for path in user.logs_dir.glob("model-response-*")) == [
        "model-response-1.json",
        "model-response-2.json",
    ]


def test_delivery_parses_acp_stdout_apart_from_warnings_mixed_into_exec_output(tmp_path: Path) -> None:
    user = customer(tmp_path)
    events = [
        {
            "method": "session/update",
            "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hi"}}},
        },
        {"result": {"stopReason": "end_turn"}},
    ]
    acpx = "import sys; print(sys.argv[1]); print(sys.argv[2]);print('level=warning msg=compose', file=sys.stderr)"
    stand_in = " ".join(
        [shlex.quote(sys.executable), "-c", shlex.quote(acpx), *map(shlex.quote, map(json.dumps, events))]
    )

    class MixedEnvironment(LocalEnvironment):
        async def exec(self, command: str, timeout_sec: float = 30) -> SimpleNamespace:
            result = await super().exec(command, timeout_sec)
            # Harbor 0.24 Docker can return Compose warnings inside stdout.
            return SimpleNamespace(return_code=result.return_code, stdout="level=warning msg=compose\n", stderr="")

    environment = MixedEnvironment(tmp_path, stand_in)
    reply = asyncio.run(user._deliver("hello", cast(BaseEnvironment, environment), 1))
    assert reply == "Hi"
    assert (user.logs_dir / "target-turn-1.stderr").read_text() == "level=warning msg=compose\n"
