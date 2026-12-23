# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
"""yardarm's configuration file.

Everything lives in one INI file, created with commented defaults on first
use::

    ~/.config/yardarm/config.ini      ($XDG_CONFIG_HOME honoured)

It says where the projects live, which agent does the work and how it is
run, how many runs go at once, and how the screen looks.  Each project can
override the agent and its own parallelism in its ``project.json``.
"""

from __future__ import annotations

import configparser
import os
import re
import shlex
from dataclasses import dataclass, field
from typing import Dict, Tuple

from .guard import DEFAULT_TEST_FILES

DEFAULT_ROOT = "~/yardarm-projects"
#: Where the projects lived when yardarm was called dropbuild: used when it
#: exists and the new place does not, so nothing has to move.
OLD_ROOT = "~/dropbuild-projects"

#: The agents yardarm knows how to run without being told.  A section
#: ``[agent:<name>]`` in the file overrides one of these or adds another.
#:
#: ``command`` is split like a shell line; ``{mode_args}`` there becomes the
#: read-only or the read-write arguments, whichever the stage needs, and
#: ``{last_message}``, ``{workspace}``, ``{project}``, ``{ticket}`` and
#: ``{stage}`` become what they say.  The prompt goes in on standard input.
BUILTIN_PROFILES: Dict[str, Dict[str, str]] = {
    "codex": {
        "command": "codex exec --skip-git-repo-check {mode_args} "
                   "-o {last_message} -",
        "read_args": "--sandbox read-only",
        "write_args": "--sandbox workspace-write",
        "output": "text",
    },
    "claude": {
        "command": 'claude -p "Carry out the task described on standard '
                   'input." --output-format stream-json --verbose {mode_args}',
        "read_args": "--tools Read,Glob,Grep --permission-mode dontAsk",
        "write_args": "--permission-mode acceptEdits "
                      "--allowedTools Bash,Read,Edit,Write,Glob,Grep",
        "output": "claude-stream-json",
    },
}

#: The agent used when nothing says otherwise.
DEFAULT_AGENT = "codex"

#: The most parallel runs one ticket's stage may be fanned out into.
MAX_FAN_OUT = 8

#: The stages that can have an agent of their own (``use_<stage>``).
STAGE_AGENT_KEYS = ("design", "design_review", "implement", "test",
                    "review")

#: How an agent's output is read: plain text, Claude Code's JSON events, or
#: the Antigravity CLI's (which also takes its task as a JSON message).
OUTPUT_KINDS = ("text", "claude-stream-json", "agy-stream-json")

