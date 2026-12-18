"""Short-lived service page audio. All disk operations run off the event loop."""

import asyncio
import base64
import hashlib
import json
import math
import struct
import os
from pathlib import Path
import re
import threading
import time
import uuid

from astrbot.api import logger

_LOCK = threading.Lock()
MAX_BYTES = 50 * 1024 * 1024
TTL = 43200


def scope(plugin):
    if getattr(plugin, "backend_name", "local") == "local":
        return "local"
    key = getattr(plugin, "cloud_api_key", "")
    if not key:
        return ""
    return hashlib.sha256(
        (getattr(plugin, "cloud_base_url", "") + "\n" + key).encode()
    ).hexdigest()


def _items(items):
    if not isinstance(items, list) or not 1 <= len(items) <= 3:
        raise ValueError("候选数量无效")
    result = []
    for item in items:
        entry = {
            k: item[k]
            for k in (
                "lang",
                "language",
                "style",
                "seed",
                "baseSeed",
                "ref_text",
                "locked",
                "preview_id",
                "saved",
                "expired",
                "trait",
                "seconds",
                "peaks",
                "mode",
            )
            if k in item
        }
        for k, v in entry.items():
            if k == "peaks":
                if (
                    not isinstance(v, list)
                    or len(v) > 512
                    or not all(type(n) in (int, float) for n in v)
                ):
                    raise ValueError("波形数据无效")
            elif type(v) not in (str, int, float, bool, type(None)):
                raise ValueError("数据格式无效")
        if "preview_id" in entry and not re.fullmatch(
            r"[A-Za-z0-9_-]{1,200}", str(entry["preview_id"])
        ):
            raise ValueError("无效预览")
        entry["params"] = {
            k: v
            for k, v in item.get("params", {}).items()
            if k
            in (
                "voice_description",
                "text",
                "cfg_scale",
                "temperature",
                "top_k",
                "top_p",
                "repetition_penalty",
            )
            and type(v) in (int, float, str)
        }
        result.append(entry)
    return result


