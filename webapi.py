"""「服务控制」页面的 Web API。

页面在 pages/服务控制/，通过 AstrBotPluginPage.apiGet / apiPost 调这里。
所有路由以插件名为前缀：/api/plug/<插件名>/<route>

能力：
  status                  看服务状态（端口/进程/模型/音色）
  start / stop / restart  起停服务
  voice                   切换音色（即时生效，不重载插件）
  voices                  音色库明细（时长/描述/文件是否存在）
  voice_add               克隆新音色（只收 WAV）
  voice_delete            移除音色（内存 + .breeze 文件）
  preview                 试听：指定音色合成一小段

设计原则：阻塞操作（起停服务、写文件）扔进线程池，别卡住事件循环；
网络调用走 aiohttp，且 trust_env=False（避免系统代理劫持 127.0.0.1）。
"""

from __future__ import annotations

import asyncio
from .preview_history import operate, scope
from .speech_tags import event_layout, LOCAL_EVENTS, _GROUPS, _category
import base64
import binascii
import json
import os
import re
import time
import webbrowser
from pathlib import Path
from urllib.parse import quote

import aiohttp
from quart import jsonify, request

from astrbot.api import logger

from .delivery_director import _resolve_provider_id, resolve_delivery
from .utils.secret_store import decrypt_secret, encrypt_secret, is_encrypted
from .sampling_profiles import fresh_seed
from .speech_tags import has_speech_events, parse_speech

MAX_UPLOAD = 5 * 1024 * 1024  # 5 MB：与官方克隆预览限制保持一致
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


async def _run(func, *args):
    """把阻塞调用丢到线程池，避免卡住事件循环。"""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: func(*args))


def _downloads_dir() -> str:
    """本机「下载」目录：Windows 已知文件夹 → 注册表 → ~/Downloads。"""
    if os.name == "nt":
        try:  # 已知文件夹最准（用户可能把下载夹挪到别的盘）
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            guid = _GUID(
                0x374DE290, 0x123F, 0x4565,
                (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B),
            )
            buf = ctypes.c_wchar_p()
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(buf)
            )
            if hr == 0 and buf.value:
                path = buf.value
                ctypes.windll.ole32.CoTaskMemFree(buf)
                if path:
                    return path
        except Exception:  # noqa: BLE001
            pass
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                raw, _ = winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")
            path = os.path.expandvars(str(raw or ""))
            if path:
                return path
        except Exception:  # noqa: BLE001
            pass
    folder = Path.home() / "Downloads"
    return str(folder) if folder.exists() else ""


def _is_wav(raw: bytes) -> bool:
    return len(raw) > 44 and raw[0:4] == b"RIFF" and raw[8:12] == b"WAVE"

def preview_sentence(ref_text: str) -> str:
    """Pick a fixed, neutral preview line without exposing a text field."""
    text = str(ref_text or "")
    has_han = bool(re.search(r"[\u4e00-\u9fff]", text))
    has_ascii = bool(re.search(r"[A-Za-z]", text))
    if has_han or not has_ascii:
        return "你好，我是你的新音色。很高兴认识你。"
    return "Hello, this is my new voice. It's nice to meet you."


def clean_design_description(text: str) -> str:
    """Clean one LLM-generated voice description."""
    text = str(text or "")
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I)
    text = text.strip().strip("\"'“”‘’「」").strip()
    text = re.sub(r"\s+", " ", text).strip()
    return text[:300]


