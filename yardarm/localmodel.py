# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""An agent on a model running on this machine: Claude Code, with a local
Ollama answering instead of Anthropic's servers.

≡ > Local model (or ``yardarm --local-model [MODEL]``) sets it up:

1. **Ollama is running.**  Its own app, or ``ollama serve``; yardarm does
   not install or start it, and says how when it is not there.
2. **The model**, chosen from those already pulled.  Claude Code works by
   calling tools, so a model without tool calling is refused.
3. **A long enough context.**  Claude Code's prompts run to 22,000-30,000
   tokens, far beyond what Ollama gives a model by default, so a copy,
   ``yardarm-<model>``, is made with a :data:`CONTEXT`-token window.
4. **A reply** is asked for through the Anthropic-compatible API Claude
   Code uses; nothing is written unless it comes.
5. **The settings** get ``[agent:local]``, and, if you choose, it becomes
   the agent every project uses.

**Slow on a small machine.**  On a 16 GB MacBook Air a local model read
those prompts at about 120 tokens a second, 3 to 5 minutes a step (DB-031),
so :func:`advice` says so, and how much memory the model leaves.  Nothing
in yardarm cuts a step short: the agent tells Claude Code to wait up to
:data:`REQUEST_MS` for each reply, and a run has the settings'
``timeout_minutes``.  Ollama gives up on a model that has not loaded within
its own ``OLLAMA_LOAD_TIMEOUT`` (5 minutes), which only the person who
starts Ollama can raise: :data:`OLLAMA_TIPS` says how.

The standard library only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import List, Optional

from . import config

#: Where Ollama listens unless ``OLLAMA_HOST`` says otherwise.
DEFAULT_URL = "http://localhost:11434"
#: The agent the setup writes.
PROFILE = "local"
#: The context window the agent's copy of the model gets.
CONTEXT = 65536
#: How long Claude Code waits for each reply: an hour, as long as a run.
REQUEST_MS = 3_600_000
#: The copies the setup makes are named with this in front.
PREFIX = "yardarm-"
DOWNLOAD_PAGE = "https://ollama.com/download"
OLLAMA_TIPS = (
    "If a step fails with 'timed out waiting for llama runner' (or "
    "llama-server), Ollama gave up loading the model: start Ollama with "
    "OLLAMA_LOAD_TIMEOUT=30m (on a Mac: launchctl setenv "
    "OLLAMA_LOAD_TIMEOUT 30m, then quit and reopen Ollama). "
    "OLLAMA_KEEP_ALIVE=30m keeps the model loaded between steps.")
#: Memory a model needs beyond its own size: the context, Claude Code and
#: the rest of the machine.
_HEADROOM = 6 * 1024 ** 3


class LocalError(Exception):
    """A step failed; the message says which and what to do."""


def ollama_url() -> str:
    """Ollama's address: ``$OLLAMA_HOST``, or :data:`DEFAULT_URL`."""
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if not host:
        return DEFAULT_URL
    if "://" not in host:
        host = "http://" + host
    if host.startswith("http://0.0.0.0"):
        host = host.replace("0.0.0.0", "localhost", 1)
    if not re.search(r":\d+$", host.split("://", 1)[1].split("/")[0]):
        host = host.rstrip("/") + ":11434"
    return host.rstrip("/")


def _request(url: str, body: Optional[dict] = None, timeout: float = 30.0,
             anthropic: bool = False):
    headers = {"Content-Type": "application/json", "User-Agent": "yardarm"}
    if anthropic:
        headers["Authorization"] = "Bearer ollama"
        headers["anthropic-version"] = "2023-06-01"
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.urlopen(
        urllib.request.Request(url, data=data, headers=headers),
        timeout=timeout)


def _reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            text = detail.get("error")
            if isinstance(text, dict):
                text = text.get("message")
            return f"HTTP {exc.code}: {text or detail}"
        except (ValueError, OSError, AttributeError):
            return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return str(exc.reason)
    return str(exc)


def installed() -> bool:
    return bool(shutil.which("ollama")) or \
        os.path.isdir("/Applications/Ollama.app")


