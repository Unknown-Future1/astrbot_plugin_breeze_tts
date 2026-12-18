"""Breeze Blue HTTP 错误映射。

集中维护状态码到安全文案的映射，避免用户看到上游原始响应，
也避免把 API Key、URL 等敏感信息带进页面或日志。
"""

from __future__ import annotations

HTTP_ERROR_MESSAGES = {
    401: "鉴权失败：请检查 API Key 是否正确、是否已失效。",
    402: "账户余额或 API Key 额度不足，请到 Breeze Blue 控制台检查。",
    403: "当前 API Key 无权限访问该音色或操作。",
    404: "接口或音色不存在，请核对服务地址和 voice_id。",
    409: "服务繁忙或操作冲突，请稍后重试。",
    422: "参数校验失败，请检查模型、音色、参考录音或文本。",
    429: "云端限制了本次请求，请稍后重试。",
    500: "云端服务内部错误，请稍后重试。",
    502: "云端服务网关异常，请稍后重试。",
    503: "云端服务暂时不可用，请稍后重试。",
    504: "云端服务响应超时，请稍后重试。",
}


def http_error_message(status: int) -> str:
    return HTTP_ERROR_MESSAGES.get(
        status, f"云端服务未成功处理请求（HTTP {status}），请稍后重试。"
    )
