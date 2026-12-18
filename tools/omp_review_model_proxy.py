# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Model proxy for the omp review sandbox.

It is the only holder of the inference key. It forwards `POST /v1/messages` for one configured model to the configured
Anthropic Messages upstream, meters each response's token usage at configured prices, and refuses new calls once the
run's spend would pass its budget. Calls in flight are reserved against the budget at an estimated worst case (input
priced at the dearest input-side rate, plus the full output limit) and settled at their metered cost, so concurrent
calls cannot jointly overshoot it; the remaining error is the input-token estimate.

Configuration (environment): OMP_REVIEW_INFERENCE_HUB_API_KEY, OMP_REVIEW_MODEL, OMP_REVIEW_MAX_TOKENS,
OMP_REVIEW_BUDGET_USD, OMP_REVIEW_PRICES ("input=4,output=20,cache_write_5m=5,cache_write_1h=8,cache_read=0.2", USD
per million tokens), and optionally OMP_REVIEW_UPSTREAM (default https://inference-api.nvidia.com; e.g.
https://openrouter.ai/api for OpenRouter).
"""

from __future__ import annotations

import http.client
import json
import math
import os
import re
import ssl
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DEFAULT_UPSTREAM = "https://inference-api.nvidia.com"
MESSAGES_PATH = "/v1/messages"
SPEND_PATH = "/omp-review/spend"
PORT = 8080
MAX_REQUEST_BYTES = 64 * 1024 * 1024
# Underestimating bytes per token overestimates input tokens, keeping reservations conservative.
BYTES_PER_TOKEN = 3
ADMISSION_WAIT_SECONDS = 600
UPSTREAM_TIMEOUT_SECONDS = 900
PRICE_KEYS = ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")
FORWARDED_HEADERS = {"accept", "anthropic-beta", "anthropic-version", "content-type", "user-agent"}
# Anthropic Messages parameters. Anything else is refused: Inference Hub (LiteLLM) acts on extra body
# fields such as `fallbacks`, which would route to other models, and server tools or MCP servers would let the
# provider fetch URLs on the sandbox's behalf.
REQUEST_FIELDS = {
    "context_management",
    "max_tokens",
    "messages",
    "metadata",
    "model",
    "output_config",
    "output_format",
    "service_tier",
    "stop_sequences",
    "stream",
    "system",
    "temperature",
    "thinking",
    "tool_choice",
    "tools",
    "top_k",
    "top_p",
}
# Context edits that only drop content; compaction is excluded because its sampling pass is billed outside `usage`.
# A tuple, so unhashable values from the request compare unequal instead of raising.
CONTEXT_EDITS = ("clear_thinking_20251015", "clear_tool_uses_20250919")
SKIPPED_RESPONSE_HEADERS = {"connection", "content-encoding", "content-length", "keep-alive", "transfer-encoding"}
USAGE_FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
CACHE_SPLIT_FIELDS = ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
# Upstream error types recorded by name; anything else is recorded as "stream_error".
ERROR_TYPE = re.compile(r"[a-z_]{1,64}")
# Upstream text kept per failed call: in the proxy log, and in the run status the failure review shows.
MAX_DETAIL = 2000
# The run status must stay within omp_review_post.load_status's limits, or the poster discards all of it.
STATUS_DETAIL = 300
MAX_FAILURE_KINDS = 20
# Logged for every call so a failure can be traced in the upstream gateway and provider behind it.
REQUEST_ID_HEADERS = {"request-id", "x-request-id", "x-litellm-call-id", "x-amzn-requestid", "x-generation-id"}


@dataclass(frozen=True)
class Prices:
    """USD per token."""

    input: float
    output: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float


@dataclass(frozen=True)
class Config:
    key: str
    model: str
    max_tokens: int
    budget_usd: float
    prices: Prices
    upstream_https: bool
    upstream_host: str
    upstream_port: int | None
    upstream_path: str = ""


def parse_prices(text: str) -> Prices:
    entries: dict[str, float] = {}
    for item in text.split(","):
        name, separator, value = item.strip().partition("=")
        if not separator or name not in PRICE_KEYS or name in entries:
            raise ValueError(f"OMP_REVIEW_PRICES needs exactly {', '.join(PRICE_KEYS)} as name=USD-per-million")
        number = float(value)
        if not math.isfinite(number) or number < 0:
            raise ValueError(f"OMP_REVIEW_PRICES {name} must be a non-negative number")
        entries[name] = number / 1_000_000
    if set(entries) != set(PRICE_KEYS):
        raise ValueError(f"OMP_REVIEW_PRICES needs exactly {', '.join(PRICE_KEYS)} as name=USD-per-million")
    return Prices(**entries)


def load_config(environ: dict[str, str]) -> Config:
    key, model = environ.get("OMP_REVIEW_INFERENCE_HUB_API_KEY", ""), environ.get("OMP_REVIEW_MODEL", "")
    if not key or not model:
        raise ValueError("OMP_REVIEW_INFERENCE_HUB_API_KEY and OMP_REVIEW_MODEL are required")
    max_tokens = int(environ.get("OMP_REVIEW_MAX_TOKENS", ""))
    budget = float(environ.get("OMP_REVIEW_BUDGET_USD", ""))
    if max_tokens < 1 or not math.isfinite(budget) or budget <= 0:
        raise ValueError("OMP_REVIEW_MAX_TOKENS and OMP_REVIEW_BUDGET_USD must be positive")
    raw_upstream = (environ.get("OMP_REVIEW_UPSTREAM") or DEFAULT_UPSTREAM).strip()
    upstream = urllib.parse.urlsplit(raw_upstream)
    upstream_path = upstream.path.rstrip("/")
    if (
        any(ord(char) <= 32 or ord(char) == 127 for char in raw_upstream)
        or upstream.scheme not in {"http", "https"}
        or not upstream.hostname
        or upstream.username is not None
        or upstream.password is not None
        or upstream.query
        or upstream.fragment
        or any(part == ".." for part in upstream_path.split("/"))
    ):
        raise ValueError("OMP_REVIEW_UPSTREAM must be an http(s) base URL without query, fragment, or credentials")
    prices = parse_prices(environ.get("OMP_REVIEW_PRICES", ""))
    return Config(
        key,
        model,
        max_tokens,
        budget,
        prices,
        upstream.scheme == "https",
        upstream.hostname,
        upstream.port,
        upstream_path,
    )


def _token_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class Usage:
    """Token usage merged across a response's events; Anthropic reports cumulative counts, so keep maxima."""

    def __init__(self) -> None:
        self.tokens: dict[str, int] = {}
        self.complete = False
        self.error: str | None = None
        self.error_event = ""

    def merge(self, usage: Any, *, final: bool) -> None:
        if not isinstance(usage, dict):
            return
        for field in USAGE_FIELDS:
            if _token_count(value := usage.get(field)):
                self.tokens[field] = max(self.tokens.get(field, 0), value)
        creation = usage.get("cache_creation")
        if isinstance(creation, dict):
            for field in CACHE_SPLIT_FIELDS:
                if _token_count(value := creation.get(field)):
                    self.tokens[field] = max(self.tokens.get(field, 0), value)
        self.complete = self.complete or final

    def feed_event(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return
        try:
            event = json.loads(line[5:])
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        if event.get("type") == "message_start" and isinstance(event.get("message"), dict):
            self.merge(event["message"].get("usage"), final=False)
        elif event.get("type") == "message_delta":
            self.merge(event.get("usage"), final=True)
        elif event.get("type") == "error":
            error = event.get("error")
            kind = error.get("type") if isinstance(error, dict) else None
            self.error = kind if isinstance(kind, str) and ERROR_TYPE.fullmatch(kind) else "stream_error"
            self.error_event = line[5:].strip().decode(errors="replace")[:MAX_DETAIL]

    def feed_body(self, body: bytes) -> None:
        try:
            message = json.loads(body)
        except ValueError:
            return
        if isinstance(message, dict):
            self.merge(message.get("usage"), final=True)

    def cost(self, prices: Prices) -> float:
        count = self.tokens.get
        split_5m, split_1h = count("ephemeral_5m_input_tokens", 0), count("ephemeral_1h_input_tokens", 0)
        # Cache writes not attributed to a TTL are charged at the dearer 1-hour rate.
        unsplit = max(count("cache_creation_input_tokens", 0) - split_5m - split_1h, 0)
        return (
            count("input_tokens", 0) * prices.input
            + count("output_tokens", 0) * prices.output
            + split_5m * prices.cache_write_5m
            + (split_1h + unsplit) * prices.cache_write_1h
            + count("cache_read_input_tokens", 0) * prices.cache_read
        )


@dataclass(frozen=True)
class Outcome:
    """What one relayed call cost and, when it failed, why."""

    cost: float
    hub_key_spend: float | None = None
    failure: str | None = None
    detail: str = ""


class Meter:
    """Run budget: spent (settled) plus reserved (in flight) never exceeds the budget at admission."""

    def __init__(self, budget_usd: float) -> None:
        self.budget = budget_usd
        self.spent = 0.0
        self.reserved = 0.0
        self.requests = 0
        self.refused = 0
        self.in_flight = 0
        self.peak_in_flight = 0
        self.hub_key_spend: list[float] = []
        self.upstream_failures: dict[str, int] = {}
        self.first_error: dict[str, str] | None = None
        self.last_error: dict[str, str] | None = None
        self._condition = threading.Condition()

    def admit(self, amount: float, wait_seconds: float) -> bool:
        deadline = time.monotonic() + wait_seconds
        with self._condition:
            while True:
                if self.spent + amount > self.budget:
                    self.refused += 1
                    return False
                if self.spent + self.reserved + amount <= self.budget:
                    self.reserved += amount
                    self.in_flight += 1
                    self.peak_in_flight = max(self.peak_in_flight, self.in_flight)
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.refused += 1
                    return False
                self._condition.wait(remaining)

    def settle(self, reservation: float, outcome: Outcome) -> None:
        with self._condition:
            self.reserved -= reservation
            self.in_flight -= 1
            self.spent += outcome.cost
            self.requests += 1
            if outcome.hub_key_spend is not None:
                self.hub_key_spend.append(outcome.hub_key_spend)
            if outcome.failure is not None:
                kind = outcome.failure
                # The last slot is "other", so the count of kinds never passes MAX_FAILURE_KINDS.
                if kind not in self.upstream_failures and len(self.upstream_failures) >= MAX_FAILURE_KINDS - 1:
                    kind = "other"
                self.upstream_failures[kind] = self.upstream_failures.get(kind, 0) + 1
            # omp closing a call is a consequence, not a cause, so it never becomes the reported error.
            if outcome.failure not in {None, "client_closed"}:
                error = {"cause": outcome.failure, "detail": outcome.detail[:STATUS_DETAIL]}
                self.first_error = self.first_error or error
                self.last_error = error
            self._condition.notify_all()

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            hub = self.hub_key_spend
            # Inference Hub's running total for the key, seen before each call; approximate (it misses the last call
            # and includes other traffic on the key) and None when it never moved, which means no data.
            hub_delta = max(hub) - min(hub) if len(hub) > 1 else 0.0
            return {
                "spent_usd": round(self.spent, 6),
                "budget_usd": self.budget,
                "reserved_usd": round(self.reserved, 6),
                "requests": self.requests,
                "refused": self.refused,
                "hub_key_spend_delta_usd": round(hub_delta, 6) if hub_delta > 0 else None,
                "peak_in_flight": self.peak_in_flight,
                "upstream_failures": dict(sorted(self.upstream_failures.items())),
                "first_upstream_error": self.first_error,
                "last_upstream_error": self.last_error,
            }


class Handler(BaseHTTPRequestHandler):
    server: ProxyServer

    def do_GET(self) -> None:
        if self.path == SPEND_PATH:
            self._json(200, self.server.meter.snapshot())
        else:
            self._error(403, "permission_error", "only POST /v1/messages is allowed")

    def do_POST(self) -> None:
        path, _, query = self.path.partition("?")
        if path != MESSAGES_PATH:
            self._error(403, "permission_error", "only POST /v1/messages is allowed")
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_REQUEST_BYTES:
            self._error(
                413, "request_too_large", f"request bodies must declare a length of at most {MAX_REQUEST_BYTES}"
            )
            return
        body = self.rfile.read(int(length))
        config = self.server.config
        try:
            request = json.loads(body)
        except ValueError:
            self._error(400, "invalid_request_error", "request body must be JSON")
            return
        if not isinstance(request, dict) or request.get("model") != config.model:
            self._error(400, "invalid_request_error", f"only model {config.model} is allowed")
            return
        max_tokens = request.get("max_tokens")
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or not 1 <= max_tokens <= config.max_tokens:
            self._error(400, "invalid_request_error", f"max_tokens must be between 1 and {config.max_tokens}")
            return
        if problem := _unsupported(request):
            self._error(400, "invalid_request_error", problem)
            return
        prices = config.prices
        input_price = max(prices.input, prices.cache_write_5m, prices.cache_write_1h)
        reservation = math.ceil(len(body) / BYTES_PER_TOKEN) * input_price + max_tokens * prices.output
        if not self.server.meter.admit(reservation, ADMISSION_WAIT_SECONDS):
            self._error(402, "billing_error", f"the omp review budget of ${config.budget_usd:.2f} is spent")
            return
        try:
            outcome = self._forward(body, query, reservation)
        except BaseException as error:
            self.server.meter.settle(reservation, Outcome(reservation, None, "proxy_error", repr(error)))
            raise
        self.server.meter.settle(reservation, outcome)

    def _forward(self, body: bytes, query: str, reservation: float) -> Outcome:
        """Relay one call and log it; a 200 with incomplete usage costs the reservation."""
        config = self.server.config
        connection: http.client.HTTPConnection
        if config.upstream_https:
            connection = http.client.HTTPSConnection(
                config.upstream_host,
                config.upstream_port,
                timeout=UPSTREAM_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            )
        else:
            connection = http.client.HTTPConnection(
                config.upstream_host, config.upstream_port, timeout=UPSTREAM_TIMEOUT_SECONDS
            )
        headers = {name: value for name, value in self.headers.items() if name.lower() in FORWARDED_HEADERS}
        headers |= {
            "Authorization": f"Bearer {config.key}",
            "Accept-Encoding": "identity",
            "Content-Length": str(len(body)),
        }
        usage = Usage()
        status, detail, client_closed, hub_key_spend = 0, "", False, None
        upstream_headers: list[tuple[str, str]] = []
        started = time.monotonic()
        messages_path = config.upstream_path + MESSAGES_PATH
        try:
            connection.request("POST", messages_path + (f"?{query}" if query else ""), body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            upstream_headers = response.getheaders()
            hub_key_spend = _number(response.getheader("x-litellm-key-spend"))
            client_closed = not self._send_head(status, response.reason, upstream_headers)
            streaming = "text/event-stream" in (response.getheader("Content-Type") or "")
            while streaming and not client_closed and (line := response.readline()):
                usage.feed_event(line)
                client_closed = not self._send(line)
            if not streaming:
                data = response.read()
                usage.feed_body(data)
                if status != 200:
                    detail = data[:MAX_DETAIL].decode(errors="replace")
                client_closed = not self._send(data) or client_closed
        except (OSError, http.client.HTTPException) as error:
            detail = f"{type(error).__name__}: {error}"
            if not status:
                self._error(502, "api_error", f"model upstream failed ({type(error).__name__})")
        finally:
            connection.close()
        cost = usage.cost(config.prices)
        if status == 200 and not usage.complete:
            cost = max(cost, reservation)
        failure: str | None = None
        if not status:
            failure = "connection"
        elif status != 200:
            failure = str(status)
        elif usage.error:
            failure, detail = usage.error, usage.error_event
        elif usage.complete:
            detail = ""
        elif client_closed:
            failure = "client_closed"
        else:
            failure, detail = "incomplete_stream", detail or "the stream ended before message_delta"
        detail = detail.replace(config.key, "[redacted]")
        ids = {name: value for name, value in upstream_headers if name.lower() in REQUEST_ID_HEADERS}
        fields = [
            f"status={status}",
            f"failure={failure}",
            f"seconds={time.monotonic() - started:.1f}",
            f"in_flight={self.server.meter.in_flight}",
            f"request_bytes={len(body)}",
            f"cost=${cost:.4f}",
            f"tokens={json.dumps(usage.tokens)}",
            f"ids={json.dumps(ids)}",
        ]
        if failure:
            kept = {name: value for name, value in upstream_headers if name.lower() != "set-cookie"}
            fields.append(f"detail={json.dumps(detail)}")
            fields.append(f"headers={json.dumps(kept).replace(config.key, '[redacted]')}")
        self.log_message("%s %s", messages_path, " ".join(fields))
        return Outcome(cost, hub_key_spend, failure, detail)

    def _send_head(self, status: int, reason: str, headers: list[tuple[str, str]]) -> bool:
        """Relay the upstream status line and headers; False when omp has closed the call."""
        self.send_response(status, reason)
        for name, value in headers:
            if name.lower() not in SKIPPED_RESPONSE_HEADERS:
                self.send_header(name, value)
        self.send_header("Connection", "close")
        try:
            self.end_headers()
        except OSError:
            return False
        return True

    def _send(self, data: bytes) -> bool:
        """Relay body bytes; False when omp has closed the call."""
        try:
            self.wfile.write(data)
            self.wfile.flush()
        except OSError:
            return False
        return True

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, kind: str, message: str) -> None:
        self._json(status, {"type": "error", "error": {"type": kind, "message": message}})


def _unsupported(request: dict[str, Any]) -> str | None:
    """Why the request may not be forwarded, or None."""
    if extra := sorted(set(request) - REQUEST_FIELDS):
        return f"unsupported request fields: {', '.join(extra)}"
    metadata = request.get("metadata")
    if metadata is not None and (not isinstance(metadata, dict) or set(metadata) - {"user_id"}):
        return "metadata may only carry user_id"
    tools = request.get("tools", [])
    if not isinstance(tools, list) or any(
        not isinstance(tool, dict) or tool.get("type", "custom") != "custom" for tool in tools
    ):
        return "only custom tools are allowed"
    # Server-side compaction runs an extra sampling pass whose tokens are not in the top-level usage the meter reads.
    management = request.get("context_management")
    if management is not None and (
        not isinstance(management, dict)
        or set(management) - {"edits"}
        or not isinstance(edits := management.get("edits", []), list)
        or any(not isinstance(edit, dict) or edit.get("type") not in CONTEXT_EDITS for edit in edits)
    ):
        return f"context_management may only use the edits {', '.join(sorted(CONTEXT_EDITS))}"
    return None


def _number(value: str | None) -> float | None:
    try:
        number = float(value) if value is not None else None
    except ValueError:
        return None
    return number if number is not None and math.isfinite(number) else None


class ProxyServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], config: Config) -> None:
        super().__init__(address, Handler)
        self.config = config
        self.meter = Meter(config.budget_usd)


def main() -> int:
    try:
        config = load_config(dict(os.environ))
    except ValueError as error:
        print(f"model_proxy: {error}", file=sys.stderr)
        return 2
    ProxyServer(("0.0.0.0", PORT), config).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
