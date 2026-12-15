"""Independent delivery director for Breeze TTS.

The director only chooses an instruction and, optionally, one safe vocal event
plus its position. It never returns or rewrites the spoken text.
"""

from __future__ import annotations

import asyncio
import html
from time import perf_counter
from collections import OrderedDict
import re
from dataclasses import dataclass

from astrbot.api import logger

from .speech_tags import (
    AUTO_EVENTS,
    SPECIAL_EVENTS,
    local_event_hint,
    POSITION_NONE,
    canonical_auto_event,
    insert_auto_event,
    normalize_position,
    parse_speech,
)

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>", re.I)
_KEY_RE = re.compile(
    r"^\s*(语气|tone|气声|事件|tag|位置|插入位置|position)\s*[:：]\s*(.*?)\s*$", re.I
)
_PLAIN_LIMIT = 40

LOCAL_DIRECTOR_SYSTEM_PROMPT = (
    "你是一位 TTS 配音导演。请根据用户上文和待朗读台词的情绪语境，输出配音方案。\n"
    "严禁回答、续写、解释或改写台词。\n"
    "严格只输出下面三行，不要输出其他内容：\n"
    "语气：<25字以内的中文声学提示，只描述语速、音量与情绪基调；不要写性别、年龄、音色，不要写大喊或极快；平淡客观句填“自然”>\n"
    "气声：<无，或允许标签中的一个>\n"
    "位置：<无 / 句首 / 在“原文短语，”之后>\n"
    "短语须原样引用，包含末尾标点，最多48字符，唯一出现，后面必须还有正文。"
    "优先无事件。客观问答、严肃倾诉、已有笑声文字时不要加笑。轻松打趣可轻笑，"
    "明确失落或疲惫才叹气。吸气、呼气只用于明显的情绪转折。特殊反应须有明确依据。"
    "台词已有拟声标签时气声和位置都填“无”。"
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
    return "<user_message>" + user_text + "</user_message>\n<reply>" + reply_text + "</reply>"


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
        value = (
            match.group(2).strip()
            if key in {"位置", "插入位置", "position"}
            else _clean(match.group(2))
        )
        if key in {"语气", "tone"}:
            fields["instruction"] = value
        elif key in {"气声", "事件", "tag"}:
            fields["tag"] = value
        elif key in {"位置", "插入位置", "position"}:
            fields["position"] = value

    if fields:
        instruction = fields.get("instruction", "")
        if instruction.lower() in {"自然", "无", "none", "natural"}:
            instruction = ""
        tag = ""
        position = ""
        if fields.get("tag") and fields["tag"].lower() not in {"无", "none", "无标签"}:
            tag = canonical_auto_event(fields["tag"])
            position = normalize_position(html.unescape(fields.get("position", "")))
            if not tag or position == POSITION_NONE:
                tag = ""
                position = ""
        return Delivery(instruction=instruction[:25], tag=tag, position=position)

    # Backward-compatible fallback for models that ignore the protocol.
    if (
        clean_raw
        and "\n" not in clean_raw
        and len(clean_raw) <= _PLAIN_LIMIT
        and not re.search(r"[\[\]()（）]", clean_raw)
    ):
        return Delivery(instruction=clean_raw)
    return Delivery()


async def _resolve_provider_id(plugin, event, allow_headless: bool = False) -> str:
    if getattr(plugin, "llm_recognition", ""):
        return str(plugin.llm_recognition).strip()
    ctx = getattr(plugin, "context", None)
    if ctx is None:
        return ""
    if event is not None:
        return await ctx.get_current_chat_provider_id(umo=event.unified_msg_origin)
    if not allow_headless:
        return ""
    get_async = getattr(ctx, "get_using_provider_async", None)
    if callable(get_async):
        prov = await get_async(umo=None)
        if prov is not None and hasattr(prov, "meta"):
            return str(prov.meta().id or "").strip()
    get_sync = getattr(ctx, "get_using_provider", None)
    if callable(get_sync):
        prov = get_sync(umo=None)
        if prov is not None and hasattr(prov, "meta"):
            return str(prov.meta().id or "").strip()
    get_all = getattr(ctx, "get_all_providers", None)
    if callable(get_all):
        provs = get_all() or []
        if provs and hasattr(provs[0], "meta"):
            return str(provs[0].meta().id or "").strip()
    return ""


# Number of intervening successful replies, then same-event cooldown.
_LIMITS = {"克制": (3, 5), "自然": (1, 3), "丰富": (0, 1)}
_RARE = frozenset(SPECIAL_EVENTS)


class EventMemory:
    """Bounded per-session state. Reserve only between selection and completion."""

    def __init__(self):
        self.recent = OrderedDict()
        self.pending = set()

    def choices(self, key, mode, allowed):
        if not key:
            return allowed
        history = self.recent.get(key, [])
        gap, repeat = _LIMITS[mode]
        if key in self.pending or (gap and any(history[-gap:])):
            return ()
        return tuple(
            tag
            for tag in allowed
            if tag not in history[-(max(6, repeat) if tag in _RARE else repeat) :]
        )

    def finish(self, key, tag, success):
        if not key:
            return
        if tag:
            self.pending.discard(key)
        if success:
            self.recent[key] = (self.recent.get(key, []) + [tag])[-6:]
            self.recent.move_to_end(key)
            if len(self.recent) > 512:
                self.recent.popitem(last=False)


@dataclass
class EventTurn:
    memory: EventMemory
    key: str
    tag: str = ""

    def finish(self, success):
        self.memory.finish(self.key, self.tag, success)


@dataclass
class _Timing:
    provider: float = 0.0
    model: float = 0.0
    status: str = "跳过"


async def resolve_delivery(
    plugin,
    event,
    text: str,
    *,
    allow_headless: bool = False,
    force_auto: bool = False,
    turn: EventTurn | None = None,
    report=None,
) -> tuple[str, str]:
    """Measure the director separately from local audio synthesis."""
    start = perf_counter()
    timing = _Timing()
    try:
        return await _resolve_delivery(
            plugin, event, text, allow_headless, force_auto, turn, timing, report
        )
    finally:
        total = perf_counter() - start
        logger.debug(
            "语气导演耗时 总计 %.2f ms，选模型 %.2f ms，模型等待 %.2f ms，本地处理 %.2f ms（%s）",
            total * 1000,
            timing.provider * 1000,
            timing.model * 1000,
            (total - timing.provider - timing.model) * 1000,
            timing.status,
        )


async def _resolve_delivery(plugin, event, text, allow_headless, force_auto, turn, timing, report=None):
    parts = parse_speech(
        text,
        backend=getattr(plugin, "backend_name", "local"),
        allow_events=True,
    )
    speech_text = parts.speech
    fallback = plugin.preset_instruction()
    if not speech_text or (event is None and not allow_headless):
        return speech_text, fallback
    custom = "" if force_auto else str(getattr(plugin, "custom_instruction", "") or "").strip()
    auto_tone = force_auto or (not custom and getattr(plugin, "enable_auto_instruction", True))
    mode = getattr(plugin, "event_mode", "跟随语气")
    if mode == "跟随语气":
        mode = "自然" if auto_tone else "关闭"
    allowed = ()
    if (
        mode in _LIMITS
        and getattr(plugin, "backend_name", "local") == "local"
        and not parts.has_events
    ):
        allowed = AUTO_EVENTS
        if turn:
            allowed = turn.memory.choices(turn.key, mode, allowed)
    if not auto_tone and not allowed:
        return speech_text, custom or fallback

    try:
        started = perf_counter()
        try:
            provider_id = await _resolve_provider_id(plugin, event, allow_headless=allow_headless)
        finally:
            timing.provider = perf_counter() - started
        if not provider_id:
            timing.status = "未找到模型"
            logger.debug("语气导演未找到模型，使用预设")
            return speech_text, custom or fallback
        system_prompt = CLOUD_DIRECTOR_SYSTEM_PROMPT
        if allowed:
            system_prompt = (
                LOCAL_DIRECTOR_SYSTEM_PROMPT
                + "\n可用气声标签："
                + local_event_hint(allowed=allowed, bilingual=False)
                + "。表现程度："
                + mode
                + "。没有合适事件时填无。"
            )
        timeout = float(getattr(plugin, "auto_instruction_timeout", 4.0) or 4.0)
        prompt = build_director_prompt(event, speech_text)
        started = perf_counter()
        try:
            response = await asyncio.wait_for(
                plugin.context.llm_generate(
                    chat_provider_id=provider_id,
                    system_prompt=system_prompt,
                    prompt=prompt,
                ),
                timeout=timeout,
            )
            timing.status = "已返回"
        finally:
            timing.model = perf_counter() - started
        raw = getattr(response, "completion_text", "") or ""
        delivery = parse_director_output(raw)
        if report is not None:
            if delivery.instruction:
                report["source"] = "自动生成"
            elif re.search(r"(?im)^\s*(?:语气|tone)\s*[:：]\s*(?:自然|无|none|natural)\s*$", raw):
                report["source"] = "自动选择自然语气"
            else:
                report["source"] = "未识别语气，使用默认设置"
        if not any(_KEY_RE.match(line) for line in raw.splitlines()):
            logger.debug("语气导演未按字段格式回复，尝试单行语气或预设")
    except Exception as exc:
        if report is not None:
            report["source"] = "生成超时，使用默认设置" if isinstance(exc, TimeoutError) else "生成失败，使用默认设置"
        timing.status = type(exc).__name__
        logger.debug("语气导演回退，原因 %s", timing.status)
        return speech_text, custom or fallback

    instruction = (delivery.instruction if auto_tone else custom) or fallback
    if delivery.tag not in allowed:
        logger.debug("未添加事件，导演未选择有效事件或事件被限制")
        return speech_text, instruction
    # Another reply may have completed while the director was running.
    if turn and delivery.tag not in turn.memory.choices(turn.key, mode, allowed):
        logger.debug("同会话事件处于冷却期")
        return speech_text, instruction
    result = insert_auto_event(speech_text, delivery.tag, delivery.position)
    if result == speech_text:
        if report is not None:
            report["note"] = "事件位置不明确，已跳过"
        logger.debug("事件位置无效或不唯一，保留正文")
    elif turn and turn.key:
        turn.tag = delivery.tag
        turn.memory.pending.add(turn.key)
    return result, instruction
