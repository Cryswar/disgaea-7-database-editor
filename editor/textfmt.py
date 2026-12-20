# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the game's help-text markup with live record values.

Markup seen in vanilla data:
  <effect E A>      effect[E-1].value.arg[A-1]
  <cond E C A>      effect[E-1].cond[C-1].arg[A-1]
  <maxValue E>      effect[E-1].value.max (float bits in evility/gameeffect)
  <value N>         gameeffect_effect.effectText: 1 = value, 2 = typeArg name
  <c color>…</c>    coloured text
  <icon NAME>       inline icon
"""

from __future__ import annotations

import html
import re
import struct

COLORS = {
    "red": "#ff6b6b",
    "yellow": "#ffd166",
    "green": "#5ee08a",
    "cyan": "#5fd4e6",
    "blue": "#6ea8ff",
    "magenta": "#e879f9",
    "white": "#ffffff",
    "orange": "#ffa94d",
}

TAG = re.compile(r"<(/?)([A-Za-z]+)([^<>]*)>")


def fnum(value) -> str:
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.4g}"
    return str(value)


def f32_bits(value) -> float:
    if isinstance(value, int):
        return struct.unpack("<f", struct.pack("<i", value))[0]
    return float(value)


def _get(seq, index):
    try:
        return seq[index]
    except (IndexError, TypeError, KeyError):
        return None


def resolve_tag(name: str, args: list[str], record: dict) -> str | None:
    try:
        nums = [int(a) for a in args]
    except ValueError:
        return None
    effects = record.get("effect") or []
    if name == "effect" and len(nums) >= 2:
        effect = _get(effects, nums[0] - 1)
        value = _get((effect or {}).get("value", {}).get("arg", []), nums[1] - 1)
        return fnum(value) if value is not None else "?"
    if name == "cond" and len(nums) >= 3:
        effect = _get(effects, nums[0] - 1)
        cond = _get((effect or {}).get("cond", []), nums[1] - 1)
        value = _get((cond or {}).get("arg", []), nums[2] - 1)
        return fnum(value) if value is not None else "?"
    if name == "maxValue" and nums:
        effect = _get(effects, nums[0] - 1)
        if effect is None:
            return "?"
        return fnum(round(f32_bits(effect.get("value", {}).get("max", 0)), 4))
    return None


def render_html(text: str, record: dict | None = None, values: dict | None = None) -> str:
    """HTML for a help string; unknown tags are shown dimmed."""
    out = []
    pos = 0
    open_spans = 0
    for match in TAG.finditer(text):
        out.append(html.escape(text[pos : match.start()]).replace("\n", "<br>"))
        pos = match.end()
        closing, name, rest = match.group(1), match.group(2), match.group(3).strip()
        args = rest.split()
        if name == "c":
            if closing:
                if open_spans:
                    out.append("</span>")
                    open_spans -= 1
            else:
                color = COLORS.get(args[0].lower(), args[0]) if args else "inherit"
                out.append(f'<span style="color:{html.escape(color)}">')
                open_spans += 1
            continue
        if name == "icon":
            out.append('<span style="color:#888">◆</span>')
            continue
        value = None
        if name == "value" and values is not None and args:
            value = values.get(args[0])
        elif record is not None:
            value = resolve_tag(name, args, record)
        if value is not None:
            out.append(f"<b>{html.escape(value)}</b>")
        else:
            out.append(f'<span style="color:#888">{html.escape(match.group(0))}</span>')
    out.append(html.escape(text[pos:]).replace("\n", "<br>"))
    out.append("</span>" * open_spans)
    return "".join(out)


def render_plain(text: str, record: dict | None = None, values: dict | None = None) -> str:
    def repl(match):
        closing, name, rest = match.group(1), match.group(2), match.group(3).strip()
        args = rest.split()
        if name in ("c", "icon"):
            return ""
        if name == "value" and values is not None and args:
            value = values.get(args[0])
            return value if value is not None else match.group(0)
        if record is not None:
            value = resolve_tag(name, args, record)
            if value is not None:
                return value
        return match.group(0)

    return TAG.sub(repl, text)
