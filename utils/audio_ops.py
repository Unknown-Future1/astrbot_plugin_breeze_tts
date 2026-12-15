"""
音频后处理：语速（时间伸缩）与音调（变调不变速）。

实现原理（纯 numpy，不依赖任何外部程序）：
    语速 —— WSOLA（Waveform Similarity Overlap-Add，波形相似叠加）：
        按固定分析步长取帧，在允许的偏移范围内找与上一帧最相似的片段，
        再用汉宁窗做重叠相加，从而在「不改变音调」的前提下伸缩时间轴。

    音调 —— 重采样改频率，再用 WSOLA 把时长拉回来（变调不变速）。

对外接口：
    process(wav_bytes, speed_ratio, pitch_shift) -> wav_bytes | None
"""

from __future__ import annotations

import struct
from functools import lru_cache

from astrbot.api import logger

# ----------------------------------------------------------------- 可选依赖
try:
    import numpy as np
    _HAS_NUMPY = True
except Exception:  # noqa: BLE001
    np = None  # type: ignore[assignment]
    _HAS_NUMPY = False


# ----------------------------------------------------------------- 参数常量
WSOLA_FRAME = 1024   # 分析帧长（采样点），约 42 ms @ 24 kHz
WSOLA_TOLERANCE = 256  # 相似度搜索半径（互补搜索范围）
WSOLA_STEP = 8       # 搜索步长：越小越准、越慢


# ================================================================ WAV 读写

def _parse_wav(data: bytes) -> tuple[list, int]:
    """
    解析 WAV 字节流，返回 (采样列表, 采样率)。

    只做插件真正会遇到的情况：PCM 16bit，以及 8/24/32bit 的兜底转换。
    按 RIFF chunk 逐个跳过，直到找到 fmt / data。
    """
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("不是合法的 WAV 数据（缺少 RIFF/WAVE 头）")

    pos = 12
    fmt = None
    payload = None

    while pos + 8 <= len(data):
        chunk_id = data[pos:pos + 4]
        chunk_size = struct.unpack_from("<I", data, pos + 4)[0]
        body_start = pos + 8
        body_end = min(body_start + chunk_size, len(data))

        if chunk_id == b"fmt ":
            fmt = data[body_start:body_end]
        elif chunk_id == b"data":
            payload = data[body_start:body_end]
            break

        # chunk 按 2 字节对齐
        pos = body_start + chunk_size + (chunk_size % 2)

    if fmt is None or payload is None:
        raise ValueError("WAV 缺少 fmt 或 data 块")

    audio_format, channels, sample_rate = struct.unpack_from("<HHI", fmt, 0)
    bits = struct.unpack_from("<H", fmt, 14)[0]

    if audio_format not in (1, 3):  # 1 = PCM, 3 = IEEE float
        raise ValueError(f"不支持的 WAV 编码格式 {audio_format}")

    if channels != 1:
        raise ValueError(f"只支持单声道，收到 {channels} 声道")

    samples = _decode_samples(payload, bits, audio_format)
    return samples, sample_rate


def _decode_samples(payload: bytes, bits: int, audio_format: int) -> list:
    """把原始字节解码成 -1.0 ~ 1.0 之间的浮点采样。"""
    if audio_format == 3:  # float
        if bits == 32:
            count = len(payload) // 4
            return list(struct.unpack_from(f"<{count}f", payload, 0))
        raise ValueError(f"只支持 32bit 浮点 WAV，收到 {bits}bit")

    if bits == 16:
        count = len(payload) // 2
        return [v / 32768.0 for v in struct.unpack_from(f"<{count}h", payload, 0)]
    if bits == 8:
        return [(v - 128) / 128.0 for v in payload]
    if bits == 24:
        out = []
        for i in range(0, len(payload) - 2, 3):
            v = int.from_bytes(payload[i:i + 3], "little", signed=True)
            out.append(v / 8388608.0)
        return out
    if bits == 32:
        count = len(payload) // 4
        return [v / 2147483648.0 for v in struct.unpack_from(f"<{count}i", payload, 0)]

    raise ValueError(f"不支持的位深 {bits}bit")


