# SPDX-License-Identifier: GPL-3.0-or-later
"""What the commands of a talk mean, in words.

A talk (cutscene or conversation) is a list of commands. Every command is stored with the
same fields (two texts, ten numbers, text lines, flag conditions) whether it uses them or
not. knowledge/talk.yaml says which ones each command really uses; this module turns that
into one-line summaries, controls, references and warnings for the script view
(editor/ui/talk.py), the record list and Check mod.
"""

from __future__ import annotations

import html
import re
from fnmatch import fnmatchcase

DIALOGUE, CHOICE, GOTO, END, SCRIPTS = 2, 4, 10, 3, (6, 7, 8, 9)
FLAG_ON, FLAG_OFF = 201, 202
SHOWN_LINES = 3  # CTalkTask::demoStep stops after three non-empty lines
SCENE, MENU, GATE, ACTION, CLEANUP, EMPTY = "scene", "menu", "gate", "action", "cleanup", "empty"
_ARG = re.compile(r"\{(rgb)?(\d)\}")
_OPTIONAL = re.compile(r"\[([^\[\]]*)\]")
_TAG = re.compile(r"<[^<>]*>")


def plain(text: str) -> str:
    """Dialogue without its layout tags."""
    return " ".join(_TAG.sub("", text.replace("<bullet_point>", "")).split())


