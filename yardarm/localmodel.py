# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""Setting up a local model, and an agent that works with it.

≡ > Local model (or ``yardarm --local-model``) does it all:

1. **Ollama.**  If no Ollama server answers at :data:`OLLAMA_URL`, one is
   found -- on the ``PATH``, in the Ollama app, or yardarm's own copy -- or
   downloaded from Ollama's latest GitHub release (checked against the
   release's ``sha256sum.txt``) into yardarm's data folder, and started.
2. **The model** is pulled into Ollama, and must be able to call tools: an
   agent that cannot read and edit files is no use.
3. **Its context** is set to :data:`CONTEXT` tokens in a model of its own,
   ``yardarm-<model>``: Ollama gives small machines a 4k context by
   default, far too little for an agent's prompt.
4. **A reply** is asked for through Ollama's Anthropic-compatible API, the
   one Claude Code talks to.
5. **The settings** get an ``[agent:local]`` section: Claude Code, pointed
   at Ollama and the new model, with the server's address so that yardarm
   starts Ollama again before a run if it has stopped (after a restart of
   the machine, say).  It can be made the agent every project uses.

Everything here is the standard library: HTTP with :mod:`urllib`, the
archive with :mod:`tarfile` (or ``tar --zstd`` for Linux's archives).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from . import config

#: Where Ollama listens unless told otherwise.
OLLAMA_URL = "http://127.0.0.1:11434"
#: Ollama's newest release, one file each.
RELEASES = "https://github.com/ollama/ollama/releases/latest/download/"
#: The context the agent's model gets, in tokens; Ollama asks for 64k or
#: more for coding agents.
CONTEXT = 65536
#: The name of the agent the setup writes.
PROFILE = "local"
#: Memory a model needs beyond its own size: the 64k context and room to
#: work, in GB.
OVERHEAD_GB = 5.0
#: The share of the machine's memory a model and its context may take.
MEMORY_SHARE = 0.75


@dataclass(frozen=True)
class Choice:
    """A model the setup offers."""

    tag: str
    size_gb: float
    note: str


#: Models that call tools well enough for a coding agent, largest first.
#: The sizes are the downloads' (December 2026); the pull shows the real one.
CATALOGUE = (
    Choice("qwen3.5:35b", 22.1, "Qwen 3.5 35B, the strongest here"),
    Choice("qwen3-coder:30b", 18.6, "Qwen3-Coder 30B, made for coding agents"),
    Choice("qwen3.5:27b", 17.5, "Qwen 3.5 27B"),
    Choice("devstral", 14.3, "Devstral 24B, made for coding agents"),
    Choice("gpt-oss:20b", 13.8, "OpenAI's gpt-oss 20B"),
    Choice("qwen3.5:9b", 6.6, "Qwen 3.5 9B, for 16-24 GB machines"),
)


class SetupError(Exception):
    """A step failed; the message says which and what to do."""


class TooOld(SetupError):
    """The Ollama answering is too old for the model asked for."""


class Cancelled(SetupError):
    """The person stopped the setup."""


#: progress(what, done, total): ``total`` is 0 when it is not known.
Progress = Callable[[str, int, int], None]


def _quiet(what: str, done: int, total: int) -> None:
    pass


# -- the machine ----------------------------------------------------------------
def memory_gb() -> float:
    """The machine's memory in GB as Apple and the model sizes count it
    (2**30 bytes: a 16 GB Mac is 16), or 0 when it cannot be told."""
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and size > 0:
            return pages * size / 2**30
    except (ValueError, OSError, AttributeError):
        pass
    try:
        out = subprocess.run(["sysctl", "-n", "hw.memsize"],
                             capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip()) / 2**30
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def fits(choice: Choice, memory: float) -> bool:
    """Whether ``choice`` and its context fit in ``memory`` GB."""
    return memory <= 0 or choice.size_gb + OVERHEAD_GB <= memory * MEMORY_SHARE


def recommended(memory: float) -> Choice:
    """The largest model that fits, or the smallest when none does."""
    for choice in CATALOGUE:
        if fits(choice, memory):
            return choice
    return CATALOGUE[-1]


def variant_name(tag: str) -> str:
    """The model yardarm makes from ``tag``, with the agent's context."""
    base = tag.strip().split("/")[-1]
    return "yardarm-" + base.replace(":", "-")


def data_dir() -> str:
    """yardarm's data folder: $XDG_DATA_HOME/yardarm, or
    ~/.local/share/yardarm."""
    base = os.environ.get("XDG_DATA_HOME") or \
        os.path.expanduser("~/.local/share")
    return os.path.join(base, "yardarm")


def own_ollama_dir() -> str:
    return os.path.join(data_dir(), "ollama")


def find_ollama() -> str:
    """The ``ollama`` program: yardarm's own copy (it is only there
    because another was missing or too old), on the PATH, or inside the
    Ollama app; "" when there is none."""
    own = own_ollama_dir()
    places = [os.path.join(own, "ollama"), os.path.join(own, "bin", "ollama")]
    for place in places:
        if os.path.isfile(place) and os.access(place, os.X_OK):
            return place
    found = shutil.which("ollama")
    if found:
        return found
    places = []
    for apps in ("/Applications", os.path.expanduser("~/Applications")):
        places.append(os.path.join(apps, "Ollama.app", "Contents",
                                   "Resources", "ollama"))
    for place in places:
        if os.path.isfile(place) and os.access(place, os.X_OK):
            return place
    return ""


def asset_name(system: str = "", machine: str = "") -> str:
    """The release file for this machine, or "" when there is none."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    if system == "darwin":
        return "ollama-darwin.tgz"
    if system == "linux":
        if machine in ("x86_64", "amd64"):
            return "ollama-linux-amd64.tar.zst"
        if machine in ("aarch64", "arm64"):
            return "ollama-linux-arm64.tar.zst"
    return ""


# -- HTTP ---------------------------------------------------------------------
def _request(url: str, body: Optional[dict] = None, timeout: float = 30.0,
             headers: Optional[dict] = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "User-Agent": "yardarm",
        **(headers or {})})
    return urllib.request.urlopen(request, timeout=timeout)


def _error_text(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            return str(detail.get("error") or detail)
        except (ValueError, OSError):
            return f"HTTP {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return str(exc.reason)
    return str(exc)


def server_version(url: str = OLLAMA_URL, timeout: float = 2.0) -> str:
    """The Ollama version answering at ``url``, or "" when none answers."""
    try:
        with _request(url.rstrip("/") + "/api/version",
                      timeout=timeout) as response:
            return str(json.loads(response.read()).get("version", "?"))
    except (OSError, ValueError):
        return ""


# -- getting Ollama -------------------------------------------------------------
def _fetch(url: str, path: str, what: str, progress: Progress,
           cancel: threading.Event) -> str:
    """Download ``url`` to ``path``; its sha256."""
    digest = hashlib.sha256()
    try:
        with _request(url, timeout=60) as response, \
                open(path, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel.is_set():
                    raise Cancelled("stopped")
                block = response.read(1 << 20)
                if not block:
                    break
                handle.write(block)
                digest.update(block)
                done += len(block)
                progress(what, done, total)
    except (OSError, urllib.error.URLError) as exc:
        raise SetupError(f"Could not download {url}: {_error_text(exc)}") from exc
    return digest.hexdigest()


def _extract(archive: str, into: str) -> None:
    if archive.endswith((".tgz", ".tar.gz")):
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar.getmembers():
                name = os.path.normpath(member.name)
                if name.startswith(("..", "/")) or member.issym() and \
                        os.path.isabs(member.linkname):
                    raise SetupError(f"The archive has an unsafe path: "
                                     f"{member.name}")
            if hasattr(tarfile, "data_filter"):
                tar.extractall(into, filter="data")
            else:                                 # Python before 3.9.17
                tar.extractall(into)
        return
    try:
        subprocess.run(["tar", "--zstd", "-xf", archive, "-C", into],
                       check=True, capture_output=True, timeout=1800)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetupError(
            "Could not unpack Ollama's .tar.zst archive: tar needs zstd. "
            "Install zstd (apt install zstd, or dnf install zstd), or "
            "install Ollama yourself (https://ollama.com/download), then "
            f"try again. ({exc})") from exc


def download_ollama(progress: Progress = _quiet,
                    cancel: Optional[threading.Event] = None,
                    releases: str = RELEASES) -> str:
    """Download and unpack Ollama into yardarm's data folder; the path of
    its ``ollama`` program."""
    cancel = cancel or threading.Event()
    asset = asset_name()
    if not asset:
        raise SetupError(
            f"There is no Ollama download for {platform.system()} "
            f"{platform.machine()} that yardarm knows. Install Ollama "
            "yourself (https://ollama.com/download) and try again.")
    try:
        with _request(releases + "sha256sum.txt", timeout=60) as response:
            sums = response.read().decode("utf-8", "replace")
    except (OSError, urllib.error.URLError) as exc:
        raise SetupError(f"Could not read Ollama's checksums: "
                         f"{_error_text(exc)}") from exc
    wanted = ""
    for line in sums.splitlines():
        parts = line.split()
        if len(parts) == 2 and os.path.basename(parts[1]) == asset:
            wanted = parts[0].lower()
    if not wanted:
        raise SetupError(f"Ollama's release lists no checksum for {asset}.")
    target = own_ollama_dir()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    work = tempfile.mkdtemp(prefix="ollama-", dir=os.path.dirname(target))
    try:
        archive = os.path.join(work, asset)
        got = _fetch(releases + asset, archive, "Downloading Ollama",
                     progress, cancel)
        if got != wanted:
            raise SetupError(f"{asset} did not match its checksum; nothing "
                             f"was installed.")
        progress("Unpacking Ollama", 0, 0)
        unpacked = os.path.join(work, "ollama")
        os.makedirs(unpacked)
        _extract(archive, unpacked)
        if os.path.isdir(target):
            shutil.rmtree(target)
        os.replace(unpacked, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    found = ""
    for place in (os.path.join(target, "ollama"),
                  os.path.join(target, "bin", "ollama")):
        if os.path.isfile(place):
            found = place
    if not found:
        raise SetupError(f"The Ollama download had no ollama program in it "
                         f"({target}).")
    os.chmod(found, os.stat(found).st_mode | 0o111)
    return found


def serve_command(binary: str) -> str:
    """The settings' ``serve`` line that starts Ollama with ``binary``."""
    return f"{shlex.quote(binary)} serve"


def server_log() -> str:
    return os.path.join(data_dir(), "ollama-serve.log")


def start_server(url: str, command: str, wait: float = 60.0
                 ) -> Tuple[Optional[subprocess.Popen], str]:
    """Start ``command`` (an Ollama server) for ``url``: the process and
    "" once it answers, else what went wrong.

    The server is started in a session of its own, so it outlives the run
    and yardarm and serves the next run too.
    """
    if not command.strip():
        return None, f"nothing answers at {url}, and no serve command is set"
    os.makedirs(data_dir(), exist_ok=True)
    env = dict(os.environ)
    host = url.split("://", 1)[-1].rstrip("/")
    env.setdefault("OLLAMA_HOST", host)
    try:
        with open(server_log(), "ab") as log:
            process = subprocess.Popen(
                shlex.split(command), stdin=subprocess.DEVNULL, stdout=log,
                stderr=log, env=env, start_new_session=True)
    except (OSError, ValueError) as exc:
        return None, f"could not start {command!r}: {exc}"
    deadline = time.time() + wait
    while time.time() < deadline:
        if server_version(url):
            return process, ""
        if process.poll() is not None:
            break
        time.sleep(0.5)
    stop_server(process, url)
    return None, (f"started {command!r}, but nothing answered at {url}; "
                  f"see {server_log()}")


def stop_server(process: subprocess.Popen, url: str,
                wait: float = 15.0) -> None:
    """Stop a server :func:`start_server` started, and wait until nothing
    answers at ``url``."""
    for sig_send in (process.terminate, process.kill):
        if process.poll() is None:
            try:
                sig_send()
                process.wait(wait)
            except (OSError, subprocess.TimeoutExpired):
                continue
    deadline = time.time() + wait
    while server_version(url, timeout=1.0) and time.time() < deadline:
        time.sleep(0.3)


def ensure_server(url: str, command: str, wait: float = 60.0) -> str:
    """Start ``command`` unless something answers at ``url`` already; ""
    once one answers, else what went wrong."""
    if server_version(url):
        return ""
    return start_server(url, command, wait)[1]


# -- the model -----------------------------------------------------------------
def pull(url: str, tag: str, progress: Progress = _quiet,
         cancel: Optional[threading.Event] = None) -> None:
    """Pull ``tag`` into Ollama, saying how far it has got."""
    cancel = cancel or threading.Event()
    try:
        with _request(url + "/api/pull", {"model": tag, "stream": True},
                      timeout=120) as response:
            for raw in response:
                if cancel.is_set():
                    raise Cancelled("stopped")
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if event.get("error"):
                    _refused(tag, str(event["error"]))
                status = str(event.get("status", ""))
                if status.startswith("pulling") and event.get("total"):
                    status = f"Downloading {tag}"
                progress(status, int(event.get("completed") or 0),
                         int(event.get("total") or 0))
                if status == "success":
                    return
    except (OSError, urllib.error.URLError) as exc:
        _refused(tag, _error_text(exc), exc)
    raise SetupError(f"Ollama stopped pulling {tag} before it finished.")


def _refused(tag: str, text: str, cause: Optional[Exception] = None):
    """Raise the pull's refusal: :class:`TooOld` when Ollama says the model
    needs a newer Ollama."""
    kind = TooOld if "newer version" in text.lower() else SetupError
    raise kind(f"Ollama could not pull {tag}: {text.strip()}") from cause


def capabilities(url: str, model: str) -> List[str]:
    try:
        with _request(url + "/api/show", {"model": model},
                      timeout=60) as response:
            return [str(c) for c in
                    json.loads(response.read()).get("capabilities") or []]
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise SetupError(f"Ollama could not describe {model}: "
                         f"{_error_text(exc)}") from exc


def create_variant(url: str, base: str, name: str,
                   context: int = CONTEXT) -> None:
    """Make ``name``: ``base`` with a ``context``-token context."""
    try:
        with _request(url + "/api/create", {
                "model": name, "from": base,
                "parameters": {"num_ctx": context}, "stream": False},
                timeout=600) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise SetupError(f"Ollama could not make {name}: {_error_text(exc)}") from exc
    if answer.get("error") or answer.get("status") != "success":
        raise SetupError(f"Ollama could not make {name}: "
                         f"{answer.get('error') or answer}")


def ask(url: str, model: str, timeout: float = 600.0) -> str:
    """A short reply from ``model`` through the Anthropic-compatible API
    Claude Code uses: proof that the agent will be answered."""
    try:
        with _request(url + "/v1/messages", {
                "model": model, "max_tokens": 64,
                "messages": [{"role": "user",
                              "content": "Reply with the one word: ready"}]},
                timeout=timeout,
                headers={"x-api-key": "ollama",
                         "anthropic-version": "2023-06-01"}) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise SetupError(f"{model} did not answer through Ollama's "
                         f"Anthropic API: {_error_text(exc)}") from exc
    text = " ".join(str(block.get("text", "")) for block in
                    answer.get("content") or [] if isinstance(block, dict))
    return text.strip()


# -- the settings ---------------------------------------------------------------
def profile_lines(url: str, model: str, serve: str) -> List[str]:
    """The ``[agent:local]`` section: Claude Code on ``model`` at ``url``."""
    claude = config.BUILTIN_PROFILES["claude"]
    names = " ".join(f"{key}={model}" for key in (
        "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"))
    command = (f"env ANTHROPIC_BASE_URL={url} ANTHROPIC_AUTH_TOKEN=ollama "
               f"ANTHROPIC_API_KEY= {names} "
               + claude["command"].replace(
                   "claude -p", f"claude --model {model} -p", 1))
    return [
        f"[agent:{PROFILE}]",
        "; Written by yardarm's local model setup (≡ > Local model): Claude",
        f"; Code on {model}, served by Ollama at {url}. Setting up another",
        "; model rewrites this section.",
        f"command = {command}",
        f"read_args = {claude['read_args']}",
        f"write_args = {claude['write_args']}",
        f"output = {claude['output']}",
        "; Before a run yardarm starts the server with `serve` if nothing",
        "; answers at `server`.",
        f"server = {url}",
        f"serve = {serve}",
    ]


@dataclass
class Outcome:
    """What the setup did."""

    model: str
    variant: str
    profile: str = PROFILE
    default: bool = False
    notes: List[str] = field(default_factory=list)


def setup(tag: str, make_default: bool = True, progress: Progress = _quiet,
          cancel: Optional[threading.Event] = None, url: str = OLLAMA_URL,
          releases: str = RELEASES) -> Outcome:
    """Everything: Ollama, ``tag`` pulled and given the agent's context, a
    reply asked for, and the settings written.  Raises :class:`SetupError`
    saying what went wrong; the settings change only when all else worked.
    """
    cancel = cancel or threading.Event()
    tag = tag.strip()
    if not tag:
        raise SetupError("No model named.")
    if not shutil.which("claude"):
        raise SetupError(
            "The local agent is Claude Code talking to Ollama, and there is "
            "no `claude` on the PATH. Install Claude Code "
            "(https://claude.com/claude-code) and try again.")
    url = url.rstrip("/")
    outcome = Outcome(model=tag, variant=variant_name(tag))
    binary = find_ollama()
    progress("Looking for Ollama", 0, 0)
    version = server_version(url)
    started: Optional[subprocess.Popen] = None

    def download() -> str:
        got = download_ollama(progress, cancel, releases)
        outcome.notes.append(f"Ollama downloaded to {os.path.dirname(got)}")
        return got

    def start() -> subprocess.Popen:
        progress("Starting Ollama", 0, 0)
        process, problem = start_server(url, serve_command(binary))
        if process is None:
            raise SetupError(f"Ollama would not start: {problem}")
        outcome.notes.append(f"Ollama {server_version(url)} started at {url}")
        return process

    if version:
        outcome.notes.append(f"Ollama {version} was already running at {url}")
    else:
        if not binary:
            binary = download()
        started = start()
    if cancel.is_set():
        raise Cancelled("stopped")
    try:
        pull(url, tag, progress, cancel)
    except TooOld:
        if started is None:
            raise SetupError(
                f"The Ollama already running at {url} (version {version}) "
                f"is too old for {tag}. Update it -- quit the Ollama app and "
                f"install the latest from https://ollama.com/download, or "
                f"stop that server so yardarm starts its own -- then try "
                f"again.") from None
        progress(f"Ollama {server_version(url)} is too old for {tag}: "
                 f"getting the latest", 0, 0)
        stop_server(started, url)
        binary = download()
        started = start()
        pull(url, tag, progress, cancel)
    if "tools" not in capabilities(url, tag):
        raise SetupError(f"{tag} cannot call tools, and an agent must, to "
                         f"read and change files. Choose another model.")
    progress(f"Giving {tag} a {CONTEXT // 1024}k context", 0, 0)
    create_variant(url, tag, outcome.variant)
    if cancel.is_set():
        raise Cancelled("stopped")
    progress(f"Asking {outcome.variant} for a reply (loading it)", 0, 0)
    reply = ask(url, outcome.variant)
    outcome.notes.append(f"{outcome.variant} answered: {reply[:40]!r}")
    lines = profile_lines(url, outcome.variant,
                          serve_command(binary) if binary else "")
    if not config.write_section(f"agent:{PROFILE}", lines):
        raise SetupError(f"Could not write {config.config_path()}.")
    if make_default:
        if not config.save_value("agent", "use", PROFILE):
            raise SetupError(f"Could not write {config.config_path()}.")
        outcome.default = True
    return outcome


def describe(what: str, done: int, total: int) -> str:
    """One line for the status line or the terminal."""
    if total:
        return (f"{what}: {done / 1e9:.1f} of {total / 1e9:.1f} GB "
                f"({100 * done // total}%)")
    return what
