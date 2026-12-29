"""Talk to hosted models: retries, fallbacks and tool calls over the OpenAI-style API."""

import json
import os
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from fixcrew.ports import ServiceError

BASE_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}
KEY_NAMES = {"nvidia": "NVIDIA_API_KEY", "gemini": "GEMINI_API_KEY"}

# A model is written as "provider/model name". The first one that answers is used.
GLM = "nvidia/z-ai/glm-5.3-flash"
NEMOTRON = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
HYDROGEN = "gemini/gemini-4-hydrogen"
FLASH = "gemini/gemini-3.5-flash"
FLASH_LITE = "gemini/gemini-3.5-flash-lite"
# Free Gemini 4 Hydrogen allows 20 requests a day. It is kept for the Planner and the Critic, who
# need one request each, and comes late for agents that need many.
MODEL_CHAINS: dict[str, tuple[str, ...]] = {
    "detective": (FLASH, NEMOTRON, HYDROGEN, GLM),
    "planner": (HYDROGEN, FLASH, NEMOTRON, GLM),
    "coder": (FLASH, NEMOTRON, HYDROGEN, GLM),
    "critic": (HYDROGEN, FLASH, NEMOTRON, GLM),
    "chat": (FLASH_LITE, NEMOTRON, HYDROGEN, GLM),
    "expert": (FLASH, NEMOTRON, HYDROGEN, GLM),
}
# Seconds until the first words. GLM answered 11 of 14 times, after 3 to 5 minutes. As the last
# choice that is better than no answer, but with the normal limit it would never get the chance.
SLOW_MODELS = {GLM: 330}
EMBEDDING_CHAIN = ("nvidia/nvidia/nemotron-3.5-embed-8b", "gemini/gemini-embedding-2")

MAX_RETRIES = 4
COOLDOWN_SECONDS = 600