def clip(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


class TalkGuide:
    def __init__(self, session):
        self.session = session
        self._options: dict[str, dict[int, str]] = {}

    @property
    def knowledge(self):
        return self.session.knowledge

    # -- meanings ------------------------------------------------------------------
    @property
    def commands(self) -> dict[int, dict]:
        return self.knowledge.talk.get("commands") or {}

    def info(self, kind: int) -> dict:
        return self.commands.get(kind) or {}

    def name(self, kind: int) -> str:
        return self.info(kind).get("name") or f"Unknown command {kind}"

    def script(self, command: dict) -> dict:
        """The scripts entry for the function a Run script command calls."""
        key = ".".join(command["textArg"][:2])
        table = self.knowledge.talk.get("scripts") or {}
        return table.get(key) or next((v for k, v in table.items() if "*" in k and fnmatchcase(key, k)), {})

    def args(self, command: dict) -> list[dict]:
        """The numbers this command uses, in display order."""
        specs = self.info(command["id"]).get("args") or []
        if command["id"] in SCRIPTS:
            known = self.script(command)
            named = known.get("args") or []
            out = []
            for spec in specs:
                at = spec["at"]
                if at < len(named):
                    out.append({**spec, **named[at]})
                elif not known or command["numArg"][at]:
                    out.append(spec)
            return out
        return specs

    def options(self, spec: dict) -> dict[int, str] | None:
        """{value: text} for a number picked from a list."""
        if spec.get("choices"):
            return spec["choices"]
        if not spec.get("list"):
            return None
        kind = spec["list"]
        if kind not in self._options:
            names = self.knowledge.names(kind)
            self._options[kind] = {**{n: f"slot {n}" for n in range(16)}, **names} if kind == "slots" else names
        return {-1: spec["none"], **self._options[kind]} if spec.get("none") else self._options[kind]

    def ignored(self, command: dict) -> list[tuple[int, int]]:
        """(position, value) of numbers that are filled in although the game never reads them."""
        used = {spec["at"] for spec in self.args(command)} if self.info(command["id"]) else range(10)
        return [(i, v) for i, v in enumerate(command["numArg"]) if v and i not in used]

    def new_command(self, kind: int) -> dict:
        command = self.session.schema.default(self._command_type())
        command["id"] = kind
        for spec in self.info(kind).get("args") or []:
            command["numArg"][spec["at"]] = spec.get("default", 0)
        command["textLine"] = [self.new_line() for _ in range(3 if kind == CHOICE else 1)]
        return command

    def new_line(self) -> dict:
        return self.session.schema.default(self._command_type("textLine"))

    def _command_type(self, field: str | None = None):
        schema = self.session.schema
        fields = {f.name: f.type for f in schema.fields("talk")}
        item = fields["commands"].item
        if field is None:
            return item
        return next(f.type.item for f in schema.structs[item.ref] if f.name == field)

    # -- words ---------------------------------------------------------------------------
    def value_text(self, spec: dict, value: int) -> str:
        if value in (spec.get("special") or {}):
            return spec["special"][value]
        options = self.options(spec)
        if options is not None:
            return str(options.get(value, f"{'slot ' if spec.get('list') == 'slots' else ''}{value}"))
        if spec.get("ref"):
            table = spec["ref"]
            if table == "gameflag":
                return self.flag_text(value)
            if self.session.state(table, value) is None:
                return f"(missing {table} {value})" if value else "(nothing chosen)"
            if table == "talk":
                return f"{value} ({self.title(value, 48)})"
            return self.session.label(table, value) or str(value)
        if spec.get("id"):
            return str(value)
        unit = spec.get("unit", "")
        if unit == "frames":
            return f"{value} frames ({value / 60:.2g} s)" if value >= 30 else f"{value} frames"
        return f"{value:,}{'' if unit[:1] in ('%', '‰') else ' '}{unit}".strip() if unit else f"{value:,}"

    def flag_text(self, flag: int) -> str:
        session = self.session
        special = (self.knowledge.talk.get("flags") or {}).get(flag)
        if special:
            return f"flag {flag} · {special}"
        if session.state("gameflag", flag) is None:
            return f"flag {flag}"
        return f"flag {flag} · {session.quest_guide.flag_hint(flag) or session.label('gameflag', flag)}".rstrip(" ·")

    def _color(self, numbers: list[int], at: int) -> str:
        rgb = tuple(numbers[at : at + 3])
        names = {(255, 255, 255): "white", (0, 0, 0): "black", (128, 128, 128): "gray", (255, 0, 0): "red"}
        return names.get(rgb) or "color " + "/".join(map(str, rgb))

    def lines(self, command: dict, language: str | None = None) -> list[str]:
        """The command's texts (empty ones left out)."""
        texts = [line["text"].get(language, "") if language else self.session.cml(line["text"]) for line in command["textLine"]]
        return [t for t in texts if t]

    def speech(self, command: dict) -> str:
        return " ".join(filter(None, (plain(t) for t in self.lines(command)[:SHOWN_LINES])))

    def speaker(self, command: dict) -> str:
        number = command["numArg"][1]
        return self.knowledge.names("speakers").get(number, f"speaker {number}")

    def conditions(self, command: dict) -> str:
        parts = [f"{self.flag_text(f)} is on" for f in command["condOnFlag"]]
        parts += [f"{self.flag_text(f)} is off" for f in command["condOffFlag"]]
        return " and ".join(parts)

    def summary(self, command: dict) -> str:
        """What the command does, without its flag conditions."""
        kind = command["id"]
        info, numbers = self.info(kind), command["numArg"]
        if kind == DIALOGUE:
            window = "" if numbers[0] in (0, 4) else f"  ({info['args'][1]['choices'].get(numbers[0], numbers[0])})"
            return f"{self.speaker(command)}: {self.speech(command) or '(no text)'}{window}"
        if kind == CHOICE:
            texts = [plain(self.session.cml(line["text"])) for line in command["textLine"]]
            answers = [t + (f" → {line['talkNo']}" if line["talkNo"] > 0 else "") for t, line in zip(texts[1:], command["textLine"][1:])]
            return f"{texts[0] if texts else '(no question)'}  [{'  |  '.join(answers)}]"
        if kind in SCRIPTS:
            known = self.script(command)
            values = [f"{s['name']}: {self.value_text(s, numbers[s['at']])}" for s in self.args(command) if known.get("args") or numbers[s["at"]]]
            name = ".".join(filter(None, command["textArg"][:2])) or "(no function)"
            return (known.get("text") or name) + (f" ({', '.join(values)})" if values else "")
        if not info:
            return f"numbers {numbers}, texts {command['textArg']}"
        specs = {spec["at"]: spec for spec in info.get("args") or []}

        def quiet(match) -> bool:
            if match.group(1):
                return False
            at = int(match.group(2))
            hide = specs[at].get("hide", 0)
            return numbers[at] in (hide if isinstance(hide, list) else [hide])

        def optional(match) -> str:
            found = list(_ARG.finditer(match.group(1)))
            return "" if found and all(quiet(m) for m in found) else match.group(1)

        def fill(match) -> str:
            at = int(match.group(2))
            return self._color(numbers, at) if match.group(1) else self.value_text(specs[at], numbers[at])

        return _ARG.sub(fill, _OPTIONAL.sub(optional, info.get("summary") or info["name"]))

    # -- whole talks ---------------------------------------------------------------------
    def role(self, record: dict) -> str:
        kinds = {c["id"] for c in record["commands"]}
        if DIALOGUE in kinds:
            return SCENE
        if CHOICE in kinds:
            return MENU
        if GOTO in kinds:
            return GATE
        if kinds - {1, END, FLAG_ON, FLAG_OFF}:
            return ACTION
        return CLEANUP if kinds - {1, END} else EMPTY

    def targets(self, record: dict) -> list[int]:
        """Talks this one can go to."""
        out: list[int] = []
        for _path, value, table in self.refs(record, tables=("talk",)):
            if value > 0 and value not in out:
                out.append(value)
        return out

    def title(self, rid: int, size: int = 90) -> str:
        """Short name for lists: what kind of talk it is and how it begins."""
        record = self.session.get("talk", rid)
        return self.record_title(record, size) if record else "missing"

    def record_title(self, record: dict, size: int = 90) -> str:
        role, commands = self.role(record), record["commands"]
        if role == SCENE:
            first = next(c for c in commands if c["id"] == DIALOGUE)
            count = sum(c["id"] == DIALOGUE for c in commands)
            tail = f"  ({count} lines)" if count > 1 else ""
            return clip(f"{self.speaker(first)}: {self.speech(first)}", size - len(tail)) + tail
        if role == MENU:
            first = next(c for c in commands if c["id"] == CHOICE)
            return clip(f"Choice: {plain(self.session.cml(first['textLine'][0]['text'])) if first['textLine'] else ''}", size)
        if role == GATE:
            targets = self.targets(record)
            return f"Gate → {', '.join(map(str, targets[:3]))}{'…' if len(targets) > 3 else ''}"
        if role == ACTION:
            main = next((c for c in commands if c["id"] in SCRIPTS), None) or next(c for c in commands if c["id"] not in (1, END, FLAG_ON, FLAG_OFF))
            return clip(f"Action: {self.summary(main)}", size)
        return "Clean-up (no dialogue)" if role == CLEANUP else "Empty"

    def dialogue(self, record: dict) -> str:
        """All spoken text, for searching."""
        return " ".join(self.summary(c) for c in record["commands"] if c["id"] in (DIALOGUE, CHOICE))

    def demo_talks(self, record: dict) -> list[int]:
        """Talks the script of a `demo` row starts (from the vanilla scripts)."""
        name = str(record.get("fileName", "")).lower().removesuffix(".lub")
        table = self.knowledge.talk_names.get("demos") or {}
        return table.get(f"{name}:{str(record.get('entryName', '')).lower()}") or table.get(name) or []

    def refs(self, record: dict, tables: tuple[str, ...] | None = None):
        """(path, value, table) for every number in the commands that is a record's ID."""
        for i, command in enumerate(record.get("commands") or []):
            if not isinstance(command, dict) or not isinstance(command.get("numArg"), list) or len(command["numArg"]) < 10:
                continue
            for spec in self.args(command):
                target = spec.get("ref")
                if target and (tables is None or target in tables):
                    yield ("commands", i, "numArg", spec["at"]), command["numArg"][spec["at"]], target
            if command["id"] == CHOICE and (tables is None or "talk" in tables):
                for j, line in enumerate(command["textLine"]):
                    yield ("commands", i, "textLine", j, "talkNo"), line["talkNo"], "talk"

    # -- overview --------------------------------------------------------------------------
    ROLES = {
        SCENE: "Scene",
        MENU: "Choice menu",
        GATE: "Gate: no dialogue of its own. It checks and sets flags, then goes on to the talk that holds the scene.",
        ACTION: "Action: no dialogue. It only runs scripts or effects.",
        CLEANUP: "Clean-up: no dialogue. It only changes flags, usually right after a scene.",
        EMPTY: "Empty: it starts and ends without doing anything.",
    }

    def overview(self, rid: int) -> list[tuple[str, str]]:
        """(heading, rich text) lines for the top of the script view; talks and demos are links."""
        record = self.session.get("talk", rid)
        commands = record["commands"]
        role = self.role(record)
        text = self.ROLES[role]
        if role == SCENE:
            spoken = [c for c in commands if c["id"] == DIALOGUE]
            voiced = sum(c["id"] == 521 for c in commands)
            cast: list[str] = []
            for c in spoken:
                if self.speaker(c) not in cast:
                    cast.append(self.speaker(c))
            text = f"Scene: {len(spoken)} line{'s' if len(spoken) != 1 else ''} of dialogue"
            text += f", {voiced} voiced" if voiced else ", no recorded voice"
            text += f", {len(commands)} commands in all. With " + ", ".join(cast[:8]) + ("…" if len(cast) > 8 else "") + "."
        out = [("What it is", html.escape(text))]
        starters = [html.escape(s) if not link else f'<a href="{link}">{html.escape(s)}</a>' for s, link in self.starters(rid)]
        out.append(("Started by", ", ".join(starters[:8]) + (f" and {len(starters) - 8} more" if len(starters) > 8 else "")
                    if starters else "nothing known in the game data (it may be started by the program itself, or be unused)"))
        targets = self.targets(record)
        if targets:
            links = [f'<a href="talk:{t}">{t}</a> {html.escape(self.title(t, 60))}' if self.session.state("talk", t)
                     else f"{t} (missing)" for t in targets[:6]]
            out.append(("Goes on to", "; ".join(links) + (f" and {len(targets) - 6} more" if len(targets) > 6 else "")))
        return out

    def starters(self, rid: int) -> list[tuple[str, str]]:
        """(text, "table:id" link or "") of everything known to start this talk."""
        session = self.session
        out, seen = [], set()
        for table, other, _field in session.referrers("talk", rid):
            if (table, other) in seen or (table, other) == ("talk", rid):
                continue
            seen.add((table, other))
            if table == "talk":
                out.append((f"talk {other}", f"talk:{other}"))
            elif table == "demo":
                out.append((f"cutscene {other} ({session.get('demo', other).get('fileName', '')})", f"demo:{other}"))
            else:
                out.append((f"{session.knowledge.title(table)} {other}", f"{table}:{other}"))
        names = self.knowledge.talk_names
        for entry, function in (names.get("npc") or {}).get(str(rid), []):
            out.append((f"talking to someone (talklist {entry}{', ' + function if function else ''})", ""))
        for script in (names.get("scripts") or {}).get(str(rid), []):
            out.append((f"script {script}", ""))
        return out

    def problems(self, record: dict) -> list[str]:
        out = []
        for path, value, _table in self.refs(record, tables=("talk",)):
            if value > 0 and self.session.state("talk", value) is None:
                out.append(f"Command {path[1] + 1} goes to talk {value}, which does not exist.")
        for i, command in enumerate(record["commands"]):
            if command["id"] == GOTO and command["numArg"][0] <= 0:
                out.append(f"Command {i + 1} (Go to talk) has no talk chosen.")
            elif command["id"] not in self.commands:
                out.append(f"Command {i + 1} has the unknown type {command['id']}.")
        return out

