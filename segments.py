"""文本归一化、分段边界和声音事件位置。"""

from __future__ import annotations
import re
from .speech_tags import event_layout, attach_events

SENT_END_CHARS = "。！？!?…"


def _normalize_tts_text(text: str) -> str:
    """换行默认归一化：单换行→逗号，空行→句号；分段开关不影响这一步。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    def blank_repl(match):
        before = text[: match.start()].rstrip()
        if before and before[-1] in SENT_END_CHARS:
            return ""
        return "。"

    text = re.sub(r"[ \t]*\n(?:[ \t]*\n)+[ \t]*", blank_repl, text)

    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch != "\n":
            out.append(ch)
            i += 1
            continue

        prev = ""
        for c in reversed(out):
            if not c.isspace():
                prev = c
                break
        nxt = ""
        j = i + 1
        while j < len(text) and text[j].isspace():
            j += 1
        if j < len(text):
            nxt = text[j]

        punctuation = SENT_END_CHARS + "，,；;：:"
        if prev not in punctuation and nxt not in punctuation:
            out.append("，")
        i += 1

    return "".join(out).strip().lstrip("。，,；;：:")


def split_for_tts(text: str, max_chars: int = 30, *, min_chars: int = 0) -> list[str]:
    """Measure only spoken text. Attach events after merging short phrases."""
    text = _normalize_tts_text(text)
    if not text:
        return []
    plain, marks = event_layout(text)
    if len(plain) <= min_chars or not plain.strip():
        return [text]
    pieces = _split_plain(plain, max_chars)
    if len(pieces) <= 1:
        return [text]
    return attach_events(plain, pieces, marks)


def _split_plain(text: str, max_chars: int) -> list[str]:
    # 换行已在归一化阶段处理。每次追加时完成短句合并。
    result = []

    def push(piece):
        if not piece:
            return
        if result and len(piece) < 10 and len(result[-1]) + len(piece) <= max_chars + 10:
            result[-1] += piece
        else:
            result.append(piece)

    for sentence in re.split(r"(?<=[。！？!?…])", text):
        sentence = sentence.strip()
        if len(sentence) <= max_chars:
            push(sentence)
            continue
        current = ""
        for clause in re.split(r"(?<=[，,、；;：:])", sentence):
            clause = clause.strip()
            if len(current) + len(clause) > max_chars:
                push(current)
                current = ""
            current += clause
        push(current)
    return result
