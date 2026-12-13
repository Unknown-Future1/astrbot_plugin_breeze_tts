"""Independent delivery director for Breeze TTS.

The director only chooses an instruction and, optionally, one safe vocal event
plus its position. It never returns or rewrites the spoken text.
"""

from __future__ import annotations

import asyncio
import html
import re
from dataclasses import dataclass

from .speech_tags import (
    AUTO_EVENTS,
    POSITION_NONE,
    canonical_auto_event,
    has_speech_events,
    insert_auto_event,
    normalize_position,
    parse_speech,
)

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.I)
_KEY_RE = re.compile(r"^\s*(语气|tone|气声|tag|位置|position)\s*[:：]\s*(.*?)\s*$", re.I)
_PLAIN_LIMIT = 40

LOCAL_DIRECTOR_SYSTEM_PROMPT = (
    "你是一位 TTS 配音导演。请根据用户上文和待朗读台词的情绪语境，输出配音方案。\n"
    "严禁回答、续写、解释或改写台词。\n"
    f"可用气声标签：{' '.join(AUTO_EVENTS)}\n"
    "严格只输出下面三行，不要输出其他内容：\n"
    "语气：<25字以内的中文声学提示，只描述语速、音量与情绪基调；不要写性别、年龄、音色，不要写大喊或极快；平淡客观句填“自然”>\n"
    "气声：<无，或上述标签中的一个>\n"
    "位置：<无 / 句首 / 第一个逗号后 / 第一句后>\n"
    "规则：台词已有拟声标签时气声和位置都填“无”；台词只有一句话时不要选“第一句后”。"
)

CLOUD_DIRECTOR_SYSTEM_PROMPT = (
    "你是一位 TTS 配音导演。请根据用户上文和待朗读台词的情绪语境，输出配音方案。\n"
    "严禁回答、续写、解释或改写台词；不要输出拟声标签。\n"
    "严格只输出一行：\n"
    "语气：<25字以内的中文声学提示，只描述语速、音量与情绪基调；平淡客观句填“自然”>"
)


@dataclass(frozen=True)
class Delivery:
    instruction: str = ""
    tag: str = ""
    position: str = ""


def build_director_prompt(event, text: str) -> str:
    user_text = html.escape(str(getattr(event, "message_str", "") or "")[:150])
    reply_text = html.escape(str(text or "")[:800])
    return (
        "<user_message>"
        + user_text
        + "</user_message>\n<reply>"
        + reply_text
        + "</reply>"
    )


def _clean(value: str) -> str:
    return str(value or "").strip().strip("\"'“”‘’")


def parse_director_output(raw: str) -> Delivery:
    """Parse the three-line protocol, with a small single-line fallback."""
    clean_raw = _THINK_RE.sub("", str(raw or "")).strip()
    fields: dict[str, str] = {}
    for line in clean_raw.splitlines():
        match = _KEY_RE.match(line)
        if not match:
            continue
        key = match.group(1).lower()
        value = _clean(match.group(2))
        if key in {"语气", "tone"}:
            fields["instruction"] = value
        elif key in {"气声", "tag"}:
            fields["tag"] = value
        elif key in {"位置", "position"}:
            fields["position"] = value

    if fields:
        instruction = fields.get("instruction", "")
        if instruction.lower() in {"自然", "无", "none", "natural"}:
            instruction = ""
        tag = ""
        position = ""
        if fields.get("tag") and fields["tag"].lower() not in {"无", "none", "无标签"}:
            tag = canonical_auto_event(fields["tag"])
            position = normalize_position(fields.get("position", ""))
            if not tag or position == POSITION_NONE:
                tag = ""
                position = ""
        return Delivery(instruction=instruction[:80], tag=tag, position=position)

    # Backward-compatible fallback for models that ignore the protocol.
    if (
        clean_raw
        and "\n" not in clean_raw
        and len(clean_raw) <= _PLAIN_LIMIT
        and not re.search(r"[\[\]()（）]", clean_raw)
    ):
        return Delivery(instruction=clean_raw)
    return Delivery()


async def resolve_delivery(plugin, event, text: str) -> tuple[str, str]:
    """Return ``(speech_text, instruction)`` for one synthesis call.

    Manual overrides, custom instructions, previews and disabled automatic
    analysis are handled before any LLM call.
    """
    parts = parse_speech(
        text,
        backend=getattr(plugin, "backend_name", "local"),
        allow_events=True,
    )
    speech_text = parts.speech or text
    if event is None:
        return speech_text, plugin.preset_instruction()
    custom = str(getattr(plugin, "custom_instruction", "") or "").strip()
    if custom:
        return speech_text, custom
    if not getattr(plugin, "enable_auto_instruction", True):
        return speech_text, plugin.preset_instruction()

    try:
        if getattr(plugin, "llm_recognition", ""):
            provider_id = plugin.llm_recognition
        else:
            provider_id = await plugin.context.get_current_chat_provider_id(
                umo=event.unified_msg_origin
            )
        system_prompt = (
            LOCAL_DIRECTOR_SYSTEM_PROMPT
            if getattr(plugin, "backend_name", "local") == "local"
            else CLOUD_DIRECTOR_SYSTEM_PROMPT
        )
        timeout = float(getattr(plugin, "auto_instruction_timeout", 4.0) or 4.0)
        response = await asyncio.wait_for(
            plugin.context.llm_generate(
                chat_provider_id=provider_id,
                system_prompt=system_prompt,
                prompt=build_director_prompt(event, speech_text),
            ),
            timeout=timeout,
        )
        delivery = parse_director_output(
            getattr(response, "completion_text", "") or ""
        )
    except Exception:  # noqa: BLE001
        return speech_text, plugin.preset_instruction()

    instruction = delivery.instruction or plugin.preset_instruction()
    # Never let the director add a second event when the writer already used one.
    if has_speech_events(speech_text):
        return speech_text, instruction
    if (
        getattr(plugin, "backend_name", "local") == "local"
        and delivery.tag
        and delivery.position
    ):
        speech_text = insert_auto_event(speech_text, delivery.tag, delivery.position)
    return speech_text, instruction