def load_keys(folder: Path | None = None) -> dict[str, str]:
    """Read API keys from the environment, then from a `.env` file next to the user."""
    values = dict(os.environ)
    path = (folder or Path.cwd()) / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.strip().partition("=")
            if separator and not name.startswith("#"):
                values.setdefault(name.strip(), value.strip().strip("\"'"))
    return {provider: values[name] for provider, name in KEY_NAMES.items() if values.get(name)}


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str
    raw: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class Completion:
    text: str
    tool_calls: list[ToolCall]
    tokens: int
    model: str

    def as_message(self) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": self.text or None}
        if self.tool_calls:
            message["tool_calls"] = [
                {
                    # Gemini needs the extra data it sent (a thought signature) back.
                    **call.raw,
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in self.tool_calls
            ]
        return message


class _Retry(Exception):
    """A temporary failure. `limit` is how often it is worth trying again."""

    def __init__(
        self, message: str, limit: int = MAX_RETRIES, wait: float = 0, rest: float = 0
    ) -> None:
        super().__init__(message)
        self.limit = limit
        self.wait = wait
        self.rest = rest  # How long to skip the model afterwards. 0 means the default.


class _GiveUp(Exception):
    """This model cannot answer this request, so try the next one."""


# Gemini refuses tool calls without its signature. Google documents this value for calls that
# another model made: https://ai.google.dev/gemini-api/docs/thought-signatures
UNSIGNED = {"google": {"thought_signature": "skip_thought_signature_validator"}}


def _portable(messages: list[dict], provider: str) -> list[dict]:
    """Let one provider continue a conversation that another one started."""
    result = []
    for message in messages:
        if calls := message.get("tool_calls"):
            if provider != "gemini":  # Others do not know Gemini's private fields.
                calls = [{key: call[key] for key in ("id", "type", "function")} for call in calls]
            elif not any(call.get("extra_content") for call in calls):
                calls = [{**calls[0], "extra_content": UNSIGNED}, *calls[1:]]
            message = {**message, "tool_calls": calls}
        result.append(message)
    return result


class ModelClient:
    """Thread-safe client. A model that fails is skipped for a while, so runs do not stall."""

    def __init__(
        self,
        keys: dict[str, str],
        *,
        chains: dict[str, Sequence[str]] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        first_answer_seconds: float = 45,
        health_file: Path | None = None,
    ) -> None:
        self.keys = keys
        self.chains = {**MODEL_CHAINS, **(chains or {})}
        self.sleep = sleep
        self.clock = clock
        self.first_answer_seconds = first_answer_seconds
        self._health_file = health_file  # Remembers failing models for the next start.
        # Model name: (skip until, reason, failures in a row)
        self._blocked: dict[str, tuple[float, str, int]] = self._load_health()
        self._blocked_at: dict[str, float] = {}
        self._lock = threading.Lock()
        self._http = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(20, read=first_answer_seconds),
            headers={"User-Agent": "fixcrew"},
        )

    def _load_health(self) -> dict[str, tuple[float, str, int]]:
        try:
            saved = json.loads(self._health_file.read_text("utf-8")) if self._health_file else {}
            return {n: (float(until), str(why), int(k)) for n, (until, why, k) in saved.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _block(self, name: str, why: str, seconds: float, started: float) -> None:
        """Skip a model for a while, and for longer each time it fails again (at most 6 hours)."""
        with self._lock:
            if self._blocked_at.get(name, 0) >= started > 0:
                return  # Several requests failed at the same time. That counts once.
            self._blocked_at[name] = self.clock()
            failures = self._blocked[name][2] + 1 if name in self._blocked else 1
            seconds = max(seconds, min(seconds * 2 ** (failures - 1), 6 * 3600))
            self._blocked[name] = (self.clock() + seconds, why, failures)
            if self._health_file:
                try:
                    self._health_file.parent.mkdir(parents=True, exist_ok=True)
                    self._health_file.write_text(json.dumps(self._blocked), "utf-8")
                except OSError:
                    pass  # Only a shortcut, so losing it does no harm.

    def _claim(self, name: str) -> None:
        """Only one request finds out if a model works again. The others keep skipping it."""
        with self._lock:
            if name in self._blocked:
                until, why, failures = self._blocked[name]
                self._blocked[name] = (max(until, self.clock() + 60), why, failures)

    def _recovered(self, name: str) -> None:
        with self._lock:
            self._blocked.pop(name, None)

    def _hide_keys(self, text: str) -> str:
        for key in self.keys.values():
            text = text.replace(key, "***")
        return text

    def health(self) -> dict[str, str]:
        """Models that are being skipped right now, and why."""
        with self._lock:
            now = self.clock()
            return {m: why for m, (until, why, _) in self._blocked.items() if until > now}

    def warm_up(self) -> None:
        """Find out in the background which models are down, so that nobody waits for them."""

        def probe(name: str) -> None:
            def ask(provider: str, model: str) -> Completion:
                messages = [{"role": "user", "content": "Reply with OK."}]
                body = {"model": model, "messages": messages, "max_tokens": 200, "stream": True}
                return self._stream(provider, model, body, 40, 30, None)

            try:
                self._with_fallbacks([name], ask)
            except ServiceError:
                pass  # The failure is now recorded in `health`.

        # Gemini has a small daily quota, so only the other provider is checked.
        names = {name for chain in self.chains.values() for name in chain} - SLOW_MODELS.keys()
        for name in sorted(names):
            if name.startswith("nvidia/") and "nvidia" in self.keys:
                threading.Thread(target=probe, args=(name,), daemon=True).start()

    def available(self, role: str) -> list[str]:
        return [name for name in self.chains[role] if name.split("/", 1)[0] in self.keys]

    def _with_fallbacks[T](self, models: Sequence[str], call: Callable[[str, str], T]) -> T:
        usable = [name for name in models if name.split("/", 1)[0] in self.keys]
        if not usable:
            raise ServiceError("No API key is set for the configured models")
        resting = self.health()
        # If every model is resting, try them all again instead of failing at once.
        candidates = [name for name in usable if name not in resting] or usable
        problems = []
        for name in candidates:
            provider, model = name.split("/", 1)
            # Free Gemini models are often overloaded for minutes. Another model answers sooner.
            patient = provider != "gemini" or name == candidates[-1]
            self._claim(name)
            started = self.clock()
            attempt = 0
            rest: float = COOLDOWN_SECONDS
            while True:
                try:
                    result = call(provider, model)
                    self._recovered(name)
                    return result
                except _Retry as error:
                    if attempt >= (error.limit if patient else min(error.limit, 1)):
                        problem = str(error)
                        rest = error.rest or COOLDOWN_SECONDS
                        break
                    self.sleep(max(error.wait, 2.0**attempt))
                    attempt += 1
                except _GiveUp as error:
                    problem = str(error)
                    break
            problem = self._hide_keys(problem)
            problems.append(f"{name}: {problem}")
            self._block(name, problem, rest, started)
        raise ServiceError("No model could answer. " + " | ".join(problems))

    def _check(self, response: httpx.Response) -> None:
        if response.status_code == 200:
            return
        response.read()
        detail = " ".join(response.text.split())[:200]
        message = f"HTTP {response.status_code} {detail}"
        if response.status_code == 429:
            wait = self._quota_wait(response)
            if "PerDay" in response.text:
                raise _Retry(f"daily quota used up. {message}", limit=0, rest=max(wait, 3600))
            if wait > 20:  # Another model answers sooner than this one recovers.
                raise _Retry(message, limit=0, rest=wait)
            raise _Retry(message, limit=2, wait=wait, rest=60)
        if response.status_code >= 500:
            raise _Retry(message)
        raise _GiveUp(message)

    @staticmethod
    def _quota_wait(response: httpx.Response) -> float:
        """Seconds until the quota recovers, from the header or from Gemini's error text."""
        delay = re.search(r'"retryDelay":\s*"([\d.]+)s"', response.text)
        try:
            return float(response.headers.get("retry-after") or (delay[1] if delay else 0))
        except ValueError:
            return 0

    def chat(
        self,
        role: str,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        max_tokens: int = 16_000,
        seconds: float = 240,
        patience: float | None = None,
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        """`patience` is how long to wait for the first words, if the default is too long."""

        def call(provider: str, model: str) -> Completion:
            body: dict[str, Any] = {
                "model": model,
                "messages": _portable(messages, provider),
                "max_tokens": max_tokens,
                "stream": True,
                "stream_options": {"include_usage": True},
            }
            if tools:
                body["tools"] = tools
                if tool_choice:
                    body["tool_choice"] = tool_choice
            return self._stream(provider, model, body, seconds, patience, on_text)

        return self._with_fallbacks(self.chains[role], call)

    def _stream(
        self,
        provider: str,
        model: str,
        body: dict[str, Any],
        seconds: float,
        patience: float | None,
        on_text: Callable[[str], None] | None,
    ) -> Completion:
        text: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        tokens = 0
        finished = False
        started = self.clock()
        wait = patience or self.first_answer_seconds
        if slow := SLOW_MODELS.get(f"{provider}/{model}"):
            wait, seconds = max(wait, slow), seconds + slow
        try:
            with self._http.stream(
                "POST",
                f"{BASE_URLS[provider]}/chat/completions",
                json=body,
                headers={"Authorization": f"Bearer {self.keys[provider]}"},
                timeout=httpx.Timeout(20, read=wait),
            ) as response:
                self._check(response)
                for line in response.iter_lines():
                    if self.clock() - started > seconds:
                        raise _Retry(f"no complete answer in {seconds:.0f} seconds", limit=0)
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    chunk = json.loads(data)
                    if "error" in chunk:
                        raise _Retry(str(chunk["error"])[:200], limit=1)
                    tokens = max(tokens, (chunk.get("usage") or {}).get("total_tokens") or 0)
                    for choice in chunk.get("choices") or []:
                        finished = finished or bool(choice.get("finish_reason"))
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text.append(delta["content"])
                            if on_text:
                                on_text(delta["content"])
                        self._collect_calls(calls, delta.get("tool_calls") or [])
        except httpx.TimeoutException as error:
            raise _Retry("did not answer in time", limit=0) from error
        except httpx.HTTPError as error:
            raise _Retry(f"connection problem ({type(error).__name__})", limit=2) from error
        except json.JSONDecodeError as error:
            raise _Retry("sent an unreadable answer", limit=1) from error
        if not finished:
            raise _Retry("stopped in the middle of its answer", limit=1)
        tool_calls = [
            ToolCall(
                id=call["id"] or f"call_{index}",
                name=call["name"],
                arguments=call["arguments"] or "{}",
                raw=call["raw"],
            )
            for index, call in sorted(calls.items())
            if call["name"]
        ]
        answer = "".join(text)
        if not answer.strip() and not tool_calls:
            raise _Retry("sent an empty answer", limit=1)
        if not tokens:  # Some servers leave the usage out. Four characters is about one token.
            tokens = (len(json.dumps(body["messages"])) + len(answer)) // 4
        return Completion(answer, tool_calls, tokens, f"{provider}/{model}")

    @staticmethod
    def _collect_calls(calls: dict[int, dict[str, Any]], deltas: list[dict]) -> None:
        for delta in deltas:
            index = delta.get("index")
            if index is None:
                index = len(calls)
            elif index in calls and delta.get("id") and calls[index]["id"] not in ("", delta["id"]):
                index = max(calls) + 1  # Some servers send every call with index 0.
            call = calls.setdefault(index, {"id": "", "name": "", "arguments": "", "raw": {}})
            function = delta.get("function") or {}
            call["id"] = delta.get("id") or call["id"]
            call["name"] += function.get("name") or ""
            call["arguments"] += function.get("arguments") or ""
            known = {"index", "id", "type", "function"}
            call["raw"].update({k: v for k, v in delta.items() if k not in known})

    def embed(self, texts: list[str], *, model: str | None = None) -> tuple[list[list[float]], str]:
        """Return one vector per text and the model used. Vectors of two models never mix."""

        def call(provider: str, name: str) -> tuple[list[list[float]], str]:
            try:
                response = self._http.post(
                    f"{BASE_URLS[provider]}/embeddings",
                    json={"model": name, "input": texts},
                    headers={"Authorization": f"Bearer {self.keys[provider]}"},
                )
                self._check(response)
                data = sorted(response.json()["data"], key=lambda item: item.get("index", 0))
            except httpx.TimeoutException as error:
                raise _Retry("did not answer in time", limit=0) from error
            except httpx.HTTPError as error:
                raise _Retry(f"connection problem ({type(error).__name__})", limit=2) from error
            except (KeyError, ValueError) as error:
                raise _GiveUp("sent an unreadable answer") from error
            if len(data) != len(texts):
                raise _GiveUp(f"returned {len(data)} vectors for {len(texts)} texts")
            return [item["embedding"] for item in data], f"{provider}/{name}"

        return self._with_fallbacks([model] if model else EMBEDDING_CHAIN, call)