DEFAULT_CONFIG = """\
; yardarm configuration.

[workspace]
; Where the projects live: one directory per project, and everything about a
; project -- its requirements, tickets, logs and code -- inside it.
root = ~/yardarm-projects
; Commit the project's code with git each time a ticket passes its tests.
git = yes

[agent]
; Which agent does the work: codex (the default) or claude, or the name of an
; [agent:<name>] section of your own.  A project can choose its own.
use = codex
; An agent for one stage of every project, so that the agent that judges a
; ticket need not be the one that built it: use_design, use_design_review,
; use_implement, use_test, use_review.  Blank uses the project's agent.  A
; project can set its own per stage (Project > Agent > By stage).
use_design =
use_design_review =
use_implement =
use_test =
use_review =
; Which files a tester may change: the tests.  A pattern ending in / is a
; directory anywhere in the path; any other is matched against the file's
; name.  A tester's change to any other file is undone and fails the ticket.
test_files = tests/, test/, __tests__/, spec/, test_*.py, *_test.py, conftest.py, *_test.go, *.test.js, *.test.ts, *.spec.js, *.spec.ts, *_spec.rb
; How many agent runs may go at once, across every project.  Each run is
; many processes -- the agent, a shell per command, builds, installs, tests --
; so keep this small on a laptop.
max_parallel = 2
; How many tickets of one project may be worked on at once.
project_parallel = 1
; How many testers may check one ticket at once.  Above 1, a ticket's
; acceptance criteria are shared out among that many test runs going side by
; side, and the ticket passes only if every one of them passes.  Each tester
; is a run of its own and counts toward max_parallel.  A project can set its
; own (Project > Parallel work).
fan_out = 1
; If the agents' processes, all of them together, ever pass this many, every
; run is stopped and every project paused, before they take the machine
; over.  0 turns the check off.
max_processes = 300
; The share of the machine's memory, in percent, the agents together may
; use.  Past it every run is stopped and every project paused.  0 turns the
; check off.
max_memory = 50
; How much lower than your own programs the agents run (0 to 19), so the
; machine stays responsive while they work.  0 runs them at normal priority.
nice = 10
; How many times a ticket may fail to build or fail its tests before it is
; moved to Blocked for a person to look at.
max_attempts = 3
; A ticket that fails testing max_attempts times goes back to be fixed, with
; the failures in front of the agent and its attempts afresh, this many times
; before it stays in Blocked.  0 leaves it in Blocked at once.
fix_rounds = 2
; How many tries the design stage gets to fill in every field of a ticket's
; design document well before the ticket is blocked.
design_attempts = 3
; A run that takes longer than this many minutes is stopped and counted as
; a failure.
timeout_minutes = 60
; Whether a code ticket that passes testing has its diff reviewed, by up to
; three reviewers side by side (correctness, the tests, and security, errors
; and scope), before it goes to Review.  A blocking finding sends it back.
; A project can turn it on or off for itself (Project > Code review).
review = yes
; Whether a code ticket's design, once every field clears its bar, is read by
; a reviewer before it is built: correctness and completeness, whether every
; criterion has a test that can fail, and security, errors and scope -- what
; the code review would otherwise find after the build.  A blocking finding
; sends the design back to be rewritten, and counts as a design attempt.  A
; project can turn it on or off for itself (Project > Design review).
design_review = yes
; Whether planning (P) first has the agent read the requirements and ask
; you about what they leave open; your answers are added to them, under
; Decisions, before the tickets are planned.
questions = yes
; How long the project's own checks (its check command, run by yardarm
; after a tester's PASS) may take before they are stopped and fail.
check_minutes = 15
; Before a code ticket passes testing, try the project's run command the way
; a person runs it: on a clean copy of the ticket's files (no .venv,
; node_modules or other untracked setup), in a terminal, with nothing typed.
; It must exit with status 0, or keep running (a server, a program waiting
; for you) with nothing printed for start_quiet_seconds; anything else
; sends the ticket back.  no turns the start check off.
start_check = yes
start_minutes = 5
start_quiet_seconds = 20
; The most tokens (read and written, not counting cached reads) one ticket
; may use before it is moved to Blocked for a person to look at; 0 for no
; cap.  Moving the ticket on again gives it the same allowance afresh.
ticket_tokens = 0
; Dollars per million tokens, to show a price beside the tokens for agents
; that do not give one (Claude Code gives its own).  0 shows none.  On a
; subscription the tokens are what count.
usd_per_million_input = 0
usd_per_million_output = 0

; Each agent: the command (split like a shell line), the arguments for
; stages that only read (design, planning) and for stages that change the
; code (implementing, testing), and how to read its output.  In the command,
; {mode_args} becomes one of those argument lists, {last_message} a file the
; agent writes its final message to, and {workspace}, {project}, {ticket}
; and {stage} what they say.  The prompt is sent on standard input.

[agent:codex]
command = codex exec --skip-git-repo-check {mode_args} -o {last_message} -
read_args = --sandbox read-only
write_args = --sandbox workspace-write
output = text

[agent:claude]
command = claude -p "Carry out the task described on standard input." --output-format stream-json --verbose {mode_args}
read_args = --tools Read,Glob,Grep --permission-mode dontAsk
write_args = --permission-mode acceptEdits --allowedTools Bash,Read,Edit,Write,Glob,Grep
output = claude-stream-json
; Models (≡ > Models sets these): model for every run, model_<stage> for a
; stage (design, plan, implement, test, review, ...), and model_simple,
; model_moderate, model_complex for building, testing and reviewing a ticket
; as complex as that.  Blank: the agent's own default.  For example:
;   model = sonnet
;   model_design = fable
;   model_complex = opus

[ui]
; Colour scheme: turbo (Borland blue), midnight (black ground), contrast
; (bright on black), paper (dark on light), mono.  View > Colours previews
; them.
scheme = turbo
; Draw exact colours on a terminal that has 256 of them, so a scheme looks
; the same whatever the terminal's own palette is; no uses that palette.
exact_colours = yes
; Editor for whole files, a project's requirements among them: blank for the
; built-in one, or a command line such as "vim" or "nano", or "$EDITOR".
; Tickets, notes and comments are always written in the built-in one.
editor =
; How W opens a file -- a built manual, a PDF, a picture -- in its own
; application: blank for the system's default (xdg-open, or open on a Mac),
; or a command line such as "zathura"; the file's path is added at the end.
opener =

[colours]
; Recolour any part of the screen, in every scheme: the part, then a colour,
; "on" and a background colour, and "bold" if wanted.  For example:
;   text = white on blue
;   paneldim = lightgray
;   menu = black on white bold
; A [colours:paper] section does the same for one scheme only.  The parts
; are listed in the README ("Colours"); the colours are black, blue, green,
; cyan, red, magenta, brown, lightgray, darkgray, lightblue, lightgreen,
; lightcyan, lightred, lightmagenta, yellow and white.
"""


