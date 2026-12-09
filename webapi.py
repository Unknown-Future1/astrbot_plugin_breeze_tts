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
import base64
import binascii
import os
import re
import time
import webbrowser
from pathlib import Path

import aiohttp
from quart import jsonify, request

from astrbot.api import logger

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

    cloud_voice_state = {"cache": {}, "fail_until": 0.0}

    async def status():
        if is_cloud():
            healthy = await plugin.client.health(timeout=3.0)
            payload = {
                "backend": "cloud",
                "service_running": False,
                "healthy": bool(healthy),
                "api": getattr(plugin, "cloud_base_url", ""),
                "api_key_configured": bool(getattr(plugin, "cloud_api_key", "")),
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
        payload["config"] = {"voice_id": getattr(plugin, "voice_id", "")}
        # 试听区要用的风格预设；文案与设置页保持一致
        payload["presets"] = [
            {"id": "normal", "label": "自然"},
            {"id": "gentle", "label": "温柔（稍慢、偏轻）"},
            {"id": "whisper", "label": "耳语（极慢、很小声）"},
        ]
        payload["downloads_dir"] = _downloads_dir()
        payload["defaults"] = {
            "style_preset": getattr(plugin, "style_preset", "normal"),
            "custom_instruction": getattr(plugin, "custom_instruction", ""),
        }
        jobs = getattr(plugin, "synth_jobs", None)
        payload["synth_jobs"] = jobs.recent(5) if jobs else []
        return jsonify(payload)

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
            healthy = await plugin.client.health(timeout=3.0)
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
            cloud_voice_state["cache"].clear()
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
            now = time.monotonic()
            state = cloud_voice_state
            cached = state["cache"].get(cache_key)
            if not refresh:
                if cached and now - cached[0] < 10:
                    return jsonify(cached[1])
                if now < state["fail_until"]:
                    if cached:
                        payload = dict(cached[1])
                        payload["cached"] = True
                        return jsonify(payload)
                    return jsonify({
                        "ok": True,
                        "backend": "cloud",
                        "current": getattr(plugin, "voice_id", ""),
                        "voices": [],
                        "page": page,
                        "has_more": False,
                        "next_page_token": "",
                        "page_size": page_size,
                        "error": True,
                    })
            data = await plugin.client.voices_page(
                search=search,
                voice_type=voice_type,
                page=page,
                page_size=page_size,
                token=token,
            )
            if data.get("error"):
                state["fail_until"] = now + 15
                if cached and not refresh:
                    payload = dict(cached[1])
                    payload["cached"] = True
                    return jsonify(payload)
                return jsonify({
                    "ok": True,
                    "backend": "cloud",
                    "current": getattr(plugin, "voice_id", ""),
                    "voices": [],
                    "page": page,
                    "has_more": False,
                    "next_page_token": "",
                    "page_size": page_size,
                    "error": True,
                })
            items = data.get("voices", [])
            payload = {
                "ok": True,
                "backend": "cloud",
                "current": getattr(plugin, "voice_id", ""),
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
                    for v in items if isinstance(v, dict)
                ],
                "page": data.get("page", page),
                "has_more": bool(data.get("has_more")),
                "next_page_token": data.get("next_page_token", ""),
                "page_size": page_size,
                "error": False,
            }
            state["cache"][cache_key] = (now, payload)
            if len(state["cache"]) > 60:
                oldest = sorted(state["cache"].items(), key=lambda item: item[1][0])[:20]
                for key, _ in oldest:
                    state["cache"].pop(key, None)
            return jsonify(payload)
        details = await _run(manager().voice_details)
        folder = await _run(manager().voices_dir)
        return jsonify({
            "ok": True,
            "current": getattr(plugin, "voice_id", ""),
            "voices_dir": str(folder) if folder else "",
            "voices": details,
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

        try:
            async with session() as s:
                async with s.post(f"{api_base()}/v1/voices", data=form) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        return jsonify({"ok": False, "message": f"服务拒绝了这段音频：{text[:160]}"}), 400
        except aiohttp.ClientError as exc:
            return jsonify({"ok": False, "message": f"连不上本地服务：{type(exc).__name__}"}), 500

        detail = next((v for v in await _run(manager().voice_details) if v["id"] == name), {})
        return jsonify({
            "ok": True,
            "voice": detail,
            "message": f"音色已保存：{name}（{detail.get('seconds', 0):.2f} 秒）",
        })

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
        if len(language_code) != 2 or not language_code.isascii():
            return jsonify({"ok": False, "message": "语言代码需要两位字母"}), 400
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

    async def cloud_clone_save():
        """把试听满意的官方临时音色保存到账号。"""
        if not is_cloud():
            return jsonify({"ok": False, "message": "只有云端模式可以保存官方音色"}), 400
        body = await request.get_json(silent=True) or {}
        preview_id = str(body.get("preview_id") or "").strip()
        name = str(body.get("name") or "").strip()
        language_code = str(body.get("language_code") or "zh").strip().lower()
        if not preview_id or not name:
            return jsonify({"ok": False, "message": "预览 ID 或音色名称为空"}), 400
        try:
            voice_id = await plugin.client.save_voice_preview(
                preview_id=preview_id,
                name=name,
                language_code=language_code,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"{tag()} 保存官方音色失败：{type(exc).__name__}: {exc}")
            return jsonify({"ok": False, "message": f"保存官方音色失败：{exc}"}), 502
        cloud_voice_state["cache"].clear()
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
    async def preview():
        body = await request.get_json(silent=True) or {}
        text = str(body.get("text") or "").strip()
        if not text:
            return jsonify({"ok": False, "message": "先写点要读的内容"}), 400
        if len(text) > 60:
            text = text[:60]
        voice_id = str(body.get("voice_id") or "").strip() or None
        try:
            speed_mult = float(body.get("speed") or 1.0)
            pitch = int(body.get("pitch") or 0)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "message": "语速要是 0.5~2.0 的数字，音高要是整数"}), 400
        speed_mult = max(0.5, min(2.0, speed_mult))
        speed = round((speed_mult - 1.0) * 100)
        pitch = max(-12, min(12, pitch))

        # 语气：自定义指令优先，其次是页面选的风格预设，都没有才用插件当前设置
        custom = str(body.get("custom_instruction") or "").strip()
        preset = str(body.get("style_preset") or "").strip()
        if custom:
            instruction = custom
        elif preset:
            instruction = plugin.style_instruction(preset)
        else:
            instruction = plugin.custom_instruction or plugin.preset_instruction()
        cfg = plugin.cfg_scale if instruction else 1.0
        async def do_synth(cfg_value: float) -> bytes | None:
            try:
                return await plugin.client.synth(
                    text,
                    instructions=instruction or None,
                    speed_ratio=speed,
                    cfg_scale=cfg_value,
                    pitch_shift=pitch,
                    voice=voice_id,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"{tag()} 试听合成异常：{exc}")
                return None

        if not await plugin.begin_synth():
            return jsonify({"ok": False, "message": "服务未就绪，试听暂不可用"}), 503
        try:
            wav = await do_synth(cfg)
            if not wav and cfg > 1.0:
                # 带引导的请求在显卡繁忙时可能超时；退回不带引导再试一次
                logger.debug(f"{tag()} 试听超时/失败，改用不带引导的快速模式重试")
                wav = await do_synth(1.0)
            if not wav:
                return jsonify({"ok": False, "message": "合成失败：服务没返回音频（看服务是否在线）"}), 500
            return jsonify({
                "ok": True,
                "audio_b64": plugin.client.to_base64(wav),
                "bytes": len(wav),
            })
        finally:
            plugin.end_synth()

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
    add("open_external", open_external, ["POST"], "打开官方音色页面")
    add("open_webui", open_webui, ["POST"], "用默认浏览器打开模型界面")
    add("start", start, ["POST"], "启动本地服务")
    add("stop", stop, ["POST"], "停止本地服务")
    add("restart", restart, ["POST"], "重启本地服务")
    add("voice", voice, ["POST"], "切换音色")
    add("voices", voices, ["GET"], "音色库明细")
    add("voice_add", voice_add, ["POST"], "克隆音色（WAV）")
    add("cloud_clone_preview", cloud_clone_preview, ["POST"], "官方克隆预览")
    add("cloud_clone_save", cloud_clone_save, ["POST"], "保存官方克隆音色")
    add("voice_delete", voice_delete, ["POST"], "移除音色")
    add("preview", preview, ["POST"], "试听合成")
