# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""An agent on Ollama's cloud models: Claude Code, with Ollama's servers
answering instead of Anthropic's.

≡ > Ollama cloud (or ``yardarm --ollama-cloud [MODEL]``) sets it up:

1. **The key.**  An Ollama API key (https://ollama.com/settings/keys):
   the one already saved, the clipboard's, or typed.  It is kept in
   :func:`key_path`, which only its owner can read, and given to each run
   in its environment: never on a command line, in the settings or in a
   log (see :class:`yardarm.agent.AgentRun`).
2. **The model**, chosen from Ollama's list of cloud models.
3. **A reply** is asked for with that key and model, through the
   Anthropic-compatible API Claude Code uses; a refused key or an unknown
   model stops the setup with nothing changed.
4. **The settings** get ``[agent:ollama-cloud]``, and, if you choose, it
   becomes the agent every project uses.

Nothing runs on this machine but Claude Code itself, so a small computer
does as well as a large one.  The standard library only.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import List

from . import config

#: Ollama's cloud, which speaks Anthropic's API under /v1/messages.
CLOUD_URL = "https://ollama.com"
#: The agent the setup writes.
PROFILE = "ollama-cloud"
#: The model offered first: the coding model Ollama's own Claude Code
#: guide uses.
DEFAULT_MODEL = "kimi-k2.7-code"
#: Where Claude Code looks for a bearer token.
KEY_ENV = "ANTHROPIC_AUTH_TOKEN"
KEYS_PAGE = "https://ollama.com/settings/keys"


class CloudError(Exception):
    """A step failed; the message says which and what to do."""


def key_path() -> str:
    """Where the API key is kept: beside the settings file."""
    return os.path.join(config.config_dir(), "ollama-cloud-key")


def saved_key() -> str:
    from .agent import read_key
    return read_key(key_path())


def save_key(key: str) -> None:
    """Keep ``key`` in :func:`key_path`, readable by its owner only."""
    write_private(key_path(), key + "\n")


def write_private(path: str, text: str) -> None:
    """Write ``text`` to ``path`` all at once, readable and changeable by
    its owner only."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fresh = path + ".new"
    fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(fresh, 0o600)
    os.replace(fresh, path)


def clean_key(text: str) -> str:
    """A pasted key without spaces or line breaks."""
    return "".join((text or "").split())


def clipboard() -> str:
    """The clipboard's text (pbpaste, wl-paste, xclip or xsel), or ""."""
    for argv in (["pbpaste"], ["wl-paste", "--no-newline"],
                 ["xclip", "-o", "-selection", "clipboard"],
                 ["xsel", "--clipboard", "--output"]):
        if shutil.which(argv[0]):
            try:
                out = subprocess.run(argv, capture_output=True, text=True,
                                     timeout=5)
            except (OSError, subprocess.SubprocessError):
                continue
            if out.returncode == 0:
                return out.stdout
    return ""


def _request(url: str, body: dict | None = None, key: str = "",
             timeout: float = 30.0):
    headers = {"Content-Type": "application/json", "User-Agent": "yardarm"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
        headers["anthropic-version"] = "2023-06-01"
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.urlopen(
        urllib.request.Request(url, data=data, headers=headers),
        timeout=timeout)


def models(url: str = CLOUD_URL) -> List[str]:
    """Ollama's cloud models, :data:`DEFAULT_MODEL` first; raises
    :class:`CloudError` when the list cannot be had."""
    try:
        with _request(url.rstrip("/") + "/api/tags") as response:
            listed = json.loads(response.read()).get("models") or []
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise CloudError(f"Could not get Ollama's list of cloud models: "
                         f"{_reason(exc)}") from exc
    names = sorted({str(m.get("name") or m.get("model") or "")
                    for m in listed if isinstance(m, dict)} - {""})
    if DEFAULT_MODEL in names:
        names.remove(DEFAULT_MODEL)
        names.insert(0, DEFAULT_MODEL)
    return names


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


def ask(key: str, model: str, url: str = CLOUD_URL,
        timeout: float = 120.0) -> str:
    """A short reply from ``model`` with ``key``: proof that the agent will
    be answered."""
    try:
        with _request(url.rstrip("/") + "/v1/messages", {
                "model": model, "max_tokens": 64,
                "messages": [{"role": "user",
                              "content": "Reply with the one word: ready"}]},
                key=key, timeout=timeout) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise CloudError(f"Ollama refused the key ({_reason(exc)}). "
                             f"Make a new one at {KEYS_PAGE}.") from exc
        if exc.code == 404:
            raise CloudError(f"Ollama's cloud has no model {model!r} "
                             f"({_reason(exc)}).") from exc
        raise CloudError(f"{model} did not answer: {_reason(exc)}") from exc
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise CloudError(f"{model} did not answer: {_reason(exc)}") from exc
    return " ".join(str(block.get("text", "")) for block in
                    answer.get("content") or []
                    if isinstance(block, dict)).strip()


def profile_lines(model: str, url: str = CLOUD_URL,
                  key_file: str = "") -> List[str]:
    """The ``[agent:ollama-cloud]`` section: Claude Code on ``model``."""
    claude = config.BUILTIN_PROFILES["claude"]
    names = " ".join(f"{key}={model}" for key in (
        "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"))
    command = (f"env ANTHROPIC_BASE_URL={url} ANTHROPIC_API_KEY= {names} "
               + claude["command"].replace(
                   "claude -p", f"claude --model {model} -p", 1))
    return [
        f"[agent:{PROFILE}]",
        "; Written by ≡ > Ollama cloud: Claude Code on Ollama's cloud model",
        f"; {model}. The API key is in key_file, which only you can read;",
        "; each run gets it as key_env. Setting up again rewrites this.",
        f"command = {command}",
        f"read_args = {claude['read_args']}",
        f"write_args = {claude['write_args']}",
        f"output = {claude['output']}",
        f"key_file = {key_file or key_path()}",
        f"key_env = {KEY_ENV}",
    ]


@dataclass
class Outcome:
    model: str
    reply: str
    default: bool


def setup(model: str, key: str, make_default: bool = True,
          url: str = CLOUD_URL) -> Outcome:
    """Check ``key`` and ``model`` with a reply, then keep the key and write
    the agent; nothing is changed unless the reply came."""
    model, key = model.strip(), clean_key(key)
    if not model:
        raise CloudError("No model named.")
    if not key:
        raise CloudError(f"No API key. Make one at {KEYS_PAGE}.")
    if not shutil.which("claude"):
        raise CloudError("The agent is Claude Code talking to Ollama's cloud,"
                         " and there is no `claude` on the PATH. Install "
                         "Claude Code and try again.")
    reply = ask(key, model, url)
    save_key(key)
    if not config.write_section(f"agent:{PROFILE}",
                                profile_lines(model, url)):
        raise CloudError(f"Could not write {config.config_path()}.")
    if make_default and not config.save_value("agent", "use", PROFILE):
        raise CloudError(f"Could not write {config.config_path()}.")
    return Outcome(model=model, reply=reply, default=make_default)