def register_web_apis(plugin) -> None:
    base = f"/{plugin.name}"

    def add(route: str, handler, methods, desc: str) -> None:
        plugin.context.register_web_api(f"{base}/{route}", handler, methods, desc)

    def manager():
        return plugin.service

    def api_base() -> str:
        return plugin.client.base

    def session() -> aiohttp.ClientSession:
        return aiohttp.ClientSession(
            trust_env=False, timeout=aiohttp.ClientTimeout(total=120)
        )

    # ------------------------------------------------------------- 状态
    def is_cloud() -> bool:
        return getattr(plugin, "backend_name", "local") == "cloud"

    def tag() -> str:
        return "[BreezeTTS][cloud]" if is_cloud() else "[BreezeTTS][local]"

    cloud_voice_state = {"cache": {}, "flights": {}, "failures": {}, "version": 0}

    def invalidate_library(*, account=False):
        state = cloud_voice_state
        state["version"] += 1
        state["failures"].clear()
        if account:
            state["cache"].clear()
        else:
            # Retain a stale fallback until the refreshed library arrives.
            for key, (stamp, payload) in list(state["cache"].items()):
                if key[0] != "default":
                    state["cache"][key] = (stamp, {**payload, "invalidated": True})

    cloud_design_lock = asyncio.Lock()
    local_save_lock = asyncio.Lock()

    def live_cloud_key() -> str:
        """优先从插件配置里现读密钥（设置页改了这里也能看到），读不到再用内存里的。"""
        try:
            cfg = plugin.config.get("cloud")
            raw = str((cfg or {}).get("api_key") or "").strip() if isinstance(cfg, dict) else ""
        except Exception:  # noqa: BLE001
            raw = ""
        if raw:
            if is_encrypted(raw):
                return decrypt_secret(raw) or getattr(plugin, "cloud_api_key", "")
            return raw
        return getattr(plugin, "cloud_api_key", "") or ""

    def mask_key(key: str) -> str:
        key = (key or "").strip()
        if not key:
            return ""
        head = key[:12] if len(key) > 12 else key[:4]
        return head + "•" * 20

    async def status():
        if is_cloud():
            if request.args.get("check") == "1":
                plugin.client.clear_health_cache()
            healthy = await plugin.client.health(timeout=6.0)
            payload = {
                "backend": "cloud",
                "service_running": False,
                "healthy": bool(healthy),
                "connection_state": getattr(plugin.client,"connection_state","online" if healthy else "error"),
                "api": getattr(plugin, "cloud_base_url", ""),
                "api_key_configured": bool(live_cloud_key()),
                "api_key_masked": mask_key(live_cloud_key()),
                "cloud_voice_library_url": "https://breezeblue.ai/zh/voice-library",
                "cloud_clone_url": "https://breezeblue.ai/zh/app/voice-clone",
                "port": 0,
                "model_dir": "",
                "model_name": "",
                "webui": "",
                "voice_id": getattr(plugin, "voice_id", ""),
                "voice_name": getattr(plugin, "cloud_voice_name", ""),
                "message": "Breeze Blue 云端模式" if healthy else "云端 API 不可达或配置不完整",
            }
        else:
            payload = await _run(manager().status)
            payload["backend"] = "local"
        # 页面只额外需要「当前音色」；端口/模型/目录在 status() 里已经有了，不再重复回
        payload["history_scope"] = scope(plugin)
        payload["config"] = {"voice_id": getattr(plugin, "voice_id", "")}
        # 试听区要用的风格预设；文案与设置页保持一致
        payload["presets"] = [
            {"id": "auto", "label": "自动生成语气指令"},
            {"id": "normal", "label": "自然"},
            {"id": "gentle", "label": "温柔（稍慢、偏轻）"},
            {"id": "whisper", "label": "耳语（极慢、很小声）"},
        ]
        payload["downloads_dir"] = _downloads_dir()
        payload["defaults"] = {
            "style_preset": "auto",
            "custom_instruction": getattr(plugin, "custom_instruction", ""),
        }
        jobs = getattr(plugin, "synth_jobs", None)
        payload["synth_jobs"] = jobs.recent(5) if jobs else []
        if not is_cloud():
            payload["voices"] = [
                v for v in payload.get("voices", [])
                if v not in plugin._preview_temp_ids
            ]
        return jsonify(payload)

    # ------------------------------------------------------------- 云端 API Key
    async def cloud_api_key():
        """保存云端 API Key：加密写入插件配置，并立刻刷新运行中的云端客户端。"""
        body = await request.get_json(silent=True) or {}
        key = str(body.get("api_key") or "").strip()
        if len(key) < 8 or any(ch.isspace() for ch in key):
            return jsonify({"ok": False, "message": "API Key 格式不对，请完整粘贴 brz_ 开头的密钥"}), 400
        merged = dict(plugin.config)
        cloud = dict(merged.get("cloud") or {})
        cloud["api_key"] = encrypt_secret(key) or key
        merged["cloud"] = cloud
        try:
            plugin.config.save_config(merged)
        except Exception:  # noqa: BLE001
            return jsonify({"ok": False, "message": "保存配置失败，看一下 AstrBot 日志"}), 500
        plugin.cloud_api_key = key
        if is_cloud():
            plugin.client.replace_api_key(key)
            plugin.cloud_voice_name = ""
            invalidate_library(account=True)
        healthy = False
        if is_cloud():
            healthy = bool(await plugin.client.health(timeout=6.0))
        return jsonify({
            "ok": True,
            "healthy": healthy,
            "api_key_masked": mask_key(key),
            "message": "API Key 已保存并同步到插件设置" + ("，连接正常" if healthy else ""),
        })

    # ------------------------------------------------------------- 启动/停止
    async def start():
        if is_cloud():
            ok = bool(getattr(plugin, "cloud_api_key", "")) and bool(
                getattr(plugin, "cloud_voice_id", "")
            )
            return jsonify({
                "ok": ok,
                "ready": False,
                "backend": "cloud",
                "message": "云端模式无需启动本地进程；请确认 API Key 与 voice_id"
                if not ok else "云端配置已就绪（无本地进程可启动）",
            })
        body = await request.get_json(silent=True) or {}
        payload = await _run(manager().start, str(body.get("model") or ""))
        if payload.get("ready"):
            plugin.note_activity()
        return jsonify(payload)

    async def stop():
        if is_cloud():
            return jsonify({
                "ok": False,
                "backend": "cloud",
                "message": "云端模式没有本地进程可停止；切回 local 或停用插件即可",
            }), 400
        return jsonify(await _run(manager().stop))

    async def restart():
        if is_cloud():
            healthy = await plugin.client.health(timeout=6.0)
            return jsonify({
                "ok": True,
                "ready": False,
                "healthy": bool(healthy),
                "backend": "cloud",
                "message": "云端模式只重置连接状态，没有本地进程可重启",
            })
        body = await request.get_json(silent=True) or {}
        payload = await _run(manager().restart, str(body.get("model") or ""))
        if payload.get("ready"):
            plugin.note_activity()
        return jsonify(payload)

    # ------------------------------------------------------------- 音色切换
    async def voice():
        """切换音色：只改运行中的客户端 + 落盘配置，不重载插件、不碰服务。"""
        body = await request.get_json(silent=True) or {}
        raw = body.get("voice_id")
        if raw is None:
            return jsonify({"ok": False, "message": "缺少 voice_id 参数"}), 400
        voice_id = str(raw).strip()

        if is_cloud():
            if body.get("source") == "local_design":
                return jsonify({"ok": False, "message": "当前已切换到云端，无法应用本地音色"}), 400
            merged = dict(plugin.config)
            cloud = dict(merged.get("cloud") or {})
            cloud["voice_id"] = voice_id
            merged["cloud"] = cloud
            try:
                plugin.config.save_config(merged)
            except Exception:  # noqa: BLE001
                return jsonify({"ok": False, "message": "保存配置失败，看一下 AstrBot 日志"}), 500
            plugin.voice_id = voice_id
            plugin.cloud_voice_id = voice_id
            plugin.client.voice = voice_id
            plugin.cloud_voice_name = await plugin.client.voice_name(voice_id) if voice_id else ""
            label = plugin.cloud_voice_name or voice_id
            return jsonify({
                "ok": True,
                "voice_id": voice_id,
                "voice_name": plugin.cloud_voice_name,
                "message": f"云端音色已切换：{label or '（未配置）'}",
            })

        available = [v["id"] for v in await _run(manager().voices)]
        if voice_id and available and voice_id not in available:
            return jsonify(
                {"ok": False, "message": f"服务端没有这个音色：{voice_id}（现有：{', '.join(available)}）"}
            ), 400

        merged = dict(plugin.config)
        local = dict(merged.get("local") or {})
        local["voice_id"] = voice_id
        merged["local"] = local
        merged.pop("voice_id", None)
        try:
            plugin.config.save_config(merged)
        except Exception:  # noqa: BLE001
            return jsonify({"ok": False, "message": "保存配置失败，看一下 AstrBot 日志"}), 500

        plugin.voice_id = voice_id
        plugin.client.voice = voice_id
        if voice_id:
            message = f"音色已切换：{voice_id}"
        else:
            await plugin._refresh_voice()
            message = f"已设为自动，当前使用：{plugin.voice_id or '（暂无可用音色）'}"
        return jsonify({"ok": True, "voice_id": plugin.voice_id, "message": message})

    # ------------------------------------------------------------- 音色库
    async def voices():
        if is_cloud():
            try:
                page = max(1, int(request.args.get("page", "1")))
            except (TypeError, ValueError):
                page = 1
            try:
                page_size = max(1, min(int(request.args.get("page_size", "5")), 50))
            except (TypeError, ValueError):
                page_size = 5
            voice_type = str(request.args.get("voice_type") or "all").strip().lower()
            if voice_type not in {"all", "personal", "default"}:
                voice_type = "all"
            search = str(request.args.get("search") or "").strip()
            token = str(request.args.get("next_page_token") or "").strip()
            refresh = str(request.args.get("refresh") or "").lower() in {
                "1",
                "true",
                "yes",
            }
            cache_key = (voice_type, page, page_size, search, token)
            state = cloud_voice_state
            if request.args.get("changed") == "1":
                invalidate_library()
            version = state["version"]
            cache = state["cache"]
            now = time.monotonic()
            cached = cache.get(cache_key)
            failure = state["failures"].get(cache_key)
            cooling = failure and failure[0] > now
            ttl = 1800 if voice_type == "default" else 60

            def fallback(message="", revalidate=False):
                if cached:
                    stamp, data = cached
                    return jsonify(
                        {
                            **data,
                            "current": getattr(plugin, "voice_id", ""),
                            "cached": True,
                            "age": int(time.monotonic() - stamp),
                            "message": message,
                            "revalidate": revalidate,
                        }
                    )
                return jsonify(
                    {
                        "ok": True,
                        "error": True,
                        "voices": [],
                        "page": page,
                        "has_more": False,
                        "message": message,
                    }
                )

            if not refresh:
                if cooling:
                    return fallback(failure[1])
                if cached and not cached[1].get("invalidated") and now - cached[0] < ttl:
                    return fallback()
                if cached and request.args.get("wait") != "1":
                    # UI paints stale data first and immediately requests wait=1.
                    return fallback(revalidate=True)

            async def update():
                if version != state["version"]:
                    return None
                try:
                    data = await plugin.client.voices_page(
                        search=search,
                        voice_type=voice_type,
                        page=page,
                        page_size=page_size,
                        token=token,
                    )
                except Exception as exc:
                    logger.warning("音色查询失败 %s", type(exc).__name__)
                    data = {"error": True}
                if version != state["version"]:
                    return None
                if data.get("error"):
                    msg = data.get("message") or "音色查询失败，请稍后手动刷新"
                    failures = state["failures"]
                    if len(failures) >= 60:
                        failures.pop(next(iter(failures)))
                    failures[cache_key] = (time.monotonic() + 15, msg)
                    return {"error": True, "message": msg}
                state["failures"].pop(cache_key, None)
                payload = {
                    "ok": True,
                    "backend": "cloud",
                    "voices_dir": "",
                    "voices": [
                        {
                            "id": v.get("id"),
                            "name": v.get("name", ""),
                            "origin": v.get("origin", ""),
                            "language": v.get("language", ""),
                            "preview_url": v.get("preview_url", ""),
                            "seconds": 0,
                        }
                        for v in data.get("voices", [])
                        if isinstance(v, dict)
                    ],
                    "page": page,
                    "page_size": page_size,
                    "has_more": bool(data.get("has_more")),
                    "next_page_token": data.get("next_page_token", ""),
                    "error": False,
                }
                cache[cache_key] = (time.monotonic(), payload)
                if len(cache) > 60:
                    cache.pop(min(cache, key=lambda k: cache[k][0]))
                return payload

            flights = state["flights"]
            key = (version, cache_key)
            task = flights.get(key)
            if task is None or task.done():
                task = asyncio.create_task(update())
                flights[key] = task

                def release(done):
                    if flights.get(key) is done:
                        flights.pop(key)
                    if not done.cancelled():
                        done.exception()
                task.add_done_callback(release)
            result = await asyncio.shield(task)
            if version != state["version"] or result is None:
                return jsonify({"error": True, "message": "音色库已变更，请刷新"})
            if result.get("error"):
                return fallback(result["message"])
            return jsonify({**result, "current": getattr(plugin,"voice_id","")})
        details = await _run(manager().voice_details)
        details = [
            v for v in details
            if v.get("id") not in plugin._preview_temp_ids
        ]
        folder = await _run(manager().voices_dir)
        return jsonify({
            "ok": True,
            "current": getattr(plugin, "voice_id", ""),
            "voices_dir": str(folder) if folder else "",
            "voices": details,
        })

    async def voice_update():
        """编辑本地音色的描述和固定 metadata（PATCH /v1/voices/<id>）。"""
        if is_cloud():
            return jsonify({"ok": False, "message": "云端音色不支持编辑描述/标签"}), 400
        body = await request.get_json(silent=True) or {}
        voice_id = str(body.get("voice_id") or "").strip()
        if not NAME_RE.match(voice_id):
            return jsonify({"ok": False, "message": "音色 ID 不合法"}), 400
        description = str(body.get("description") or "")
        if len(description.encode("utf-8")) > 4096:
            return jsonify({"ok": False, "message": "描述最多 4096 字节"}), 400
        raw_meta = body.get("metadata")
        if not isinstance(raw_meta, dict):
            raw_meta = {}
        allowed = {
            "gender": {"female", "male", "neutral"},
            "age": {"child", "teen", "young", "adult", "elder"},
            "language": {"zh", "en"},
            "use_case": {"chat", "narration", "character"},
            "tags": None,
        }
        metadata: dict[str, str | None] = {}
        for key, choices in allowed.items():
            if key not in raw_meta:
                continue
            value = str(raw_meta.get(key) or "").strip()
            if len(value.encode("utf-8")) > 1024:
                return jsonify({"ok": False, "message": f"{key} 太长"}), 400
            if value and choices is not None and value not in choices:
                return jsonify({"ok": False, "message": f"{key} 的值不支持"}), 400
            metadata[key] = value or None
        ok, message, _voice = await plugin.client.update_voice(
            voice_id,
            description.strip(),
            metadata,
        )
        if not ok:
            return jsonify({"ok": False, "message": message}), 400
        return jsonify({
            "ok": True,
            "message": "已保存音色描述和标签",
        })

    async def voice_add():
        """克隆新音色：只收 WAV（Breeze 只认 WAV，其它格式会被它拒掉）。"""
        if is_cloud():
            return jsonify({
                "ok": False,
                "message": "云端模式的音色请在 Breeze Blue 控制台创建/克隆，插件不代理上传",
            }), 400
        body = await request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        ref_text = str(body.get("ref_text") or "").strip()
        description = str(body.get("description") or "").strip()
        audio_b64 = str(body.get("audio_b64") or "")

        if not NAME_RE.match(name):
            return jsonify({"ok": False, "message": "名称只能用英文、数字、- 和 _（1~64 位）"}), 400
        if not ref_text:
            return jsonify({"ok": False, "message": "要填「这段音频里说的每一个字」，否则音色会跑偏"}), 400
        if audio_b64.startswith("data:"):
            audio_b64 = audio_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            return jsonify({"ok": False, "message": "音频数据读不出来，换一个文件试试"}), 400
        if not raw:
            return jsonify({"ok": False, "message": "没有收到音频"}), 400
        if len(raw) > MAX_UPLOAD:
            return jsonify({"ok": False, "message": "音频太大（上限 5 MB），剪短一点"}), 400
        if not _is_wav(raw):
            return jsonify({
                "ok": False,
                "message": "目前只支持 WAV。mp3 / m4a / flac 需要先转成 wav（16kHz~48kHz 单声道即可）",
            }), 400

        form = aiohttp.FormData()
        form.add_field("ref_audio", raw, filename=f"{name}.wav", content_type="audio/wav")
        form.add_field("ref_text", ref_text)
        form.add_field("name", name)
        if description:
            form.add_field("description", description)
        design = body.get("source") == "local_design"
        if design:
            language = body.get("language")
            tags = str(body.get("tags") or "").strip()
            if language not in ("zh", "en") or len(tags) > 200 or len(description) > 300:
                return jsonify({"ok": False, "message": "请检查设计音色的语言、描述和标签"}), 400
            metadata = {"language": language}
            if tags:
                metadata["tags"] = tags
            form.add_field("metadata", json.dumps(metadata, ensure_ascii=False))

        try:
            async with local_save_lock, session() as s:
                # 本地服务允许同名覆盖。所有新增入口均需防止覆盖已有音色。
                async with s.get(f"{api_base()}/v1/voices") as existing:
                    voices = await existing.json(content_type=None) if existing.status == 200 else None
                if not isinstance(voices, list):
                    return jsonify({"ok": False, "message": "无法确认音色 ID 是否可用"}), 502
                if any(str(v.get("id")).casefold() == name.casefold() for v in voices):
                    return jsonify({"ok": False, "message": "音色 ID 已存在，请换一个"}), 409
                async with s.post(f"{api_base()}/v1/voices", data=form) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        return jsonify({"ok": False, "message": f"服务拒绝了这段音频：{text[:160]}"}), 400
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            return jsonify({"ok": False, "message": f"本地服务未正确响应，请检查音色库后再试（{type(exc).__name__}）"}), 502

        detail = next((v for v in await _run(manager().voice_details) if v["id"] == name), {})
        return jsonify({
            "ok": True,
            "voice": detail,
            "message": f"音色已保存：{name}（{detail.get('seconds', 0):.2f} 秒）",
        })

    async def voice_preview():
        """试听克隆效果：临时 cached voice，生成后立即删除，不落盘。"""
        if is_cloud():
            return jsonify({"ok": False, "message": "本地克隆预览只在本地模式可用"}), 400
        body = await request.get_json(silent=True) or {}
        ref_text = str(body.get("ref_text") or "").strip()
        verify_text = str(body.get("verify_text") or "").strip()
        if verify_text and (not 2 <= len(verify_text) <= 200 or verify_text == ref_text):
            return jsonify({"ok": False, "message": "请用另一句 2~200 字的台词验证"}), 400
        audio_b64 = str(body.get("audio_b64") or "")
        if not ref_text:
            return jsonify({"ok": False, "message": "要填这段音频里说的每一个字"}), 400
        if audio_b64.startswith("data:"):
            audio_b64 = audio_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            return jsonify({"ok": False, "message": "音频数据读不出来，换一个文件试试"}), 400
        if not raw:
            return jsonify({"ok": False, "message": "没有收到音频"}), 400
        if len(raw) > MAX_UPLOAD:
            return jsonify({"ok": False, "message": "音频太大了（上限 5 MB）"}), 400
        if not _is_wav(raw):
            return jsonify({"ok": False, "message": "目前只支持 WAV"}), 400

        try:
            await asyncio.wait_for(plugin._preview_lock.acquire(), timeout=0.1)
        except asyncio.TimeoutError:
            return jsonify({"ok": False, "message": "上一条预览还在生成中，请稍候"}), 409

        try:
            began = await plugin.begin_synth()
            if not began:
                return jsonify({"ok": False, "message": "本地服务未就绪"}), 503
            plugin.note_activity()
            temp_id: str | None = None
            try:
                form = aiohttp.FormData()
                form.add_field(
                    "ref_audio",
                    raw,
                    filename="preview.wav",
                    content_type="audio/wav",
                )
                form.add_field("ref_text", ref_text)
                async with session() as s:
                    async with s.post(f"{api_base()}/v1/voices", data=form) as resp:
                        text = await resp.text()
                        if resp.status != 200:
                            return jsonify({
                                "ok": False,
                                "message": f"服务拒绝了这段音频：{text[:160]}",
                            }), 400
                        data = await resp.json(content_type=None)
                if not isinstance(data, dict) or not data.get("id"):
                    return jsonify({"ok": False, "message": "服务没有返回临时音色"}), 502
                temp_id = str(data["id"])
                plugin._preview_temp_ids.add(temp_id)
                wav = await plugin.client.synth(
                    verify_text or preview_sentence(ref_text),
                    instructions=None,
                    cfg_scale=1.0,
                    speed_ratio=0,
                    pitch_shift=0,
                    voice=temp_id,
                    pad_ms=80,
                    lead_ms=250,
                    sampling=None,
                    seed=42,
                    volume=1.0,
                )
                if not wav:
                    return jsonify({"ok": False, "message": "预览生成失败，请重试"}), 502
                return jsonify({
                    "ok": True,
                    "audio_b64": plugin.client.to_base64(wav),
                    "mime": "audio/wav",
                })
            finally:
                if temp_id:
                    try:
                        async with session() as s:
                            await s.delete(
                                f"{api_base()}/v1/voices/{quote(temp_id, safe='')}"
                            )
                    except Exception:  # noqa: BLE001
                        pass
                    plugin._preview_temp_ids.discard(temp_id)
                plugin.end_synth()
        finally:
            plugin._preview_lock.release()

    DESIGN_LANGUAGES = {"zh", "en"}
    DESIGN_STYLES = {
        "auto": 3.0,
        "expressive": 2.2,
        "creative": 3.6,
        "strong": 5.0,
    }

    async def local_design_preview():
        """一次生成一条无参考音频的样音，不注册音色，不使用默认声线。"""
        if is_cloud():
            return jsonify({"ok": False, "message": "本地音色设计仅在本地部署模式下可用"}), 400
        body = await request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify({"ok": False, "message": "请求格式有误"}), 400
        description = str(body.get("voice_description") or "").strip()
        parts = parse_speech(str(body.get("text") or ""), backend="local", allow_events=True)
        if not 3 <= len(description) <= 300:
            return jsonify({"ok": False, "message": "音色描述需为 3~300 字"}), 400
        if not parts.display or not 2 <= len(parts.speech) <= 200:
            return jsonify({"ok": False, "message": "请填写 2~200 字的有效试听台词"}), 400
        seed = body.get("seed")
        if seed in (None, "") or body.get("resample") is True:
            seed = fresh_seed()
        if type(seed) is not int or not 0 <= seed <= 2147483647:
            return jsonify({"ok": False, "message": "种子需为 0~2147483647 的整数"}), 400
        cfg = body.get("cfg_scale", 2.5)
        if type(cfg) not in (int, float) or not 1.5 <= cfg <= 10:
            return jsonify({"ok": False, "message": "描述引导强度需为 1.5~10"}), 400
        sampling = {}
        for key, limit in (("temperature", 5), ("top_k", 500), ("top_p", 1), ("repetition_penalty", 3)):
            if key not in body:
                continue
            value = body[key]
            if (type(value) not in (float, int) or not 0 < value <= limit
                    or (key == "top_k" and type(value) is not int)):
                return jsonify({"ok": False, "message": f"采样参数 {key} 超出范围"}), 400
            sampling[key] = value

        try:
            await asyncio.wait_for(plugin._preview_lock.acquire(), timeout=0.1)
        except asyncio.TimeoutError:
            return jsonify({"ok": False, "message": "上一条试听还在生成中，请稍候"}), 409
        began = False
        try:
            began = await plugin.begin_synth()
            if not began:
                return jsonify({"ok": False, "message": "本地服务未就绪，请先启动服务"}), 503
            plugin.note_activity()
            # None 会回退到 client.voice，空字符串才会省略请求中的 voice。
            wav = await plugin.client.synth(
                parts.speech, instructions=description, voice="", cfg_scale=cfg,
                seed=seed, sampling=sampling, volume=1.0, lead_ms=0, pad_ms=0,
            )
            if not wav or not _is_wav(wav) or len(wav) > MAX_UPLOAD:
                return jsonify({"ok": False, "message": "未获得有效的 WAV，请检查服务或缩短台词"}), 502
            return jsonify({
                "ok": True, "audio_b64": plugin.client.to_base64(wav), "mime": "audio/wav",
                "seed": seed, "ref_text": parts.speech, "message": "试听已生成",
            })
        finally:
            plugin._preview_lock.release()
            if began:
                plugin.end_synth()

    async def cloud_design_preview():
        """官方文字描述音色设计预览：只试听，不保存。"""
        if not is_cloud():
            return jsonify({"ok": False, "message": "只有云端模式可以使用官方音色设计"}), 400
        if not live_cloud_key():
            return jsonify({"ok": False, "message": "请先配置并保存 Breeze Blue API Key"}), 400
        body = await request.get_json(silent=True) or {}
        voice_description = str(body.get("voice_description") or "").strip()
        text = str(body.get("text") or "").strip()
        language_code = str(body.get("language_code") or "zh").strip().lower()
        style = str(body.get("style") or "auto").strip().lower()
        if not (3 <= len(voice_description) <= 500):
            return jsonify({"ok": False, "message": "音色描述需在 3~500 个字符之间"}), 400
        if not (3 <= len(text) <= 500):
            return jsonify({"ok": False, "message": "试听台词需在 3~500 个字符之间"}), 400
        if language_code not in DESIGN_LANGUAGES:
            return jsonify({"ok": False, "message": "音色设计仅支持中文和英文"}), 400
        if style not in DESIGN_STYLES:
            return jsonify({"ok": False, "message": "音色设计风格无效"}), 400
        raw_guidance = body.get("guidance_scale")
        try:
            guidance = float(raw_guidance) if raw_guidance not in (None, "") else DESIGN_STYLES[style]
        except (TypeError, ValueError):
            guidance = DESIGN_STYLES[style]
        guidance = max(1.5, min(10.0, guidance))
        try:
            preview_count = int(body.get("preview_count", 3))
        except (TypeError, ValueError):
            preview_count = 3
        preview_count = max(1, min(3, preview_count))

        try:
            await asyncio.wait_for(cloud_design_lock.acquire(), timeout=0.1)
        except asyncio.TimeoutError:
            return jsonify({"ok": False, "message": "上一条音色设计预览还在生成中，请稍候"}), 409
        try:
            previews = await plugin.client.create_design_preview(
                voice_description=voice_description,
                text=text,
                language_code=language_code,
                guidance_scale=guidance,
                preview_count=preview_count,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{tag()} 官方音色设计预览失败：{type(exc).__name__}: {exc}")
            return jsonify({"ok": False, "message": f"官方音色设计预览失败：{exc}"}), 502
        finally:
            cloud_design_lock.release()
        return jsonify({
            "ok": True,
            "previews": previews,
            "message": f"已生成 {len(previews)} 条候选音色，点击卡片试听对比后可保存",
        })

    async def design_optimize_prompt():
        """调用当前聊天模型润色音色描述，不消耗语音额度。"""
        body = await request.get_json(silent=True) or {}
        description = str(body.get("description") or "").strip()
        language_code = str(body.get("language_code") or "zh").strip().lower()
        if language_code not in DESIGN_LANGUAGES:
            return jsonify({"ok": False, "message": "音色设计仅支持中文和英文"}), 400
        if not description or len(description) > 300:
            return jsonify({"ok": False, "message": "请先输入简短的音色关键词或描述"}), 400
        provider_id = await _resolve_provider_id(plugin, None, allow_headless=True)
        if not provider_id:
            return jsonify({"ok": False, "message": "当前未检测到可用的聊天模型，无法自动润色描述"}), 400
        system_prompt = (
            "你是一位专业的 TTS 音色设计师。请在不改变用户核心意图的前提下，"
            "将用户输入的简短音色想法润色扩写为一段 35~100 字的中文纯文本音色描述，"
            "涵盖性别、年龄感、音色冷暖质感、语速节奏与情绪基调。"
            "严禁输出引号、Markdown、标题、解释说明或具体的朗读台词，只输出最终的一段描述文字。"
        )
        if language_code == "en":
            system_prompt = (
                "Rewrite the user's voice idea in English for a TTS voice designer. "
                "Preserve their intent and describe age, timbre, delivery and pace. "
                "Return only the description, under 250 characters. No sample dialogue."
            )
        prompt = f"语言：{language_code}\n用户关键词或描述：{description}"
        try:
            response = await asyncio.wait_for(
                plugin.context.llm_generate(
                    chat_provider_id=provider_id,
                    system_prompt=system_prompt,
                    prompt=prompt,
                ),
                timeout=10.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{tag()} 音色描述润色失败：{type(exc).__name__}")
            return jsonify({"ok": False, "message": "描述润色失败，请稍后重试或手动填写"}), 502
        text = str(getattr(response, "completion_text", "") or "")
        text = clean_design_description(text)
        if len(text) < 3:
            return jsonify({"ok": False, "message": "模型没有返回有效的音色描述，请手动填写"}), 502
        return jsonify({"ok": True, "description": text, "message": "描述已优化"})

    async def cloud_clone_preview():
        """官方参考录音克隆预览：生成临时音色，不保存。"""
        if not is_cloud():
            return jsonify({"ok": False, "message": "只有云端模式可以使用官方克隆预览"}), 400
        body = await request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        language_code = str(body.get("language_code") or "zh").strip().lower()
        audio_b64 = str(body.get("audio_b64") or "")
        remove_noise = bool(body.get("remove_noise", False))
        if not name or len(name) > 80:
            return jsonify({"ok": False, "message": "音色名称需要 1~80 个字符"}), 400
        if language_code not in DESIGN_LANGUAGES:
            return jsonify({"ok": False, "message": "参考音频请选择中文或英文"}), 400
        if audio_b64.startswith("data:"):
            audio_b64 = audio_b64.split(",", 1)[-1]
        try:
            raw = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            return jsonify({"ok": False, "message": "音频数据读不出来，换一个 WAV 试试"}), 400
        if not raw:
            return jsonify({"ok": False, "message": "没有收到参考音频"}), 400
        if len(raw) > 5 * 1024 * 1024:
            return jsonify({"ok": False, "message": "官方克隆参考音频上限约 5 MB，请剪短"}), 400
        if not _is_wav(raw):
            return jsonify({"ok": False, "message": "官方克隆目前只接受 WAV"}), 400
        try:
            data = await plugin.client.create_clone_preview(
                name=name,
                language_code=language_code,
                audio_bytes=raw,
                remove_noise=remove_noise,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{tag()} 官方克隆预览失败：{type(exc).__name__}: {exc}")
            return jsonify({"ok": False, "message": f"官方克隆预览失败：{exc}"}), 502
        return jsonify({"ok": True, **data})

    async def cloud_preview_audio():
        if not is_cloud():
            return jsonify({"ok": False, "message": "请切换为云端模式"}), 400
        body = await request.get_json(silent=True) or {}
        preview_id = str(body.get("preview_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}",preview_id):
            return jsonify({"ok": False, "message": "预览 ID 格式无效"}), 400
        data = await plugin.client.preview_audio(preview_id)
        return jsonify({"ok": bool(data.get("audio_b64")), **data})

    async def cloud_clone_save():
        """把试听满意的官方临时音色保存到账号。"""
        if not is_cloud():
            return jsonify({"ok": False, "message": "只有云端模式可以保存官方音色"}), 400
        body = await request.get_json(silent=True) or {}
        preview_id = str(body.get("preview_id") or "").strip()
        name = str(body.get("name") or "").strip()
        language_code = str(body.get("language_code") or "zh").strip().lower()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", preview_id):
            return jsonify({"ok": False, "message": "预览 ID 格式无效"}), 400
        if not name or len(name) > 80:
            return jsonify({"ok": False, "message": "音色名称需要 1~80 个字符"}), 400
        if language_code not in DESIGN_LANGUAGES:
            return jsonify({"ok": False, "message": "语言代码只支持 zh / en"}), 400
        try:
            voice_id = await plugin.client.save_voice_preview(
                preview_id=preview_id,
                name=name,
                language_code=language_code,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{tag()} 保存官方音色失败：{type(exc).__name__}: {exc}")
            message = str(exc)
            if "临时预览已过期" in message:
                return jsonify({"ok": False, "expired": True, "message": message}), 400
            return jsonify({"ok": False, "message": f"保存官方音色失败：{message}"}), 502
        invalidate_library()
        return jsonify({
            "ok": True,
            "voice_id": voice_id,
            "message": f"已保存到官方账号：{name}",
        })

    async def voice_delete():
        if is_cloud():
            return jsonify({
                "ok": False,
                "message": "云端模式的音色请在 Breeze Blue 控制台删除",
            }), 400
        body = await request.get_json(silent=True) or {}
        vid = str(body.get("id") or "").strip()
        if not NAME_RE.match(vid):
            return jsonify({"ok": False, "message": "音色名不合法"}), 400
        if vid == getattr(plugin, "voice_id", ""):
            return jsonify({
                "ok": False,
                "message": f"{vid} 正在使用中，先在「当前音色」里换一个再删",
            }), 400

        mem_note = ""
        try:
            async with session() as s:
                async with s.delete(f"{api_base()}/v1/voices/{vid}") as resp:
                    if resp.status not in (200, 404):
                        mem_note = f"（服务返回 {resp.status}）"
        except aiohttp.ClientError as exc:
            return jsonify({"ok": False, "message": f"连不上本地服务：{type(exc).__name__}"}), 500

        removed, note = await _run(manager().remove_voice_file, vid)
        return jsonify({
            "ok": True,
            "file_removed": removed,
            "message": f"已移除 {vid}{mem_note}；" + ("文件也删掉了" if removed else f"文件未删（{note}）"),
        })

    # ------------------------------------------------------------- 试听
    async def event_catalog():
        return jsonify({"groups": {g: _category(g) for g in _GROUPS}, "tags": LOCAL_EVENTS})

    async def history():
        body = await request.get_json(silent=True)
        owner = scope(plugin)
        if not isinstance(body, dict) or not owner or body.get("scope") != owner:
            return jsonify({"ok": False, "message": "服务或账号已变更，请刷新页面"})
        action = body.get("action")
        if action not in ("save", "list", "delete", "clear", "audio", "mark", "attach"):
            return jsonify({"ok": False, "message": "历史操作无效"})
        try:
            result = await asyncio.to_thread(operate, plugin.data_dir, owner, action, body)
            return jsonify(result)
        except (ValueError, TypeError, AttributeError, KeyError, OSError, OverflowError):
            return jsonify({"ok": False, "message": "临时历史读写失败，请检查音频和存储空间"})

    async def preview():
        body = await request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "message": "先写点要读的内容"}), 400
        if "\x00" in text or len(text) > 256:
            return jsonify({"ok": False, "message": "含标签的文本最多 256 字"}), 400
        plain, manual = event_layout(parse_speech(text, backend="local", allow_events=True).speech)
        if len(manual) > 6:
            return jsonify({"ok": False, "message": "最多插入 6 个声音事件"}), 400
        parts = parse_speech(text, backend=plugin.backend_name, allow_events=True)
        text = parts.speech
        if not text or not parts.display.strip():
            return jsonify({"ok": False, "message": "文本里只有声音标签，没有可朗读内容"}), 400
        if len(plain.strip()) > 60:
            return jsonify({"ok": False, "message": "试听文本最多 60 字，请缩短后重试"}), 400
        voice_id = str(body.get("voice_id") or "").strip() or None
        try:
            speed_mult = float(body.get("speed") or 1.0)
            pitch = int(body.get("pitch") or 0)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "message": "语速要是 0.5~2.0 的数字，音高要是整数"}), 400
        speed_mult = max(0.5, min(2.0, speed_mult))
        speed = round((speed_mult - 1.0) * 100)
        pitch = max(-12, min(12, pitch))

        # 语气：自定义指令优先，其次是页面选的风格预设（含自动生成语气指令），都没有才用插件当前设置
        custom = str(body.get("custom_instruction") or "").strip()
        preset = str(body.get("style_preset") or "").strip()
        report = {"source": "自定义" if custom else "文本指令" if parts.style and preset in ("", "auto")
                  else "自动不可用，使用默认设置" if preset == "auto" else "风格预设" if preset else "插件设置"}
        has_ev = parts.has_events
        if custom:
            instruction = custom
        elif preset == "auto":
            if parts.style:
                instruction = parts.style
            else:
                source_text = text
                text, instruction = await resolve_delivery(
                    plugin,
                    None,
                    text,
                    allow_headless=True,
                    force_auto=True, report=report,
                )
                if (
                    text != source_text
                    and hasattr(plugin, "_has_orphan_tag")
                    and plugin._has_orphan_tag(text)
                ):
                    text = source_text
                    report["note"] = "已跳过孤立事件"
                has_ev = has_speech_events(text)
        elif preset:
            instruction = plugin.style_instruction(preset)
        elif parts.style:
            instruction = parts.style
        else:
            instruction = plugin.custom_instruction or plugin.preset_instruction()
        cfg = plugin.cfg_for(instruction, has_ev)
        seed_override = fresh_seed() if body.get("resample") else None
        try:
            # 统一走 synthesize()，试听也会登记 TTS 任务。
            audio_b64 = await plugin.synthesize(
                None,
                text,
                instruction,
                voice_id=voice_id,
                speed_ratio=speed,
                pitch_shift=pitch,
                cfg_scale=cfg,
                cfg_fallback=True,
                seed_override=seed_override,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"{tag()} 试听合成异常：{exc}")
            audio_b64 = None
        if not audio_b64:
            return jsonify({"ok": False, "message": "合成失败：服务没返回音频（看服务是否在线）"}), 500
        return jsonify({
            "ok": True,
            "audio_b64": audio_b64,
            "reading": {**report, "text": text, "tone": instruction,
                        "events": event_layout(text)[1] if plugin.backend_name == "local" else [],
                        "manual": bool(manual), "local": plugin.backend_name == "local"},
            "bytes": len(base64.b64decode(audio_b64)),
        })

    async def open_external():
        """在系统浏览器打开官方页面（iframe 内 target=_blank 常被沙箱拦截）。"""
        body = await request.get_json(silent=True) or {}
        url = str(body.get("url") or "").strip()
        allowed = {
            "https://breezeblue.ai/zh/voice-library",
            "https://breezeblue.ai/zh/app/voice-clone",
            "https://breezeblue.ai/zh/app/developer/api-keys",
            "https://breezeblue.ai/zh/app/voice-library",
            "https://breezeblue.ai/zh/app/voice-library?scope=my-voices",
        }
        if url not in allowed:
            return jsonify({"ok": False, "message": "不支持的跳转地址"}), 400
        try:
            await _run(webbrowser.open, url)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "message": f"打开失败：{type(exc).__name__}"}), 500
        return jsonify({"ok": True, "message": f"已在默认浏览器打开：{url}"})

    # ------------------------------------------------------------- 打开模型界面
    async def open_webui():
        """用默认浏览器打开 Breeze 自带的 WebUI（页面里 window.open 常被挡）。"""
        if is_cloud():
            return jsonify({
                "ok": False,
                "message": "云端模式没有本地 WebUI；请在 Breeze Blue 控制台管理音色",
            }), 400
        st = await _run(manager().status)
        url = st.get("webui") or st.get("api") or ""
        if not url:
            return jsonify({"ok": False, "message": "还没解析出服务地址，先启动服务"}), 400
        if not st.get("healthy"):
            return jsonify({"ok": False, "message": "服务没在线，先点「启动服务」"}), 400
        try:
            await _run(webbrowser.open, url)
        except Exception as exc:  # noqa: BLE001
            return jsonify({"ok": False, "message": f"打开失败：{type(exc).__name__}"}), 500
        return jsonify({"ok": True, "message": f"已在默认浏览器打开：{url}"})

    add("status", status, ["GET"], "本地服务状态")
    add("cloud_api_key", cloud_api_key, ["POST"], "保存云端 API Key")
    add("open_external", open_external, ["POST"], "打开官方音色页面")
    add("open_webui", open_webui, ["POST"], "用默认浏览器打开模型界面")
    add("start", start, ["POST"], "启动本地服务")
    add("stop", stop, ["POST"], "停止本地服务")
    add("restart", restart, ["POST"], "重启本地服务")
    add("voice", voice, ["POST"], "切换音色")
    add("voices", voices, ["GET"], "音色库明细")
    add("voice_add", voice_add, ["POST"], "克隆音色（WAV）")
    add("voice_preview", voice_preview, ["POST"], "试听克隆效果")
    add("voice_update", voice_update, ["POST"], "编辑音色描述和标签")
    add("cloud_clone_preview", cloud_clone_preview, ["POST"], "官方克隆预览")
    add("cloud_clone_save", cloud_clone_save, ["POST"], "保存官方克隆音色")
    add("local_design_preview", local_design_preview, ["POST"], "本地音色设计预览")
    add("cloud_preview_audio", cloud_preview_audio, ["POST"], "仅获取已有云端试听音频")
    add("cloud_design_preview", cloud_design_preview, ["POST"], "官方音色设计预览")
    add("design_optimize_prompt", design_optimize_prompt, ["POST"], "润色音色描述")
    add("voice_delete", voice_delete, ["POST"], "移除音色")
    add("event_catalog", event_catalog, ["GET"], "声音事件表")
    add("history", history, ["POST"], "临时历史")
    add("preview", preview, ["POST"], "试听合成")