@dataclass
class AgentProfile:
    """How to run one kind of agent."""

    name: str
    command: str
    read_args: str = ""
    write_args: str = ""
    output: str = "text"
    #: A file holding the agent's API key, and the environment variable the
    #: run gets it in (see yardarm.agent.AgentRun).
    key_file: str = ""
    key_env: str = ""
    #: The models chosen for it (DB-049): "" for every run, a stage's name
    #: ("design"), or a ticket's complexity ("complex").  See
    #: yardarm.models.choose.
    models: Dict[str, str] = field(default_factory=dict)

    def argv(self, writes: bool, values: Dict[str, str],
             model: str = "") -> list:
        """The command line for one run.

        ``{mode_args}`` standing alone is replaced by however many arguments
        the mode's string splits into; every other placeholder is replaced in
        place, inside whatever argument it appears in.  ``model``, when
        given, replaces any model the command names (``--model X``, and the
        ``…_MODEL=`` settings of an ``env`` in front of it), and goes in as
        ``--model`` before the mode's arguments.
        """
        mode = shlex.split(self.write_args if writes else self.read_args)
        tokens = shlex.split(self.command)
        if model:
            tokens = _with_model(tokens, model)
        out: list = []
        for arg in tokens:
            if arg == "{mode_args}":
                out.extend(mode)
                continue
            for key, value in values.items():
                arg = arg.replace("{" + key + "}", value)
            out.append(arg)
        return out


#: The environment settings that name a model for Claude Code, which the
#: Ollama agents set in front of their command.
MODEL_ENV = ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL",
             "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
             "ANTHROPIC_DEFAULT_FABLE_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL")


def _with_model(tokens: list, model: str) -> list:
    """``tokens`` with ``model`` in place of any model they name, and
    ``--model model`` before ``{mode_args}`` (or after the program)."""
    out: list = []
    skip = False
    for i, tok in enumerate(tokens):
        if skip:
            skip = False
            continue
        if tok == "--model" and i + 1 < len(tokens):
            skip = True
            continue
        if tok.startswith("--model="):
            continue
        name, eq, _ = tok.partition("=")
        if eq and name in MODEL_ENV and out and out[0] == "env":
            out.append(f"{name}={model}")
            continue
        out.append(tok)
    if "{mode_args}" in out:
        at = out.index("{mode_args}")
    else:
        # After `env` and its settings, and the program.
        at = 0
        if out and out[0] == "env":
            at = 1
            while at < len(out) and "=" in out[at] \
                    and not out[at].startswith("-"):
                at += 1
        at = min(len(out), at + 1)
    return out[:at] + ["--model", model] + out[at:]


