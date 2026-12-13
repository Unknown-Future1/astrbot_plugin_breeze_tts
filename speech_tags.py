"""Breeze speech tags and visible-text separation.

Only the local Breeze model is assumed to support inline vocal events. Cloud
requests strip them so a tag can never be read out as ordinary text.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple

_TAG_FILES = (
    Path(__file__).with_name("assets") / "breeze_event_tags.json",
)
_catalog = {}
for _tag_file in _TAG_FILES:
    try:
        _catalog = json.loads(_tag_file.read_text(encoding="utf-8"))
        break
    except Exception:  # noqa: BLE001
        continue

# Local Breeze is documented as English + Mandarin. Keep the aliases from the
# native README, including the spelling variants users tend to type.
LOCAL_ALIASES = ("(laugh)", "(cough)", "(sigh)", "(laughs)", "(coughs)", "(sighs)", "[清嗓子]")
LOCAL_EVENTS = tuple(
    dict.fromkeys(
        list(_catalog.get("zh") or [])
        + list(_catalog.get("en") or [])
        + list(LOCAL_ALIASES)
    )
)
_CANONICAL_EVENTS = {
    "[清嗓]": "[清嗓子]",
    "(laughs)": "(laugh)",
    "(coughs)": "(cough)",
    "(sighs)": "(sigh)",
}

# Only these are offered to the automatic director. They are short, stable
# reactions rather than full-sentence styles or embarrassing noises.
AUTO_EVENTS = ("[轻笑]", "[笑]", "[叹气]", "[清嗓子]", "[咳嗽]", "[打哈欠]")
_AUTO_ALIASES = {
    "(sigh)": "[叹气]",
    "(laugh)": "[笑]",
    "(cough)": "[咳嗽]",
    "(clears throat)": "[清嗓子]",
    "[清嗓]": "[清嗓子]",
}
_CANONICAL_EVENTS.update(_AUTO_ALIASES)
_ALIAS_RE = re.compile(
    "|".join(re.escape(tag) for tag in sorted(_CANONICAL_EVENTS, key=len, reverse=True)),
    re.I,
)

# Markdown links, inline code and fenced code are literals, not controls.
_PROTECTED_RE = re.compile(
    r"```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*(?:`|$)"
    r"|\\[\[(][^\]\)\r\n]*[\]\)]|\[[^\]\r\n]*\]\([^)\r\n]*\)",
    re.S,
)


def _token_pattern(tag: str) -> str:
    escaped = re.escape(tag)
    if tag.startswith("["):
        # [笑](url) is a Markdown link, not an audio event.
        return escaped + r"(?![\(\[<])"
    return escaped


_EVENT_RE = re.compile(
    "|".join(_token_pattern(tag) for tag in sorted(LOCAL_EVENTS, key=len, reverse=True)),
    re.I,
)
_TONE_RE = re.compile(
    r"^\s*\[(?:语气|tone|style|話し方)\s*[:：]\s*([^\[\]]{1,200})\]\s*(.+)$",
    re.S,
)
_DOUBLE_HASH_RE = re.compile(
    r"^\s*[#＃]([^#＃\r\n]{1,200})[#＃]\s*(.*)$",
    re.S,
)
_SINGLE_HASH_RE = re.compile(r"^\s*[#＃](\S{1,200})\s+(.+)$", re.S)
_EMPTY_HASH_RE = re.compile(r"^\s*[#＃]([^#＃\s][^#＃\r\n]{0,199})[#＃]?\s*$")


class SpeechParts(NamedTuple):
    style: str
    display: str
    speech: str
    has_events: bool


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]{2,}", " ", text or "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return text.strip()


def _mask_literals(text: str) -> tuple[str, list[str]]:
    literals: list[str] = []

    def keep(match: re.Match[str]) -> str:
        literals.append(match.group(0))
        return f"\x00{len(literals) - 1}\x00"

    return _PROTECTED_RE.sub(keep, text), literals


def _restore_literals(text: str, literals: list[str]) -> str:
    return re.sub(r"\x00(\d+)\x00", lambda m: literals[int(m.group(1))], text)


def _sub_events(text: str, replacement: str = "") -> str:
    masked, literals = _mask_literals(text)
    masked = _EVENT_RE.sub(replacement, masked)
    return _restore_literals(masked, literals)


def _normalize_events(text: str) -> str:
    masked, literals = _mask_literals(text)
    masked = _ALIAS_RE.sub(
        lambda m: _CANONICAL_EVENTS.get(m.group(0).lower(), m.group(0)),
        masked,
    )
    return _restore_literals(masked, literals)


def has_speech_events(text: str) -> bool:
    """Whether a synthesis string contains a known local event tag."""
    masked, _ = _mask_literals(str(text or ""))
    return bool(_EVENT_RE.search(masked))


_FULLWIDTH_EVENTS = {
    f"【{tag[1:-1]}】": tag
    for tag in LOCAL_EVENTS
    if tag.startswith("[") and tag.endswith("]")
}


def _normalize_fullwidth_events(text: str) -> str:
    masked, literals = _mask_literals(str(text or ""))
    for source, target in _FULLWIDTH_EVENTS.items():
        masked = masked.replace(source, target)
    return _restore_literals(masked, literals)


def _take_leading_events(text: str) -> tuple[str, str]:
    """Return the original prefix (events + spaces) and the remaining text."""
    rest = text
    while True:
        match = re.match(r"^\s*(" + _EVENT_RE.pattern + r")\s*", rest, re.I)
        if not match:
            return text[: len(text) - len(rest)], rest
        rest = rest[match.end() :]


def _split_hash_prefix(text: str) -> tuple[str, str] | None:
    match = _DOUBLE_HASH_RE.match(text)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    match = _SINGLE_HASH_RE.match(text)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    match = _EMPTY_HASH_RE.match(text)
    if match:
        return match.group(1).strip(), ""
    return None


def _split_prefix(text: str) -> tuple[str, str]:
    """Return (tone, body) for the explicit bracket syntax."""
    if _PROTECTED_RE.match(text):
        return "", text
    match = _TONE_RE.match(text)
    if match:
        body = match.group(2).strip()
        if body:
            return match.group(1).strip(), body
    return "", text


def parse_speech(
    text: str,
    backend: str = "local",
    allow_events: bool = True,
) -> SpeechParts:
    """Split a reply into visible text, synthesis text and an optional tone.

    Event tags stay in ``speech`` for local Breeze and are removed for cloud /
    disabled use. They are always removed from ``display`` so captions never
    expose ``(sigh)`` or ``[笑]``. Markdown links and code are left untouched.
    """
    raw = _normalize_fullwidth_events(str(text or "").strip())
    style, body = _split_prefix(raw)
    masked, _ = _mask_literals(body)
    has_events = bool(_EVENT_RE.search(masked))
    display = re.sub(r"^[，,、；;：:。.!！?？…\s]+", "", _sub_events(body))
    local = str(backend or "").lower() == "local"
    keep_events = local and allow_events
    speech = _normalize_events(body) if keep_events else _sub_events(body)
    return SpeechParts(
        style=style,
        display=_tidy(display),
        speech=_tidy(speech),
        has_events=has_events,
    )


def parse_tts_input(raw: str, backend: str = "local") -> SpeechParts:
    """Parse the /tts syntax: ``#tone`` plus inline events.

    Only /tts calls this. Normal chat uses ``parse_speech`` and never treats
    ``#`` as a tone prefix.
    """
    text = _normalize_fullwidth_events(str(raw or "").strip())
    if _PROTECTED_RE.match(text):
        return parse_speech(text, backend=backend, allow_events=True)
    prefix, rest = _take_leading_events(text)
    split = _split_hash_prefix(rest)
    if split is not None:
        style, body = split
        parts = parse_speech(prefix + body, backend=backend, allow_events=True)
        return SpeechParts(
            style=style,
            display=parts.display,
            speech=parts.speech,
            has_events=parts.has_events,
        )
    if prefix:
        match = _TONE_RE.match(rest)
        if match and match.group(2).strip():
            parts = parse_speech(
                prefix + match.group(2).strip(),
                backend=backend,
                allow_events=True,
            )
            return SpeechParts(
                style=match.group(1).strip(),
                display=parts.display,
                speech=parts.speech,
                has_events=parts.has_events,
            )
    return parse_speech(text, backend=backend, allow_events=True)


POSITION_NONE = "none"
POSITION_SENTENCE_START = "sentence_start"
POSITION_AFTER_FIRST_COMMA = "after_first_comma"
POSITION_AFTER_FIRST_SENTENCE = "after_first_sentence"

_POSITION_ALIASES = {
    "": POSITION_NONE,
    "无": POSITION_NONE,
    "none": POSITION_NONE,
    "句首": POSITION_SENTENCE_START,
    "开头": POSITION_SENTENCE_START,
    "sentence_start": POSITION_SENTENCE_START,
    "第一个逗号后": POSITION_AFTER_FIRST_COMMA,
    "第一个逗号之后": POSITION_AFTER_FIRST_COMMA,
    "after_first_comma": POSITION_AFTER_FIRST_COMMA,
    "第一句后": POSITION_AFTER_FIRST_SENTENCE,
    "第一句之后": POSITION_AFTER_FIRST_SENTENCE,
    "after_first_sentence": POSITION_AFTER_FIRST_SENTENCE,
}
_SENTENCE_END_RE = re.compile(r"[。！？!?…]+[”’\"）)】\]》〉」』]*")
_FIRST_COMMA_RE = re.compile(r"，|(?<!\d),(?!\d)")


def auto_event_hint() -> str:
    """Canonical Chinese event list shown to the automatic director."""
    return " ".join(AUTO_EVENTS)


def canonical_auto_event(tag: str) -> str:
    raw = str(tag or "").strip()
    raw = _AUTO_ALIASES.get(raw, raw)
    return raw if raw in AUTO_EVENTS else ""


def normalize_position(position: str) -> str:
    return _POSITION_ALIASES.get(str(position or "").strip(), POSITION_NONE)


def _has_spoken_body(text: str) -> bool:
    return bool(re.search(r"[A-Za-z0-9\u4e00-\u9fff]", text or ""))


def insert_auto_event(text: str, tag: str, position: str) -> str:
    """Insert one whitelisted event without changing the spoken characters."""
    original = str(text or "")
    event = canonical_auto_event(tag)
    place = normalize_position(position)
    if not original or not event or place == POSITION_NONE:
        return original
    if has_speech_events(original):
        return original
    if place == POSITION_SENTENCE_START:
        lead = len(original) - len(original.lstrip())
        return original[:lead] + event + original[lead:]
    if place == POSITION_AFTER_FIRST_COMMA:
        match = _FIRST_COMMA_RE.search(original)
        if not match or not _has_spoken_body(original[match.end() :]):
            return original
        return original[: match.end()] + event + original[match.end() :]
    match = _SENTENCE_END_RE.search(original)
    if not match or not _has_spoken_body(original[match.end() :]):
        return original
    return original[: match.end()] + event + original[match.end() :]


def local_event_hint(limit: int = 12) -> str:
    """Prompt-friendly event list loaded from the local catalog."""
    preferred = (
        "(sigh)",
        "(laugh)",
        "(cough)",
        "[笑]",
        "[叹气]",
        "[轻笑]",
        "[清嗓子]",
        "[停顿]",
    )
    ordered = [tag for tag in preferred if tag in LOCAL_EVENTS]
    ordered += [tag for tag in LOCAL_EVENTS if tag not in ordered]
    return " ".join(ordered[: max(1, int(limit))])





