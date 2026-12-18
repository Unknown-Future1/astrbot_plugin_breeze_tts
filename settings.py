"""配置读取、旧字段迁移和云端密钥处理。"""

from __future__ import annotations
from astrbot.api import logger
from .utils.secret_store import decrypt_secret, encrypt_secret, is_encrypted


MANUAL_LIMIT = 300


def _as_int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _as_float(value, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(value)))
    except (TypeError, ValueError):
        return default


def _group_get(cfg, key: str, default=None):
    """先读 split_synthesis 分组，再回退到扁平键（兼容旧配置）。"""
    try:
        sub = cfg.get("split_synthesis")
        if isinstance(sub, dict) and key in sub:
            return sub[key]
    except Exception:  # noqa: BLE001
        pass
    return cfg.get(key, default)


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "是")
    return default


class PluginSettings:
    def _load_settings(self, cfg):
        self.config = cfg
        self.enable_tts = _as_bool(cfg.get("enable_tts", True), True)
        self.backend_name = str(cfg.get("backend") or "local").strip().lower()
        self._tag = f"[BreezeTTS][{self.backend_name}]"
        if self.backend_name not in ("local", "cloud"):
            logger.warning(f"{self._tag} 未知 backend=%s，回退 local", self.backend_name)
            self.backend_name = "local"
            self._tag = f"[BreezeTTS][{self.backend_name}]"

        self._load_cloud_settings(cfg)
        self._load_voice_settings(cfg)
        self._load_local_settings(cfg)
        self._load_split_settings(cfg)

    def _load_cloud_settings(self, cfg):
        cloud_cfg = cfg.get("cloud")
        cloud_cfg = cloud_cfg if isinstance(cloud_cfg, dict) else {}
        self.cloud_base_url = str(cloud_cfg.get("base_url") or "https://api.breeze.blue/v1").strip()
        raw_key = str(cloud_cfg.get("api_key") or "").strip()
        self.cloud_api_key = ""
        if raw_key and is_encrypted(raw_key):
            decrypted = decrypt_secret(raw_key)
            if decrypted:
                self.cloud_api_key = decrypted
            else:
                logger.warning(
                    f"{self._tag} 云端 API Key 无法解密（可能换过 Windows 账户或机器），请重新填写"
                )
        elif raw_key:
            self.cloud_api_key = raw_key
            encrypted = encrypt_secret(raw_key)
            if encrypted:
                cloud_cfg["api_key"] = encrypted
                try:
                    self.config.save_config(cfg)
                    logger.info(f"{self._tag} 云端 API Key 已用 Windows DPAPI 加密保存")
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"{self._tag} 云端 API Key 加密回写失败：%s", type(exc).__name__)
        self.cloud_voice_id = str(cloud_cfg.get("voice_id") or "").strip()
        self.cloud_voice_name = ""
        self.cloud_timeout = _as_int(cloud_cfg.get("timeout", 60), 60, 5, 300)

    def _load_voice_settings(self, cfg):
        self.tts_probability = _as_int(cfg.get("tts_probability", 50), 50, 0, 100)
        self.max_length = _as_int(cfg.get("max_length", 120), 120, 10, 300)
        self.min_length = _as_int(cfg.get("min_length", 5), 5, 1, self.max_length)
        self.blocked_words = [str(w) for w in (cfg.get("blocked_words") or []) if str(w).strip()]

        self.cfg_scale = _as_float(cfg.get("cfg_scale", 2.5), 2.5, 1.0, 10.0)
        self.enable_auto_instruction = _as_bool(cfg.get("enable_auto_instruction", True), True)
        self.auto_instruction_timeout = _as_float(
            cfg.get("auto_instruction_timeout", 4.0), 4.0, 2.0, 10.0
        )
        self.event_mode = str(cfg.get("event_mode", "跟随语气"))
        self.llm_recognition = str(cfg.get("llm_recognition") or "").strip()
        self.style_preset = str(cfg.get("style_preset") or "normal").strip() or "normal"
        self.custom_instruction = str(cfg.get("custom_instruction") or "").strip()

        self.speed = _as_float(cfg.get("speed", 1.0), 1.0, 0.5, 2.0)
        if "speed" not in cfg and cfg.get("speed_ratio") is not None:
            # 兼容旧配置：-50~100 百分比换算成 0.5x~2.0x
            try:
                old_ratio = float(cfg.get("speed_ratio") or 0)
            except (TypeError, ValueError):
                old_ratio = 0.0
            self.speed = max(0.5, min(2.0, 1.0 + old_ratio / 100.0))
        # audio_ops / 云端接口仍使用百分比参数
        self.speed_ratio = max(-50, min(100, round((self.speed - 1.0) * 100)))
        self.pitch_shift = _as_int(cfg.get("pitch_shift", 0), 0, -12, 12)
        self.volume = _as_float(cfg.get("volume", 1.0), 1.0, 0.5, 2.0)

        self.enable_llm_response = _as_bool(cfg.get("enable_llm_response", False), False)

        self.enable_tts_command = _as_bool(cfg.get("enable_tts_command", True), True)

    def _load_local_settings(self, cfg):
        local_cfg = cfg.get("local")
        local_cfg = local_cfg if isinstance(local_cfg, dict) else {}

        def _local(key, default):
            return local_cfg.get(key, cfg.get(key, default))

        # 服务地址只由「服务端口」决定（127.0.0.1:端口），连接/启动/探测共用
        self.service_port = _as_int(_local("service_port", 9000), 9000, 1, 65535)
        self.breeze_api = f"http://127.0.0.1:{self.service_port}"
        self.voice_id = str(_local("voice_id", "") or "").strip()
        self.timeout = _as_int(_local("timeout", 60), 60, 5, 300)
        mode = str(_local("sampling_mode", "natural") or "natural").strip().lower()
        self.sampling_mode = mode if mode in {"natural", "stable", "custom"} else "natural"
        self.sampling_temperature = _as_float(_local("sampling_temperature", 0.9), 0.9, 0.0, 5.0)
        self.sampling_top_k = _as_int(_local("sampling_top_k", 50), 50, 0, 500)
        self.sampling_top_p = _as_float(_local("sampling_top_p", 1.0), 1.0, 0.0, 1.0)
        self.sampling_repetition_penalty = _as_float(
            _local("sampling_repetition_penalty", 1.1), 1.1, 0.0, 3.0
        )
        self.sampling_random_seed = _as_bool(_local("sampling_random_seed", True), True)
        self.sampling_seed = _as_int(_local("sampling_seed", 42), 42, 0, 2**31 - 1)
        # ---- 本地服务（模型目录 / 起停控制）----
        self.model_dir = str(_local("model_dir", "") or "").strip()
        self.model_file = str(_local("model_file", "") or "").strip()
        self.service_parallel = _as_int(_local("service_parallel", 4), 4, 1, 16)
        self.service_warmup = _as_bool(_local("service_warmup", False), False)
        self.idle_stop_minutes = _as_int(_local("idle_stop_minutes", 5), 5, 0, 1440)
        self.auto_start_service = _as_bool(_local("auto_start_service", True), True)
        self.preload_on_load = _as_bool(_local("preload_on_load", True), True)

    def _load_split_settings(self, cfg):
        self.split_enabled = _as_bool(_group_get(cfg, "split_enabled", True), True)
        self.split_min_chars = _as_int(_group_get(cfg, "split_min_chars", 30), 30, 10, 200)
        self.split_max_chars = _as_int(_group_get(cfg, "split_max_chars", 30), 30, 10, 200)
        self.split_gap_ms = _as_int(_group_get(cfg, "split_gap_ms", 350), 350, 0, 2000)
        self.split_parallel = _as_bool(_group_get(cfg, "split_parallel", True), True)
