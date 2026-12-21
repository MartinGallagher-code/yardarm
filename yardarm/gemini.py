# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""An agent on Google's Gemini models: Google's own Gemini CLI, signed in
with a Gemini API key.

≡ > Google Gemini (or ``yardarm --gemini [MODEL]``) sets it up:

1. **The key.**  A Gemini API key (https://aistudio.google.com/apikey):
   the one already saved, the clipboard's, or typed.  It is kept in
   :func:`key_path`, which only its owner can read, and given to each run
   in its environment as ``GEMINI_API_KEY``: never on a command line, in
   the settings or in a log (see :class:`yardarm.agent.AgentRun`).
2. **The model**, chosen from the Gemini models the key can use.  Listing
   them is the first check of the key.
3. **A reply** is asked for with that key and model; a refused key or an
   unknown model stops the setup with nothing changed.
4. **The settings** get ``[agent:gemini]``, and, if you choose, it becomes
   the agent every project uses.

**Only the key pays.**  The Gemini CLI prefers a sign-in saved in its own
settings (a Google account, Vertex AI) over ``GEMINI_API_KEY``, so a run
could quietly use that instead.  Each run is therefore pointed at
:func:`cli_settings_path`, a settings file of yardarm's that the Gemini CLI
reads above the person's own and that says to sign in with the key.  The
Gemini CLI skips such a file unless only its owner can change it and the
folders above it, so it is kept beside the key, in a folder only its owner
can open.

The standard library only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import List, Optional

from . import config
from .ollamacloud import clean_key, clipboard, write_private

__all__ = ["clean_key", "clipboard"]

#: Google's Gemini API.
API_URL = "https://generativelanguage.googleapis.com"
#: The agent the setup writes.
PROFILE = "gemini"
#: The program that runs it.
PROGRAM = "gemini"
INSTALL = "npm install -g @google/gemini-cli"
#: Where the Gemini CLI looks for the key.
KEY_ENV = "GEMINI_API_KEY"
#: The Gemini CLI's name for signing in with that key.
AUTH_TYPE = "gemini-api-key"
#: Where the Gemini CLI reads the settings that override the person's own.
SETTINGS_ENV = "GEMINI_CLI_SYSTEM_SETTINGS_PATH"
KEYS_PAGE = "https://aistudio.google.com/apikey"
#: Offered when Google's list cannot be had (``yardarm --gemini`` with no
#: model named, and no list).
FALLBACK_MODEL = "gemini-2.5-pro"
#: Models that are not for writing code: speech, pictures, embeddings.
_NOT_FOR_CODE = ("embedding", "tts", "image", "audio", "live", "aqa",
                 "imagen", "veo", "robotics", "computer-use")


class GeminiError(Exception):
    """A step failed; the message says which and what to do."""


def key_path() -> str:
    """Where the API key is kept: beside the settings file."""
    return os.path.join(config.config_dir(), "gemini-key")


def cli_settings_path() -> str:
    """yardarm's settings for the Gemini CLI: sign in with the key."""
    return os.path.join(config.config_dir(), "gemini-cli-settings.json")


def saved_key() -> str:
    from .agent import read_key
    return read_key(key_path())


def save_key(key: str) -> None:
    """Keep ``key`` in :func:`key_path`, readable by its owner only."""
    write_private(key_path(), key + "\n")


def save_cli_settings() -> None:
    """Write :func:`cli_settings_path`, changeable by its owner only."""
    write_private(cli_settings_path(), json.dumps(
        {"security": {"auth": {"selectedType": AUTH_TYPE,
                               "enforcedType": AUTH_TYPE}}},
        indent=2) + "\n")


def _request(url: str, key: str, body: Optional[dict] = None,
             timeout: float = 30.0):
    headers = {"Content-Type": "application/json", "User-Agent": "yardarm",
               "x-goog-api-key": key}
    data = None if body is None else json.dumps(body).encode("utf-8")
    return urllib.request.urlopen(
        urllib.request.Request(url, data=data, headers=headers),
        timeout=timeout)


def _reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            error = detail.get("error")
            text = error.get("message") if isinstance(error, dict) else error
            return f"HTTP {exc.code}: {text or detail}"
        except (ValueError, OSError, AttributeError):
            return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return str(exc.reason)
    return str(exc)


def _refused(exc: urllib.error.HTTPError, reason: str) -> bool:
    """Google says a bad key with 400 (API_KEY_INVALID), 401 or 403."""
    return exc.code in (401, 403) or (
        exc.code == 400 and ("API_KEY" in reason or "API key" in reason))


def _key_error(reason: str) -> GeminiError:
    return GeminiError(f"Google refused the key ({reason}). Make a new one "
                       f"at {KEYS_PAGE}.")


def _version(name: str) -> tuple:
    found = re.match(r"gemini-(\d+)(?:\.(\d+))?", name)
    return (int(found.group(1)), int(found.group(2) or 0)) if found \
        else (0, 0)


def preferred(names: List[str]) -> str:
    """The model to offer first: the newest Pro, a released one before a
    preview; else the newest of any; "" for none."""
    if not names:
        return ""

    def rank(name: str) -> tuple:
        pro = bool(re.fullmatch(r"gemini-[\d.]+-pro(-preview.*)?", name))
        released = "preview" not in name and "exp" not in name
        return (pro, released, _version(name), name)

    return max(names, key=rank)


def models(key: str, url: str = API_URL) -> List[str]:
    """The Gemini models ``key`` can use to write code,
    :func:`preferred` first; raises :class:`GeminiError` when the list
    cannot be had or the key is refused."""
    key = clean_key(key)
    if not key:
        raise GeminiError(f"No API key. Make one at {KEYS_PAGE}.")
    names: set = set()
    token = ""
    for _ in range(20):                       # pages; Google's are long
        query = {"pageSize": "1000"}
        if token:
            query["pageToken"] = token
        address = (url.rstrip("/") + "/v1beta/models?"
                   + urllib.parse.urlencode(query))
        try:
            with _request(address, key) as response:
                page = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            reason = _reason(exc)
            if _refused(exc, reason):
                raise _key_error(reason) from exc
            raise GeminiError(f"Could not get Google's list of Gemini "
                              f"models: {reason}") from exc
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise GeminiError(f"Could not get Google's list of Gemini "
                              f"models: {_reason(exc)}") from exc
        for entry in page.get("models") or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            name = name[len("models/"):] if name.startswith("models/") \
                else name
            methods = entry.get("supportedGenerationMethods") or []
            if (name.startswith("gemini-") and "generateContent" in methods
                    and not any(part in name for part in _NOT_FOR_CODE)):
                names.add(name)
        token = str(page.get("nextPageToken") or "")
        if not token:
            break
    first = preferred(sorted(names))
    return ([first] + sorted(names - {first})) if first else []


def ask(key: str, model: str, url: str = API_URL,
        timeout: float = 120.0) -> str:
    """A short reply from ``model`` with ``key``: proof that the agent will
    be answered."""
    address = (url.rstrip("/") + "/v1beta/models/"
               + urllib.parse.quote(model, safe="") + ":generateContent")
    try:
        with _request(address, clean_key(key), {
                "contents": [{"role": "user", "parts": [
                    {"text": "Reply with the one word: ready"}]}]},
                timeout=timeout) as response:
            answer = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        reason = _reason(exc)
        if _refused(exc, reason):
            raise _key_error(reason) from exc
        if exc.code == 404:
            raise GeminiError(f"Gemini has no model {model!r} "
                              f"({reason}).") from exc
        raise GeminiError(f"{model} did not answer: {reason}") from exc
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise GeminiError(f"{model} did not answer: {_reason(exc)}") from exc
    texts = []
    for candidate in answer.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        for part in (content.get("parts") if isinstance(content, dict)
                     else None) or []:
            if isinstance(part, dict) and not part.get("thought"):
                texts.append(str(part.get("text", "")))
    return " ".join(texts).strip()


def profile_lines(model: str, key_file: str = "",
                  settings_file: str = "") -> List[str]:
    """The ``[agent:gemini]`` section: the Gemini CLI on ``model``."""
    settings_file = settings_file or cli_settings_path()
    command = (f"env {SETTINGS_ENV}={shlex.quote(settings_file)} "
               f"{PROGRAM} --model {shlex.quote(model)} --skip-trust "
               '-p "Carry out the task described on standard input." '
               "--output-format text {mode_args}")
    return [
        f"[agent:{PROFILE}]",
        "; Written by ≡ > Google Gemini: Google's Gemini CLI on",
        f"; {model}. The API key is in key_file, which only you can read;",
        "; each run gets it as key_env. Setting up again rewrites this.",
        f"command = {command}",
        "read_args = --approval-mode plan",
        "write_args = --approval-mode yolo",
        "output = text",
        f"key_file = {key_file or key_path()}",
        f"key_env = {KEY_ENV}",
    ]


@dataclass
class Outcome:
    model: str
    reply: str
    default: bool


def setup(model: str, key: str, make_default: bool = True,
          url: str = API_URL) -> Outcome:
    """Check ``key`` and ``model`` with a reply, then keep the key and write
    the agent; nothing is changed unless the reply came."""
    model, key = model.strip(), clean_key(key)
    if not model:
        raise GeminiError("No model named.")
    if not key:
        raise GeminiError(f"No API key. Make one at {KEYS_PAGE}.")
    if not shutil.which(PROGRAM):
        raise GeminiError(f"The agent is Google's Gemini CLI, and there is "
                          f"no `{PROGRAM}` on the PATH. Install it "
                          f"({INSTALL}) and try again.")
    reply = ask(key, model, url)
    save_key(key)
    save_cli_settings()
    if not config.write_section(f"agent:{PROFILE}", profile_lines(model)):
        raise GeminiError(f"Could not write {config.config_path()}.")
    if make_default and not config.save_value("agent", "use", PROFILE):
        raise GeminiError(f"Could not write {config.config_path()}.")
    return Outcome(model=model, reply=reply, default=make_default)
