# 1.4.0 测试记录

- 测试日期：2026-12-05
- 插件版本：1.4.0
- 环境：Windows 11 / RTX 3060 Laptop 12 GB / AstrBot 4.29.4
- 本地模型：`breeze-tts-2-q8_0.gguf`（Breeze-TTS-2 v0.1.6）
- 云端：Breeze Blue 官方 API
- 测试脚本：`_tests/test_140_full.py`

## 一、自动化回归（58 项全部通过）

```text
RESULT pass=58 fail=0
```

覆盖范围：

| 分组 | 覆盖内容 |
| --- | --- |
| schema | 双后端、`show_section`、local/cloud 分组、默认值 |
| 配置 | 旧扁平配置回退、嵌套 local 读取、speed 迁移 |
| 行为 | `idle_stop_minutes=0`、无 seed、无 auto_start_stop |
| 文本 | 换行归一化、短句合并、长句不按字数硬切 |
| 工具 | 动态 `min_length`、1001 字拒绝、短文本拒绝 |
| 本地 mock | health、voices、WAV 合成、无 seed payload |
| 云端 mock | health、voices、WAV 合成、429 重试 |
| 云端请求 | `xi-api-key`、WAV 查询参数、无 model_id/language_code |
| 通用参数 | speed、volume、cfg_scale 范围与请求值 |
| 安全 | Windows DPAPI 加解密往返 |

新增/修正的断言：

- 云端 timeout 默认 90
- 本地 timeout 默认 90
- 触发概率默认 50
- DPAPI 加解密往返
- 云端不再发送 `model_id` / `language_code`
- 云端固定 `use_speaker_boost=false`

## 二、云端实测

| 项目 | 结果 |
| --- | --- |
| `/v1/voices` 真实分页（`page_size=5`） | ✅ 返回 5 条，`has_more=true` |
| `voice_type=personal` | ✅ 当前账号克隆音色 1 条 |
| `voice_type=default` | ✅ 官方音色可读 |
| 真实云端合成 | ✅ 返回 RIFF/WAV |
| 音色名称查询 | ✅ `voc_a7s75t3chau7` → `mingyue_voice` |
| 429/503 重试逻辑 | ✅ mock 验证 |
| 401/402/422 | ✅ 直接失败，保留文字 |

云端实测说明：

- 官方 `/v1/voices` 偶发超过 15 秒；已把客户端超时调到 30 秒。
- 服务页音色库有 10 秒缓存，失败后 15 秒冷却。
- 官方音色库不再跟 3 秒状态轮询，改为 20 秒刷新。
- 克隆音色库保持 3 秒刷新，克隆保存后自动出现。

## 三、本地实测

| 项目 | 结果 |
| --- | --- |
| 本地服务启动 | ✅ 约 3.0 秒 |
| 本地服务停止 | ✅ 显存释放，进程退出 |
| `/health` | ✅ 200 |
| `/v1/voices` | ✅ 可读 |
| 本地合成 WAV | ✅ 返回 RIFF/WAV |
| 本地 payload | ✅ 无 seed，带 cfg_scale/voice/instructions |
| 服务控制页启动/停止 | ✅ 已验证 |

## 四、服务页面

| 项目 | 结果 |
| --- | --- |
| 本地/云端双视图 | ✅ |
| 云端隐藏本地启停/模型目录 | ✅ |
| 云端只读音色库 | ✅ |
| 官方音色库 / 我的克隆音色 | ✅ |
| 每页 5 条 | ✅ |
| 首页 / 上一页 / 下一页 | ✅ |
| 官方入口打开系统浏览器 | ✅ 走后端 `open_external` |
| 云端 clone 后自动刷新 | ✅ 克隆库 3 秒轮询 |
| 本地音色库分页 | ✅ |

页面验证方式：

- 真实页面 HTML + mock bridge 静态渲染
- 本地/云端两种视图分别渲染
- JS 语法检查
- 未做完整浏览器自动化点击测试

## 五、配置与安全

| 项目 | 结果 |
| --- | --- |
| API Key 明文落盘 | ✅ 已消除 |
| DPAPI 加密 | ✅ `dpapi:v1:` |
| 换机/换账户后解密失败提示 | ✅ 代码路径已覆盖 |
| Key 进入前端 | ✅ 不返回，只返回 `api_key_configured` |
| Key 进入日志 | ✅ 不打印 |
| 重定向转发 Key | ✅ 禁止自动跟随 |
| 错误响应正文入日志 | ✅ 默认不打印正文 |

## 六、默认值

```text
cloud.timeout = 90
local.timeout = 90
tts_probability = 50
```

已同步：

- `main.py`
- `_conf_schema.json`
- `README.md`
- 当前 AstrBot 配置

## 七、已知限制

| 限制 | 说明 |
| --- | --- |
| 单条最长 1000 字 | 与 Breeze Blue 单次输入上限一致 |
| 云端并发 2 | 分段并发也受此上限约束 |
| 官方音色排序 | 由 Breeze Blue 决定，新克隆不保证第一条 |
| 官方音色库偶发超时 | 已做缓存/冷却，仍取决于官方接口 |
| 云端克隆/删除 | 不在插件内代理，需去官方控制台 |
| 真实 QQ 全流程 | 已手工触发过，未做自动化 |
| 页面像素级验收 | 未做完整浏览器自动化 |

## 八、历史记录

1.3.7 的 24 项功能回归、量化对比、单实例与内存安全测试记录保留在旧版本文档中；本文件只记录 1.4.0 当前状态。