def _audio(encoded):
    """Reject broken WAVs without requiring the waveform renderer's PCM16 format."""
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError:
        return None
    if not 44 < len(data) <= MAX_BYTES or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    end = int.from_bytes(data[4:8], "little") + 8
    if not 44 < end <= len(data):
        return None
    if data[12:16] != b"fmt ":
        return data if data[12:16] in (b"LIST", b"JUNK", b"bext") else None
    size, fmt, channels, rate, _, align, bits = struct.unpack_from("<IHHIIHH", data, 16)
    if not rate or not channels or not align or not 16 <= size <= end - 20:
        return None
    if size == 16 and data[36:40] != b"data":
        return data if data[36:40] in (b"LIST", b"JUNK", b"fact", b"bext", b"cue ") else None
    if size == 16:
        length = int.from_bytes(data[40:44], "little")
        if not length or length + 44 > end:
            return None
        if fmt == 1 and (not bits or align != channels * ((bits + 7) // 8) or length % align):
            return None
    return data


def _valid_row(row):
    try:
        return (
            isinstance(row["owner"], str)
            and isinstance(row["id"], str)
            and row["kind"] in ("preview", "clone", "design")
            and isinstance(row["meta"], dict)
            and math.isfinite(row["time"])
            and isinstance(row["items"], list)
            and 1 <= len(row["items"]) <= 3
            and all(
                isinstance(it, dict)
                and ("file" not in it or re.fullmatch("[a-f0-9]{64}", it["file"]))
                for it in row["items"]
            )
        )
    except (KeyError, TypeError, OverflowError):
        return False


def _hashes(row):
    return {it["file"] for it in row["items"] if it.get("file")}


def operate(directory, owner, action, body):
    if not directory or not owner:
        return {"ok": False, "message": "历史目录或云端账号暂不可用"}
    folder = Path(directory) / "history-v1"
    index = folder / "index.json"
    with _LOCK:
        folder.mkdir(parents=True, exist_ok=True)

        def write(path, data):
            temp = path.with_suffix(".tmp")
            try:
                temp.write_bytes(data)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)

        now = time.time()
        try:
            original = json.loads(index.read_text("utf8")) if index.exists() else []
            if not isinstance(original, list):
                raise ValueError()
        except ValueError:
            logger.warning("临时历史索引无法读取，保留原文件")
            return {"ok": False, "message": "历史索引无法读取", "count": 0, "rows": []}
        # Preserve unreadable rows and their files; only expire known records.
        valid, skipped = [], []
        for row in original:
            (valid if _valid_row(row) else skipped).append(row)
        rows = [r for r in valid if now - r["time"] < TTL]

        def cached(key):
            if not key:
                return None
            path = folder / (key + ".wav")
            try:
                if path.stat().st_size > MAX_BYTES:
                    return None
                data = path.read_bytes()
            except OSError:
                return None
            return data if hashlib.sha256(owner.encode() + data).hexdigest() == key else None

        def select():
            return next(
                (r for r in rows if r["owner"] == owner and r["id"] == body.get("id")),
                None,
            )

        target = select()
        response = {"ok": True}
        if action == "attach":
            # A manual fetch only fills missing audio. Keep the original age and order.
            matches = [
                it
                for r in rows
                if r["owner"] == owner and r["kind"] == "design"
                for it in r["items"]
                if it.get("preview_id")
                and it["preview_id"] == body.get("preview_id")
                and cached(it.get("file")) is None
            ]
            if matches:
                data = _audio(body.get("audio_b64"))
                if not data:
                    raise ValueError()
                digest = hashlib.sha256(owner.encode() + data).hexdigest()
                write(folder / (digest + ".wav"), data)
                stats = _items([body])[0]
                for it in matches:
                    it["file"] = digest
                    for key in ("seconds", "peaks"):
                        it.pop(key, None)
                        if key in stats:
                            it[key] = stats[key]
        elif action == "save":
            items = _items(body["items"])
            kind = body["kind"]
            if kind not in ("preview", "clone", "design"):
                raise ValueError()
            meta = {
                k: v
                for k, v in body.get("meta", {}).items()
                if k
                in (
                    "text",
                    "voice_id",
                    "speed",
                    "pitch",
                    "custom_instruction",
                    "style_preset",
                    "name",
                    "selected",
                    "description",
                    "language",
                    "style",
                    "mode",
                    "seed",
                )
                and type(v) in (int, float, str)
            }
            if len(json.dumps([items, meta], allow_nan=False)) > 65536:
                raise ValueError()
            files = {}
            accepted = []
            selected = meta.get("selected")
            for i, (src, item) in enumerate(zip(body["items"], items)):
                data = _audio(src.get("audio_b64"))
                if not data and not item.get("preview_id"):
                    continue
                if i == selected:
                    meta["selected"] = len(accepted)
                accepted.append(item)
                if not data:
                    item.pop("peaks", None)
                    item.pop("seconds", None)
                    continue
                digest = hashlib.sha256(owner.encode() + data).hexdigest()
                files[digest] = data
                item["file"] = digest
            items = accepted
            if not items:
                return {"ok": False, "message": "没有可缓存的有效音频"}
            if sum(map(len, files.values())) > MAX_BYTES:
                raise ValueError()
            for digest, data in files.items():
                path = folder / (digest + ".wav")
                if cached(digest) is None:
                    write(path, data)
            key = uuid.uuid4().hex
            rows.insert(
                0,
                dict(id=key, owner=owner, kind=kind, time=now, items=items, meta=meta),
            )
            response["id"] = key
        elif action == "clear":
            rows = [r for r in rows if r["owner"] != owner]
        elif action == "delete" and target:
            rows.remove(target)
        elif action == "audio":
            if not target:
                return {"ok": False, "message": "记录已过期或已删除"}
            i = int(body["index"])
            if not 0 <= i < len(target["items"]):
                raise ValueError()
            key = target["items"][i].get("file")
            if not key:
                return {"ok": False, "message": "未缓存该音频"}
            data = cached(key)
            if data is None:
                return {"ok": False, "message": "缓存音频损坏或缺失"}
            response["audio_b64"] = base64.b64encode(data).decode()
        elif action == "mark":
            for r in rows:
                if r["owner"] != owner:
                    continue
                for it in r["items"]:
                    if it.get("preview_id") and it["preview_id"] == body.get(
                        "preview_id"
                    ):
                        it["expired" if body.get("expired") else "saved"] = True
        counts = {}
        used = set()
        size = 0
        kept = []
        for r in rows:
            group = r["owner"]
            if counts.get(group, 0) >= 10:
                continue
            extra = _hashes(r) - used
            paths = [folder / (h + ".wav") for h in extra]
            size += sum(path.stat().st_size for path in paths if path.is_file())
            if size > MAX_BYTES:
                break
            used.update(extra)
            kept.append(r)
            counts[group] = counts.get(group, 0) + 1
        if action in ("save", "mark", "attach") or valid != kept:
            write(index, json.dumps(kept + skipped, ensure_ascii=False).encode())
        if not skipped:
            for path in folder.glob("*.wav"):
                if re.fullmatch("[a-f0-9]{64}", path.stem) and path.stem not in used:
                    path.unlink(missing_ok=True)
        response["count"] = counts.get(owner, 0)
        if action == "list":
            response["rows"] = [
                dict(
                    id=r["id"],
                    kind=r["kind"],
                    time=r["time"],
                    meta=r["meta"],
                    items=[
                        {
                            **{k: v for k, v in it.items() if k != "file"},
                            "available": "file" in it and (folder / (it["file"] + ".wav")).is_file(),
                        }
                        for it in r["items"]
                    ],
                )
                for r in kept
                if r["owner"] == owner
            ]
        return response


async def cleanup_loop(directory):
    while True:
        try:
            await asyncio.to_thread(operate, directory, "local", "clean", {})
        except Exception:
            logger.warning("临时历史清理失败")
        await asyncio.sleep(3600)