def check_running(url: str = "") -> str:
    """Ollama's version; :class:`LocalError` saying how to install or start
    it when nothing answers."""
    url = url or ollama_url()
    try:
        with _request(url + "/api/version", timeout=5) as response:
            return str(json.loads(response.read()).get("version") or "?")
    except (OSError, ValueError, urllib.error.URLError) as exc:
        if not installed():
            raise LocalError(f"Ollama is not installed. Get it from "
                             f"{DOWNLOAD_PAGE}, pull a model (for example "
                             f"`ollama pull qwen3:8b`), and try again.") \
                from exc
        raise LocalError(f"Ollama is not running at {url} "
                         f"({_reason(exc)}). Open the Ollama app, or run "
                         f"`ollama serve` in a terminal, and try again.") \
            from exc


def memory() -> int:
    """This machine's memory in bytes; 0 when it cannot be told."""
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return 0


def gib(size: int) -> str:
    """Bytes as Apple shows memory: binary GB, so a 16 GB Mac says 16."""
    value = size / 1024 ** 3
    return f"{value:.0f} GB" if value >= 10 else f"{value:.1f} GB"


@dataclass
class Model:
    name: str
    size: int = 0
    #: What Ollama says it can do ("tools", "completion", ...); empty when
    #: it did not say.
    capabilities: List[str] = field(default_factory=list)

    @property
    def tools(self) -> bool:
        return not self.capabilities or "tools" in self.capabilities

    def fits(self, total: int) -> bool:
        """Whether it leaves room on a machine with ``total`` bytes."""
        return not total or self.size + _HEADROOM <= total * 3 // 4