@dataclass
class Settings:
    """Everything the file says, with the defaults filled in."""

    root: str = DEFAULT_ROOT
    git: bool = True
    agent: str = DEFAULT_AGENT
    max_parallel: int = 2
    project_parallel: int = 1
    #: How many parallel runs one ticket's fanned-out stage may use.
    fan_out: int = 1
    #: An agent for one stage of every project: stage -> profile name.
    stage_agents: Dict[str, str] = field(default_factory=dict)
    #: Which files a tester may change (see yardarm.guard.matches).
    test_files: Tuple[str, ...] = DEFAULT_TEST_FILES
    max_processes: int = 300
    max_memory: int = 50
    nice: int = 10
    max_attempts: int = 3
    #: Rounds of fixing after failing testing max_attempts times (DB-033).
    fix_rounds: int = 2
    design_attempts: int = 3
    timeout_minutes: float = 60.0
    check_minutes: float = 15.0
    #: The start check (DB-050): the run command tried on a clean copy.
    start_check: bool = True
    start_minutes: float = 5.0
    start_quiet_seconds: float = 20.0
    #: Whether code tickets are reviewed after testing.
    review: bool = True
    #: Whether a code ticket's design is reviewed before it is built.
    design_review: bool = True
    #: Whether planning first asks the owner about the requirements.
    questions: bool = True
    ticket_tokens: int = 0
    usd_per_million_input: float = 0.0
    usd_per_million_output: float = 0.0
    scheme: str = "turbo"
    exact_colours: bool = True
    #: Recolourings from the settings: scheme name ("" for every scheme) ->
    #: role -> what it should be ("white on blue").
    colours: Dict[str, Dict[str, str]] = field(default_factory=dict)
    editor: str = ""
    opener: str = ""
    profiles: Dict[str, AgentProfile] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name, spec in BUILTIN_PROFILES.items():
            self.profiles.setdefault(name, AgentProfile(
                name, command=spec["command"],
                read_args=spec.get("read_args", ""),
                write_args=spec.get("write_args", ""),
                output=spec.get("output", "text")))

    @property
    def root_path(self) -> str:
        return os.path.abspath(os.path.expanduser(self.root))

    def price(self, usage) -> float:
        """What a run's tokens cost: the agent's own price if it gave one,
        else the configured rates; 0 when neither is known."""
        if usage.usd:
            return float(usage.usd)
        return (usage.input * self.usd_per_million_input
                + usage.output * self.usd_per_million_output) / 1_000_000

    def colours_for(self, scheme: str) -> Dict[str, str]:
        """The recolourings that apply to ``scheme``: every scheme's, then
        its own on top."""
        out = dict(self.colours.get("", {}))
        out.update(self.colours.get(scheme, {}))
        return out

    def profile(self, name: str | None = None) -> AgentProfile:
        """The profile called ``name``, or the default one."""
        return (self.profiles.get(name or "")
                or self.profiles.get(self.agent)
                or self.profiles[DEFAULT_AGENT])


def config_base() -> str:
    """Where programs keep their settings folders: $XDG_CONFIG_HOME, or
    ~/.config when it is unset or empty (an empty one would name the
    directory yardarm was started in)."""
    return (os.environ.get("XDG_CONFIG_HOME")
            or os.path.expanduser("~/.config"))


def config_dir() -> str:
    """The settings folder: yardarm's, or dropbuild's when only that one
    exists (yardarm was called dropbuild, and moves it across on start:
    see :mod:`yardarm.oldnames`), so old settings still count."""
    base = config_base()
    new = os.path.join(base, "yardarm")
    old = os.path.join(base, "dropbuild")
    if not os.path.isdir(new) and os.path.isfile(
            os.path.join(old, "config.ini")):
        return old
    return new


def config_path() -> str:
    return os.path.join(config_dir(), "config.ini")