def _build_wav(samples, sample_rate: int) -> bytes:
    """把浮点采样打包成 PCM 16bit 单声道 WAV 字节流。"""
    if _HAS_NUMPY:
        arr = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
        pcm = (arr * 32767.0).astype("<i2").tobytes()
    else:
        pcm = b"".join(
            struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32767)) for s in samples
        )

    return _pcm16_header(len(pcm), sample_rate) + pcm


def _pcm16_header(data_size: int, sample_rate: int) -> bytes:
    """生成单声道 PCM16 的标准 WAV 头。"""
    channels = 1
    bits = 16
    byte_rate = sample_rate * channels * bits // 8
    block_align = channels * bits // 8

    header = b"RIFF"
    header += struct.pack("<I", 36 + data_size)
    header += b"WAVE"
    header += b"fmt "
    header += struct.pack("<IHHIIHH", 16, 1, channels, sample_rate,
                          byte_rate, block_align, bits)
    header += b"data"
    header += struct.pack("<I", data_size)
    return header


@lru_cache(maxsize=4)
def _qq_noise(rate: int):
    """按采样率缓存一秒可循环的粉红噪声，不随语音时长做 FFT。"""
    white = np.random.default_rng(143).standard_normal(rate)
    hz = np.fft.rfftfreq(rate, 1 / rate)
    # 与试听 B 相同的频谱整形，抑制低频轰鸣和高频嘶声。
    gain = np.minimum(1, hz / 100) ** 2 / np.sqrt(np.maximum(hz, 100))
    gain /= 1 + (hz / 4500) ** 4
    pink = np.fft.irfft(np.fft.rfft(white) * gain, n=rate)
    pink *= (32768 * 10 ** (-60 / 20)) / np.sqrt(np.mean(pink ** 2))
    fade = np.sin(np.linspace(0, np.pi / 2, round(rate * 0.012))) ** 2
    return pink, fade


def _qq_edge(noise, fade, frames: int) -> bytes:
    """只在留白内渐入渐出，靠近人声的采样也回到零。"""
    edge = np.resize(noise, frames) if frames > len(noise) else noise[:frames].copy()
    edge[:len(fade)] *= fade
    edge[-len(fade):] *= fade[::-1]
    return np.rint(edge).astype("<i2").tobytes()