def models(url: str = "") -> List[Model]:
    """The models pulled into Ollama, largest first, without the copies
    this setup made; :class:`LocalError` when Ollama does not answer."""
    url = url or ollama_url()
    try:
        with _request(url + "/api/tags") as response:
            listed = json.loads(response.read()).get("models") or []
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise LocalError(f"Could not get Ollama's list of models: "
                         f"{_reason(exc)}") from exc
    out = []
    for entry in listed:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or entry.get("model") or "")
        if not name or name.startswith(PREFIX):
            continue
        try:
            size = int(entry.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        out.append(Model(name, size, _capabilities(url, name)))
    out.sort(key=lambda m: (-m.size, m.name))
    return out


def _capabilities(url: str, name: str) -> List[str]:
    try:
        with _request(url + "/api/show", {"model": name}) as response:
            caps = json.loads(response.read()).get("capabilities") or []
    except (OSError, ValueError, urllib.error.URLError):
        return []
    return [str(c) for c in caps] if isinstance(caps, list) else []


def recommended(found: List[Model], total: int) -> Optional[Model]:
    """The model to offer first: the largest with tool calling that leaves
    room; else the smallest with tool calling; None for none."""
    usable = [m for m in found if m.tools]
    if not usable:
        return None
    fitting = [m for m in usable if m.fits(total)]
    return fitting[0] if fitting else min(usable, key=lambda m: m.size)


def advice(chosen: Model, total: int) -> str:
    """What to expect from ``chosen`` on this machine, in a sentence or
    two."""
    room = f"{gib(chosen.size)} model, {gib(total)} of memory" if total \
        else f"{gib(chosen.size)} model"
    if total and not chosen.fits(total):
        return (f"{chosen.name} is too big for this machine ({room}): "
                f"expect it to be very slow, or to fail to load.")
    if total and total <= 16 * 1024 ** 3:
        return (f"Expect it to be slow ({room}): on a 16 GB MacBook Air "
                f"each step took 3 to 5 minutes.")
    return (f"A local model is slower than a cloud one ({room}); how slow "
            f"depends on the machine.")


def copy_name(name: str) -> str:
    """The name of the setup's copy of ``name``: yardarm-qwen3-8b."""
    return PREFIX + re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")


def make_copy(name: str, url: str = "") -> str:
    """Make :func:`copy_name` of ``name`` with a :data:`CONTEXT`-token
    window; its name."""
    url = url or ollama_url()
    copy = copy_name(name)
    try:
        with _request(url + "/api/create", {
                "model": copy, "from": name, "stream": False,
                "parameters": {"num_ctx": CONTEXT}},
                timeout=300) as response:
            answer = json.loads(response.read() or b"{}")
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise LocalError(f"Ollama could not make {copy} from {name}: "
                         f"{_reason(exc)}") from exc
    if isinstance(answer, dict) and answer.get("error"):
        raise LocalError(f"Ollama could not make {copy} from {name}: "
                         f"{answer['error']}")
    return copy


def ask(model: str, url: str = "", timeout: float = 900.0) -> str:
    """A short reply from ``model`` through the Anthropic-compatible API
    Claude Code uses; the first one loads the model, which takes a while."""
    url = url or ollama_url()
    try:
        with _request(url + "/v1/messages", {
                "model": model, "max_tokens": 64,
                "messages": [{"role": "user",
                              "content": "Reply with the one word: ready"}]},
                timeout=timeout, anthropic=True) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise LocalError(f"This Ollama has no Anthropic-compatible API "
                             f"for Claude Code, or no model {model!r} "
                             f"({_reason(exc)}). Update Ollama from "
                             f"{DOWNLOAD_PAGE} and try again.") from exc
        raise LocalError(f"{model} did not answer: {_reason(exc)}. "
                         f"{OLLAMA_TIPS}") from exc
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise LocalError(f"{model} did not answer: {_reason(exc)}. "
                         f"{OLLAMA_TIPS}") from exc
    return " ".join(str(block.get("text", "")) for block in
                    answer.get("content") or []
                    if isinstance(block, dict)).strip()


def profile_lines(model: str, url: str = "") -> List[str]:
    """The ``[agent:local]`` section: Claude Code on ``model`` (the
    setup's copy) through the local Ollama."""
    url = url or ollama_url()
    claude = config.BUILTIN_PROFILES["claude"]
    names = " ".join(f"{key}={model}" for key in (
        "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"))
    command = (f"env ANTHROPIC_BASE_URL={url} ANTHROPIC_AUTH_TOKEN=ollama "
               f"ANTHROPIC_API_KEY= API_TIMEOUT_MS={REQUEST_MS} {names} "
               + claude["command"].replace(
                   "claude -p", f"claude --model {model} -p", 1))
    return [
        f"[agent:{PROFILE}]",
        "; Written by ≡ > Local model: Claude Code on the local Ollama's",
        f"; {model} ({CONTEXT}-token context). Ollama must be running.",
        "; Setting up again rewrites this.",
        f"command = {command}",
        f"read_args = {claude['read_args']}",
        f"write_args = {claude['write_args']}",
        f"output = {claude['output']}",
    ]


@dataclass
class Outcome:
    model: str
    copy: str
    reply: str
    default: bool


def setup(name: str, make_default: bool = True, url: str = "") -> Outcome:
    """Make the long-context copy of ``name``, check it answers, then write
    the agent; the settings are not touched unless the reply came."""
    url = url or ollama_url()
    name = name.strip()
    if not name:
        raise LocalError("No model named.")
    if not shutil.which("claude"):
        raise LocalError("The agent is Claude Code talking to Ollama, and "
                         "there is no `claude` on the PATH. Install Claude "
                         "Code and try again.")
    check_running(url)
    found = {m.name: m for m in models(url)}
    if name not in found:
        raise LocalError(f"Ollama has no model {name!r}: pull it with "
                         f"`ollama pull {name}` and try again.")
    if not found[name].tools:
        raise LocalError(f"{name} cannot call tools, which Claude Code "
                         f"needs: choose another model.")
    copy = make_copy(name, url)
    reply = ask(copy, url)
    if not config.write_section(f"agent:{PROFILE}",
                                profile_lines(copy, url)):
        raise LocalError(f"Could not write {config.config_path()}.")
    if make_default and not config.save_value("agent", "use", PROFILE):
        raise LocalError(f"Could not write {config.config_path()}.")
    return Outcome(model=name, copy=copy, reply=reply, default=make_default)
