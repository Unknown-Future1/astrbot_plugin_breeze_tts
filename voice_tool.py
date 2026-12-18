"""语音工具调用与模型最终回复的重复内容处理。"""

from __future__ import annotations
import asyncio
import json
import re
from pydantic import Field
from pydantic.dataclasses import dataclass
import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import FunctionTool, ToolExecResult
from astrbot.core.astr_agent_context import AstrAgentContext
from .segments import SENT_END_CHARS
from .speech_tags import parse_speech, local_event_hint

ZERO_WIDTH = "\u200b"
VOICE_FAIL_TEXT = "语音没合成出来，稍后再试。"

_DELIVERY_ACK_RE = re.compile(
    r"^(?:语音(?:已经|已)?发(?:出来|过去|送成功|送完)?了[，,。.！!？?\s]*|（语音已发送）|\(语音已发送\)|语音已发送[，,。.！!？?\s]*)+"
)
_VOICE_TEXT_NOISE_RE = re.compile(r"[\s，,。.！!？?、；;：:\"'“”‘’（）()【】\[\]\u200b]")


def _normalize_voice_text(text: str) -> str:
    return _VOICE_TEXT_NOISE_RE.sub("", text or "")


def _clean_voice_final(spoken: str, final: str) -> str:
    """返回最终要发送的文字；返回空串表示这是重复/确认语，应抑制。"""
    text = (final or "").replace(ZERO_WIDTH, "").strip()
    text = _DELIVERY_ACK_RE.sub("", text).strip()
    if not text:
        return ""
    if not spoken:
        return text
    if _normalize_voice_text(text) == _normalize_voice_text(spoken):
        return ""
    # 模型把朗读文本和新回答拼在一起时，去掉开头的朗读文本。
    if text.startswith(spoken) and (
        spoken[-1] in SENT_END_CHARS
        or text[len(spoken) : len(spoken) + 1] in " ，,。.!！？?；;：:\n"
    ):
        rest = text[len(spoken) :].lstrip("，,。.！!？?、；;：: \n")
        return rest
    return text


_FALLBACK_ACK_RE = re.compile(
    r"^\s*(?:语音|[两二三四五六七八九十\d]+条(?:语音)?都?)"
    r"(?:没(?:有)?合成(?:出来|成功)|合成失败)(?:[，,]\s*只发(?:出去|出|送)?了?(?:一行)?文字)?"
    r"(?:[。.!！\n]\s*|$)(?:那就用文字说吧[：:]\s*)?"
)


_SENT_ACK_RE = re.compile(
    r"^(?:这)?[一两二三四五六七八九十\d]+条(?:语音)?都?发(?:完|好|出去|送完)了[。.!！\s]*$"
)
_TEXT_ACK_RE = re.compile(
    r"^(?:这条内容先以文字发过去了|(?:这)?[两二三四五六七八九十\d]+条都没合成成功[，,]\s*只有文字发出去了)[。.!！\s]*$"
)


def _clean_tool_reply(calls, text):
    states = {call["state"] for call in calls}
    if states and states <= {"voice_sent", "text_sent"}:
        message = text.strip()
        if message.rstrip("。.!！") == "任务完成" and "voice_sent" in states:
            return ""
        if states == {"voice_sent"} and _SENT_ACK_RE.fullmatch(message):
            return ""
        if "text_sent" in states and _TEXT_ACK_RE.fullmatch(message):
            return ""
    if any(call["state"] == "text_sent" for call in calls):
        text = _FALLBACK_ACK_RE.sub("", text)
    for call in calls:
        if call["state"] in ("voice_sent", "text_sent"):
            text = _clean_voice_final(call["text"], text)
    return text


def _clean_tool_chain(calls, chain):
    kept = []
    for component in chain:
        if isinstance(component, Comp.Plain):
            cleaned = _clean_tool_reply(calls, component.text)
            if not cleaned:
                continue
            component.text = cleaned
        kept.append(component)
    chain[:] = kept