def ensure_config() -> str:
    """Create the config file with commented defaults if missing; its path."""
    path = config_path()
    if not os.path.exists(path):
        os.makedirs(config_dir(), mode=0o700, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(DEFAULT_CONFIG)
    return path


_SECTION = re.compile(r"^\s*\[([^\]]*)\]")
_ROOT = re.compile(r"^(\s*root\s*[=:]\s*)(.*?)(\s*)$", re.IGNORECASE)


def rewrite_root(text: str, value: str) -> str:
    """``text``, a settings file, with ``[workspace]``'s root set to
    ``value``; every other line, comments included, as it was."""
    out = []
    section = ""
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        found = _SECTION.match(body)
        if found:
            section = found.group(1).strip()
        elif section == "workspace":
            root = _ROOT.match(body)
            if root:
                line = root.group(1) + value + root.group(3) + ending
        out.append(line)
    return "".join(out)


def written_root() -> str:
    """The projects folder exactly as the settings file gives it, or ""."""
    return _parser().get("workspace", "root", fallback="").strip()


def write_root(value: str) -> None:
    """Set ``[workspace]``'s root in the settings file, keeping the rest of
    it as it is; raises OSError when the file cannot be written."""
    path = config_path()
    with open(path, encoding="utf-8", newline="") as handle:
        text = handle.read()
    fresh = path + ".new"
    with open(fresh, "w", encoding="utf-8", newline="") as handle:
        handle.write(rewrite_root(text, value))
    try:
        os.chmod(fresh, os.stat(path).st_mode & 0o777)
        os.replace(fresh, path)
    except OSError:
        try:
            os.remove(fresh)
        except OSError:
            pass
        raise


def _parser() -> configparser.ConfigParser:
    # Interpolation off: a command line with a % in it is an ordinary value.
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(config_path(), encoding="utf-8")
    except (OSError, configparser.Error):
        pass
    return parser


def _int(parser, section: str, key: str, default: int, low: int = 1) -> int:
    try:
        return max(low, parser.getint(section, key, fallback=default))
    except ValueError:
        return default


def load() -> Settings:
    """The settings, from the file where it says something and defaults
    everywhere else.  A broken value falls back rather than failing."""
    parser = _parser()
    settings = Settings()
    settings.root = parser.get("workspace", "root", fallback="").strip()
    if not settings.root:
        settings.root = DEFAULT_ROOT
        if not os.path.isdir(os.path.expanduser(DEFAULT_ROOT)) and \
                os.path.isdir(os.path.expanduser(OLD_ROOT)):
            settings.root = OLD_ROOT
    try:
        settings.git = parser.getboolean("workspace", "git", fallback=True)
    except ValueError:
        settings.git = True
    settings.agent = parser.get("agent", "use", fallback=DEFAULT_AGENT) \
        .strip() or DEFAULT_AGENT
    settings.max_parallel = _int(parser, "agent", "max_parallel", 2)
    settings.project_parallel = _int(parser, "agent", "project_parallel", 1)
    settings.fan_out = min(MAX_FAN_OUT, _int(parser, "agent", "fan_out", 1))
    for stage in STAGE_AGENT_KEYS:
        name = parser.get("agent", f"use_{stage}", fallback="").strip()
        if name:
            settings.stage_agents[stage] = name
    files = parser.get("agent", "test_files", fallback="")
    patterns = tuple(p.strip() for p in files.replace("\n", ",").split(",")
                     if p.strip())
    if patterns:
        settings.test_files = patterns
    settings.max_processes = _int(parser, "agent", "max_processes", 300,
                                  low=0)
    settings.nice = min(19, _int(parser, "agent", "nice", 10, low=0))
    settings.max_memory = min(95, _int(parser, "agent", "max_memory", 50,
                                       low=0))
    settings.max_attempts = _int(parser, "agent", "max_attempts", 3)
    settings.fix_rounds = min(20, _int(parser, "agent", "fix_rounds", 2,
                                       low=0))
    settings.design_attempts = _int(parser, "agent", "design_attempts", 3)
    try:
        settings.timeout_minutes = max(
            1.0, parser.getfloat("agent", "timeout_minutes", fallback=60.0))
    except ValueError:
        settings.timeout_minutes = 60.0
    try:
        settings.review = parser.getboolean("agent", "review", fallback=True)
    except ValueError:
        settings.review = True
    try:
        settings.design_review = parser.getboolean("agent", "design_review",
                                                   fallback=True)
    except ValueError:
        settings.design_review = True
    try:
        settings.questions = parser.getboolean("agent", "questions",
                                               fallback=True)
    except ValueError:
        settings.questions = True
    try:
        settings.check_minutes = max(
            1.0, parser.getfloat("agent", "check_minutes", fallback=15.0))
    except ValueError:
        settings.check_minutes = 15.0
    try:
        settings.start_check = parser.getboolean("agent", "start_check",
                                                 fallback=True)
    except ValueError:
        settings.start_check = True
    for key, default, low in (("start_minutes", 5.0, 0.5),
                              ("start_quiet_seconds", 20.0, 2.0)):
        try:
            setattr(settings, key, max(low, parser.getfloat(
                "agent", key, fallback=default)))
        except ValueError:
            setattr(settings, key, default)
    settings.ticket_tokens = _int(parser, "agent", "ticket_tokens", 0, low=0)
    for key in ("usd_per_million_input", "usd_per_million_output"):
        try:
            setattr(settings, key, max(0.0, parser.getfloat(
                "agent", key, fallback=0.0)))
        except ValueError:
            setattr(settings, key, 0.0)
    settings.scheme = parser.get("ui", "scheme", fallback="turbo").strip() \
        or "turbo"
    try:
        settings.exact_colours = parser.getboolean("ui", "exact_colours",
                                                   fallback=True)
    except ValueError:
        settings.exact_colours = True
    for section in parser.sections():
        if section == "colours" or section.startswith("colours:"):
            scheme = section.split(":", 1)[1].strip() if ":" in section \
                else ""
            settings.colours[scheme] = {
                key: value.strip() for key, value in parser.items(section)
                if value.strip()}
    settings.editor = parser.get("ui", "editor", fallback="").strip()
    settings.opener = parser.get("ui", "opener", fallback="").strip()
    for section in parser.sections():
        if not section.startswith("agent:"):
            continue
        name = section.split(":", 1)[1].strip()
        if not name:
            continue
        base = BUILTIN_PROFILES.get(name, {})
        command = parser.get(section, "command",
                             fallback=base.get("command", "")).strip()
        if not command:
            continue
        output = parser.get(section, "output",
                            fallback=base.get("output", "text")).strip()
        settings.profiles[name] = AgentProfile(
            name=name, command=command,
            read_args=parser.get(section, "read_args",
                                 fallback=base.get("read_args", "")).strip(),
            write_args=parser.get(section, "write_args",
                                  fallback=base.get("write_args", "")).strip(),
            output=output if output in OUTPUT_KINDS else "text",
            key_file=parser.get(section, "key_file", fallback="").strip(),
            key_env=parser.get(section, "key_env", fallback="").strip(),
            models=_models(parser, section))
    return settings


def _models(parser: configparser.ConfigParser, section: str) -> Dict[str, str]:
    """The ``model`` and ``model_<role>`` lines of an agent's section."""
    out: Dict[str, str] = {}
    for key, value in parser.items(section):
        value = value.strip()
        if not value:
            continue
        if key == "model":
            out[""] = value
        elif key.startswith("model_") and len(key) > 6:
            out[key[6:]] = value
    return out


def save_value(section: str, key: str, value: str) -> bool:
    """Write one setting back, keeping the rest of the file as it is.

    Rewrites only the line that sets ``key`` within ``section`` (or adds one
    under the section's header), so the comments in the file survive.
    """
    path = ensure_config()
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().split("\n")
    except OSError:
        return False
    header = f"[{section}]"
    current = None
    insert_at = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current == header and insert_at is None:
                insert_at = i
            current = stripped
            continue
        if current == header and "=" in stripped \
                and not stripped.startswith((";", "#")) \
                and stripped.split("=", 1)[0].strip() == key:
            lines[i] = f"{key} = {value}"
            break
    else:
        if current == header and insert_at is None:
            insert_at = len(lines)
        if insert_at is None:
            lines += ["", header, f"{key} = {value}"]
        else:
            # Before any blank lines that end the section.
            while insert_at > 0 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines.insert(insert_at, f"{key} = {value}")
    try:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines))
    except OSError:
        return False
    return True


def write_section(section: str, lines: list) -> bool:
    """Put ``lines`` (its ``[header]`` first) in place of ``section``, or
    after the rest of the file when it has none; every other line,
    comments included, as it was.  False when the file cannot be written.
    """
    path = ensure_config()
    try:
        with open(path, encoding="utf-8") as handle:
            old = handle.read().split("\n")
    except OSError:
        return False
    out: list = []
    placed = False
    skipping = False
    for line in old:
        found = _SECTION.match(line)
        if found:
            skipping = found.group(1).strip() == section
            if skipping and not placed:
                out.extend(lines)
                out.append("")
                placed = True
        if not skipping:
            out.append(line)
    while out and not out[-1].strip():
        out.pop()
    if not placed:
        out += [""] + list(lines)
    fresh = path + ".new"
    try:
        with open(fresh, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        os.chmod(fresh, os.stat(path).st_mode & 0o777)
        os.replace(fresh, path)
    except OSError:
        try:
            os.remove(fresh)
        except OSError:
            pass
        return False
    return True