def protect_qq_wav(wav: bytes, *, pink_noise: bool = True) -> bytes:
    """补齐整条 QQ 语音的外侧留白，不改变人声和段间停顿。"""
    # 只处理本模块输出的标准 44 字节头。其他格式保持原样。
    if len(wav) <= 44 or len(wav) % 2:
        return wav
    rate = struct.unpack_from("<I", wav, 24)[0]
    if not 8000 <= rate <= 192000:
        return wav
    if wav[:44] != _pcm16_header(len(wav) - 44, rate):
        return wav

    # 只计连续全零帧，避免把低音量的首字、气声和轻笑当作静音。
    # 单个采样中的零字节向下取整，不会多算一帧。
    pcm = wav[44:]
    frames = len(pcm) // 2
    lead = (len(pcm) - len(pcm.lstrip(b"\0"))) // 2
    if lead == frames:
        return wav
    tail = (len(pcm) - len(pcm.rstrip(b"\0"))) // 2
    span = frames - lead - tail
    if span <= 2 * rate:
        before, after = 550, 200
    elif span <= 5 * rate:
        before, after = 400, 150
    else:
        before, after = 300, 120
    add_lead = max(0, (rate * before + 999) // 1000 - lead)
    add_tail = max(0, (rate * after + 999) // 1000 - tail)
    data_size = len(pcm) + 2 * (add_lead + add_tail)
    if pink_noise and _HAS_NUMPY:
        try:
            noise, fade = _qq_noise(rate)
            # 所有档位的开头都使用同一渐入片段，防止重复调用再次补长。
            prefix = np.rint(noise[:len(fade)] * fade).astype("<i2").tobytes()
            if pcm.startswith(prefix):
                return wav
            head = _qq_edge(noise, fade, lead + add_lead)
            end = _qq_edge(noise[::-1], fade, tail + add_tail)
            body = memoryview(pcm)[lead * 2:(frames - tail) * 2]
            result = b"".join((_pcm16_header(data_size, rate), head, body, end))
        except Exception:
            logger.debug("[BreezeTTS] QQ 底噪生成失败，回退到纯静音保护", exc_info=True)
        else:
            logger.debug(
                "[BreezeTTS] QQ 微弱底噪：首尾留白 %.0f / %.0f ms",
                (lead + add_lead) * 1000 / rate, (tail + add_tail) * 1000 / rate,
            )
            return result
    if not (add_lead or add_tail):
        return wav
    logger.debug(
        "[BreezeTTS] QQ 语音保护：有效跨度 %.0f ms，首尾分别补齐 %.0f / %.0f ms",
        span * 1000 / rate, add_lead * 1000 / rate, add_tail * 1000 / rate,
    )
    return b"".join((_pcm16_header(data_size, rate), bytes(add_lead * 2), pcm, bytes(add_tail * 2)))


def adjust_volume(wav_bytes: bytes, volume: float) -> bytes | None:
    """线性调整 WAV 音量，不改变音色/时长。"""
    try:
        value = max(0.01, min(float(volume), 2.0))
    except (TypeError, ValueError):
        return wav_bytes
    if abs(value - 1.0) < 1e-6:
        return wav_bytes
    try:
        samples, sample_rate = _parse_wav(wav_bytes)
        if _HAS_NUMPY:
            arr = np.clip(np.asarray(samples, dtype=np.float32) * value, -1.0, 1.0)
            samples = arr.tolist()
        else:
            samples = [max(-1.0, min(1.0, s * value)) for s in samples]
        return _build_wav(samples, sample_rate)
    except Exception:  # noqa: BLE001
        return wav_bytes


# ================================================================ WSOLA 变速

def _wsola(x, factor: float):
    """
    时间伸缩：输出长度 ≈ 输入长度 × factor。

    factor > 1 → 变慢（变长）；factor < 1 → 变快（变短）。
    音调保持不变（这是与"直接重采样"的本质区别）。

    做法：
        - 分析步长固定、合成步长按 factor 缩放
        - 每帧在 ±tolerance 内做相似度搜索，取相关度最高的位置
        - 汉宁窗重叠相加，最后按窗函数累加和归一化
    """
    n = x.shape[0]
    frame = WSOLA_FRAME
    hop_a = frame // 2
    hop_s = int(round(hop_a * factor))

    if n < frame * 2 or hop_s < 1:
        return x  # 太短，直接原样返回

    window = np.hanning(frame).astype(np.float32)
    out_len = int(n * factor) + frame
    out = np.zeros(out_len, dtype=np.float32)
    weight = np.zeros(out_len, dtype=np.float32)

    pos_a = 0
    pos_s = 0
    first = True

    while pos_a + frame < n and pos_s + frame < out_len:
        if first:
            # 第一帧无需搜索，直接放
            seg = x[pos_a:pos_a + frame]
            first = False
        else:
            # 在输出已有内容的尾部作为参考，找输入里最相似的片段
            ref = out[pos_s:pos_s + frame]
            best_score = -1e18
            best_shift = 0
            for shift in range(-WSOLA_TOLERANCE, WSOLA_TOLERANCE + 1, WSOLA_STEP):
                p = pos_a + shift
                if p < 0 or p + frame >= n:
                    continue
                score = float(np.dot(x[p:p + frame], ref))
                if score > best_score:
                    best_score = score
                    best_shift = shift
            p = pos_a + best_shift
            p = max(0, min(p, n - frame - 1))
            seg = x[p:p + frame]

        out[pos_s:pos_s + frame] += seg * window
        weight[pos_s:pos_s + frame] += window
        pos_a += hop_a
        pos_s += hop_s

    valid = weight > 1e-6
    out[valid] /= weight[valid]

    target = int(round(n * factor))
    out = out[:target]

    # 响度补偿：重叠相加时相邻帧会有相位抵消，压缩得越狠电平掉得越多
    # （实测 ×2.0 时约 -0.8 dB）。这里按输入 RMS 还原整体电平，
    # 保证「变速不改响度」。
    try:
        src_rms = float(np.sqrt(np.mean(x ** 2)))
        out_rms = float(np.sqrt(np.mean(out ** 2)))
        if src_rms > 1e-6 and out_rms > 1e-6:
            gain = src_rms / out_rms
            out = out * float(max(0.5, min(2.0, gain)))
    except Exception:  # noqa: BLE001
        pass

    return out


def normalize_wav(wav_bytes: bytes, pad_ms: int = 80, lead_ms: int = 250) -> bytes | None:
    """把「流式 WAV」（长度字段 0xFFFFFFFF）重封装成标准 WAV，并在尾部补少量静音。

    Breeze 的 /v1/audio/speech 返回的是流式 WAV：RIFF 与 data 块的长度都写 0xFFFFFFFF。
    播放器/客户端按这个长度算时长为 4 GB，容易在结尾提前截断（表现为「最后几个字没念完」）。
    重封装后长度字段正确，客户端也就不会误判；补 80ms 静音还能避免尾音被切。
    """
    if not wav_bytes or wav_bytes[:4] != b"RIFF":
        return None
    try:
        samples, sample_rate = _parse_wav(wav_bytes)
    except (ValueError, struct.error):
        return None
    # 通用首尾留白。QQ 发送前再按整条成品的有效跨度补足差额。
    if lead_ms > 0 and samples:
        samples[:0] = [0.0] * max(1, int(sample_rate * lead_ms / 1000))
    if pad_ms > 0 and samples:
        samples.extend([0.0] * max(1, int(sample_rate * pad_ms / 1000)))
    return _build_wav(samples, sample_rate)

def speed_factor(speed_ratio: int) -> float:
    """
    把配置里的 speed_ratio 换算成「时长倍率」（WSOLA 的 factor）。

    约定：正数 = 更快，负数 = 更慢（与用户直觉一致）。
    例：+30 → 播放速度 1.3 倍 → 时长缩到 1/1.3 ≈ 0.77 倍
        -30 → 播放速度 0.7 倍 → 时长拉到 1/0.7 ≈ 1.43 倍
    """
    ratio = max(-50, min(100, int(speed_ratio or 0)))
    playback = 1.0 + ratio / 100.0          # 播放速度倍率
    playback = max(0.5, min(2.0, playback))
    return 1.0 / playback                    # 时长倍率




# ================================================================ 音调（变调不变速）

PITCH_SEMITONE_LIMIT = 12   # 最多 ±12 个半音（一个八度）


def _resample(x, ratio: float):
    """
    线性插值重采样。

    ratio > 1 → 采样变稀 → 时长缩短、音调升高（像快放）
    ratio < 1 → 采样变密 → 时长变长、音调降低（像慢放）
    """
    n = x.shape[0]
    out_len = int(round(n / ratio))
    if out_len < 1 or n < 2:
        return x
    dst_idx = np.arange(out_len, dtype=np.float64) * ratio
    np.clip(dst_idx, 0, n - 1, out=dst_idx)
    src_idx = np.arange(n, dtype=np.float64)
    return np.interp(dst_idx, src_idx, x).astype(np.float32)


def pitch_ratio(semitones: int) -> float:
    """
    半音数 → 频率倍率。

    每 12 个半音翻一倍：+12 → 2.0，-12 → 0.5，+7 → 1.498（纯五度）。
    """
    n = max(-PITCH_SEMITONE_LIMIT, min(PITCH_SEMITONE_LIMIT, int(semitones or 0)))
    return 2.0 ** (n / 12.0)


def apply_pitch(x, semitones: int):
    """
    变调但**不改时长**。

    做法：
        ① 重采样  → 音调变化、时长也变了（那不是我们要的）
        ② WSOLA 拉伸回原时长 → 音调保持在新的高度

    副作用：重采样会连共振峰一起搬，±12 个半音内可接受，
    超过就会有"花栗鼠 / 低沉怪"的感觉（这也是所有纯变速变调方案的共性）。
    """
    if not semitones:
        return x

    ratio = pitch_ratio(semitones)
    if abs(ratio - 1.0) < 0.001:
        return x

    shifted = _resample(x, ratio)
    if shifted.shape[0] < 2:
        return x

    # 重采样后时长变成 len/ratio，用 factor=ratio 拉回原长度
    restored = _wsola(shifted, ratio)

    # 长度对齐到原始长度，避免尾部多/少几十个采样
    n = x.shape[0]
    if restored.shape[0] > n:
        restored = restored[:n]
    elif restored.shape[0] < n:
        restored = np.pad(restored, (0, n - restored.shape[0]))
    return restored


# ================================================================ 调度入口

def _safe_int(value, default: int = 0) -> int:
    """把配置值安全地转成 int（可能是 str / float / None）。"""
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        logger.warning(f"[BreezeTTS][audio] 后处理参数无法解析为数字：{value!r}，按 0 处理")
        return default


def process(wav_bytes: bytes, speed_ratio: int = 0,
            pitch_shift: int = 0) -> bytes | None:
    """
    对一段 WAV 做语速 / 音调后处理。

    参数：
        wav_bytes      : 输入 WAV 字节（单声道，24 kHz 为主）
        speed_ratio    : -50 ~ 100，正数更快、负数更慢；0 表示不变
        pitch_shift    : -12 ~ +12 半音，正数升高、负数降低；0 表示不变

    返回：
        处理后的 WAV 字节；如果没有需要处理的项，原样返回输入；
        出错时返回 None（调用方保留原始音频，绝不能因此丢消息）。
    """
    if not wav_bytes:
        return None

    # 防御：配置可能是字符串（"30"）或浮点（30.0），统一转成 int
    speed_ratio = _safe_int(speed_ratio)
    pitch_shift = _safe_int(pitch_shift)

    need_speed = speed_ratio != 0
    need_pitch = pitch_shift != 0
    if not need_speed and not need_pitch:
        return wav_bytes

    if not _HAS_NUMPY:
        logger.warning("[BreezeTTS][audio] 环境缺少 numpy，跳过语速/音调后处理")
        return wav_bytes

    try:
        import time as _time
        started = _time.perf_counter()

        samples, sample_rate = _parse_wav(wav_bytes)
        arr = np.asarray(samples, dtype=np.float32)
        original_seconds = arr.shape[0] / float(sample_rate or 24000)

        notes = []

        # ---- 音调（变调不变速）：先做，因为它只改频率不改时长 ----
        if need_pitch:
            arr = apply_pitch(arr, pitch_shift)
            ratio = pitch_ratio(pitch_shift)
            notes.append(f"音调{pitch_shift:+d}半音（×{ratio:.3f}）")

        # ---- 语速（时间伸缩，音调不变）----
        if need_speed:
            factor = speed_factor(speed_ratio)
            if abs(factor - 1.0) > 0.005:
                arr = _wsola(arr, factor)
                notes.append(f"语速{speed_ratio:+d}（时长×{factor:.2f}）")
            else:
                notes.append(f"语速{speed_ratio:+d}（改变过小，忽略）")


        out = _build_wav(arr, sample_rate)
        elapsed_ms = (_time.perf_counter() - started) * 1000
        new_seconds = arr.shape[0] / float(sample_rate or 24000)

        logger.debug(
            f"[BreezeTTS][audio] 后处理完成：{', '.join(notes)}"
            f" | {original_seconds:.2f}s → {new_seconds:.2f}s | 耗时 {elapsed_ms:.0f} ms"
        )
        return out

    except ValueError as exc:
        # 数据本身不合法（不是单声道、位深不支持…）：保留原音频
        logger.warning(f"[BreezeTTS][audio] WAV 后处理跳过：{exc}")
        return wav_bytes
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[BreezeTTS][audio] WAV 后处理异常：{exc}")
        return wav_bytes




def concat_wavs(wav_bytes_list: list[bytes], gap_ms: int = 350) -> bytes | None:
    """把多段标准 WAV 用固定静音拼起来；采样率以第一段为准。"""
    if not wav_bytes_list:
        return None
    try:
        _, sr = _parse_wav(wav_bytes_list[0])
    except (ValueError, struct.error):
        return None
    gap = [0.0] * max(0, int(sr * gap_ms / 1000))
    out: list[float] = []
    for idx, raw in enumerate(wav_bytes_list):
        try:
            samples, _ = _parse_wav(raw)
        except (ValueError, struct.error):
            continue
        out.extend(samples)
        if idx < len(wav_bytes_list) - 1 and gap:
            out.extend(gap)
    return _build_wav(out, sr) if out else None