@dataclass
class BreezeTTSTool(FunctionTool[AstrAgentContext]):
    """让模型可以主动"开口说话"的工具"""

    name: str = "clone_tts"
    description: str = (
        "把文本转成语音发出去。当用户想听声音、让你说句话、或要求用语音回答时调用。"
        "text 是你要说的内容；context_texts 是你希望的说话风格（可选）。工具已发送的内容无需复述或另行确认。"
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "需要转换为语音的文本",
                },
                "context_texts": {
                    "type": "string",
                    "description": (
                        "可选的语气指令，用自然语言描述希望的语气/语速/音量，"
                        "例如：'温柔一点，语速稍慢'。不需要就留空。"
                    ),
                },
            },
            "required": ["text"],
        }
    )

    plugin: object = Field(default=None, repr=False)

    async def call(self, context: ContextWrapper[AstrAgentContext], **kwargs) -> ToolExecResult:
        try:
            return await self._call(context, **kwargs)
        except Exception:  # noqa: BLE001
            tag = getattr(self.plugin, "_tag", "[BreezeTTS]")
            logger.exception(f"{tag} 工具执行异常")
            return "语音合成失败"

    async def _call(self, context: ContextWrapper[AstrAgentContext], **kwargs) -> ToolExecResult:
        if not self.plugin:
            return "插件未正确初始化"
        if not self.plugin.enable_tts:
            return "语音合成已关闭"
        raw_text = str(kwargs.get("text") or "").strip()
        if not raw_text:
            return "文本不能为空"
        parts = parse_speech(
            raw_text,
            backend=self.plugin.backend_name,
            allow_events=True,
        )
        text = parts.display
        speech_text = parts.speech
        if not text:
            return "只有拟声标签，没有可朗读的正文"
        if not speech_text:
            if parts.has_events:
                return "拟声标签在当前后端没有可用的合成文本"
            speech_text = text

        too_long = len(text) > self.plugin.max_length
        if len(text) < self.plugin.min_length:
            return f"文本长度低于下限 {self.plugin.min_length}，跳过语音合成"
        if self.plugin.hit_blocked(text):
            return "文本包含屏蔽词，跳过语音合成"

        instruction = str(kwargs.get("context_texts") or "").strip()
        if not instruction:
            instruction = parts.style
        if not instruction:
            instruction = self.plugin.custom_instruction or self.plugin.preset_instruction()

        ev = context.context.event
        calls = ev.get_extra("breeze_tool_calls")
        if calls is None:
            calls = []
            ev.set_extra("breeze_tool_calls", calls)
        call = dict(
            id=len(calls) + 1,
            text=text,
            speech=speech_text,
            instruction=instruction,
            state="running",
        )
        calls.append(call)
        try:
            audio = (
                None
                if too_long
                else await self.plugin.synthesize(ev, speech_text, instruction)
            )
        except asyncio.CancelledError:
            call["state"] = "cancelled"
            raise
        except Exception:
            logger.exception(f"{self.plugin._tag} 工具合成异常")
            audio = None

        if audio:
            chain = [Comp.Record.fromBase64(audio)]
            if self.plugin.enable_llm_response:
                chain.insert(0, Comp.Plain(text))
        else:
            if not too_long:
                logger.warning(f"{self.plugin._tag} 工具合成失败，回退文字")
            chain = [Comp.Plain(text)]
        call["state"] = "sending"
        try:
            await ev.send(ev.chain_result(chain))
        except asyncio.CancelledError:
            call["state"] = "cancelled"
            raise
        except Exception:
            call["state"] = "send_failed"
            logger.warning(f"{self.plugin._tag} 工具消息发送失败")
            return "消息发送失败，请用文字回答，不要再次调用语音工具或声称已发送。"
        call["state"] = "voice_sent" if audio else "text_sent"
        # 复用实际发送的可读正文，由 AstrBot 将工具结果纳入当前会话。
        if audio:
            status = "语音已发送"
        elif too_long:
            status = "超过语音长度上限，已发送文字"
        else:
            status = "语音合成失败，已发送文字"
        return f"{status}。无需重发、复述或确认。已发送正文：{json.dumps(text, ensure_ascii=False)}"


def register_voice_tool(plugin):
    tool = BreezeTTSTool(plugin=plugin)
    suggest_events = (
        plugin.backend_name == "local"
        and plugin.event_mode != "关闭"
        and (
            plugin.event_mode != "跟随语气"
            or (plugin.enable_auto_instruction and not plugin.custom_instruction)
        )
    )
    tags = local_event_hint() if suggest_events else ""
    tool.description = (
        "把文本转成语音发出去。当用户想听声音、让你说句话、或要求用语音回答时调用。"
        f"text 是你要说的内容，长度需在 {plugin.min_length}~{plugin.max_length} 字之间；"
        "context_texts 是你希望的说话风格（可选）。工具已发送的内容无需复述或另行确认。"
    )
    if tags:
        tool.description += (
            f"可用拟声事件：{tags}。" "仅在语境自然时选一个标签，中文和英文二选一，不要堆叠。"
        )
    else:
        tool.description += "不要主动添加拟声事件标签。"
    plugin.context.add_llm_tools(tool)
