# 1.4.2 测试记录

- 测试日期：2026-12-13
- 插件版本：1.4.2
- 环境：Windows 11 / RTX 3060 Laptop 12 GB / AstrBot 4.30.3
- 本地模型：`breeze-tts-2-q8_0.gguf`（Breeze-TTS-2 v0.1.6）
- 云端：Breeze Blue 官方 API
- 兼容性：AstrBot 4.30.3 启动加载、工具注册、服务页接口、本地/云端双视图交互均已验证
- 自动化脚本（仓库 `_tests` 共 137 pass / 0 fail）：
  - `_tests/test_140_full.py`
  - `_tests/test_followup_141.py`
  - `_tests/test_speech_tags_142.py`
  - `_tests/test_delivery_142.py`
  - `_tests/test_tts_syntax_142.py`
  - `_tests/test_sampling_142.py`
  - `_tests/test_tts_jobs_142.py`
  - `_tests/test_clone_preview_142.py`
  - `_tests/test_voice_meta_142.py`

## 一、自动化回归

### 主回归（`test_140_full.py`）

```text
RESULT pass=58 fail=0
```

覆盖：

| 分组 | 覆盖内容 |
| --- | --- |
| schema | 双后端、`show_section`、local/cloud 分组、采样档位与默认值 |
| 配置 | 旧扁平配置回退、嵌套 local 读取、speed 迁移 |
| 行为 | `idle_stop_minutes=0`、无固定旧 seed 配置、无 `auto_start_stop` |
| 文本 | 换行归一化、短句合并、长句不按字数硬切 |
| 工具 | 动态 `min_length`、1001 字拒绝、短文本拒绝、本地动态事件标签注入 |
| 本地 mock | `/health`、`/v1/voices`（仅认 `saved=true`）、WAV 合成、采样 seed payload |
| 云端 mock | `/models`、`/voices`、WAV 合成、429 退避重试 |
| 云端请求 | `xi-api-key`、WAV 查询参数、无 `model_id` / `language_code` |
| 通用参数 | `speed`、`volume`、`cfg_scale` 范围与请求值 |
| 安全 | Windows DPAPI 加解密往返 |

### follow-up 专项（`test_followup_141.py`）

```text
RESULT pass=28 fail=0
```

覆盖：

- 空回复与零宽文本抑制
- 重复朗读及标点/空格差异归一化抑制
- 中文/英文“语音已发送”确认语抑制
- 确认语 / 重复朗读 + 新回答时剔除前缀并保留新内容
- `result_chain` 同步清理与未设置语音标记原样保留

### 拟声标签专项（`test_speech_tags_142.py`）

```text
RESULT pass=14 fail=0
```

覆盖：

- 自建标签表 `assets/breeze_event_tags.json`（72 项中英事件与别名）加载正常
- `[笑]` / `[叹气]` 保留为本地合成事件，不再被当成语气前缀吞掉
- `(sigh)` / `[清嗓]`（归一为 `[清嗓子]`）只进本地合成文本，不进可见文字且剥除句首孤立标点
- `[语气:温柔]` / `[tone:温柔]` 解析为显式语气
- Markdown 链接 `[笑](url)` 与行内代码 `` `[笑]` `` 原样保护不误删
- 云端模式自动剥除所有拟声事件标签；纯标签文本不合成

### 自动导演专项（`test_delivery_142.py`）

```text
RESULT pass=13 fail=0
```

覆盖：

- 三行协议（`语气 / 气声 / 位置`）解析、`<think>` 剥离与单行回退兼容
- 用户输入与台词 XML 转义保护（`html.escape`）
- `AUTO_EVENTS` 白名单标签归一与位置校验（`句首` / `第一个逗号后` / `第一句后`）
- 单句不插“第一句后”、无逗号不插“第一个逗号后”、正文已有标签不重复插入
- `resolve_delivery` 正常路径、已有标签路径与超时回退预设语气

### `/tts` 新语法专项（`test_tts_syntax_142.py`）

```text
RESULT pass=10 fail=0
```

覆盖：

- 单 `#语气 正文` 与含空格双 `#语气 慢一点# 正文`
- 句首事件在 `#语气` 之前（`[叹气] #无奈 算了。`）顺序容错
- 全角 `＃` 与已知事件全角 `【笑】` 归一（未知全角如 `【通知】` 原样保留）
- `# 标题内容`（`#` 后紧跟空格）按普通正文处理
- 旧 `[温柔] 你好` 与 `温柔|你好` 不再解析为语气，按正文保留
- 只有 `#语气` 或只有 `[事件]` 无正文时返回用法提示，不朗读控制符

### 采样档位专项（`test_sampling_142.py`）

```text
RESULT pass=6 fail=0
```

覆盖：

- `natural`：不发冗余默认参数，每次生成随机 base seed
- `stable`：`temperature=0.65`、`top_k=20`、`repetition_penalty=1.15`、固定 `seed=42`
- `custom`：仅下发偏离模型默认值的采样字段，支持随机种子或固定种子
- `seed_override`（试听「换一版读法」）可单次覆盖固定种子

### TTS 任务登记专项（`test_tts_jobs_142.py`）

```text
RESULT pass=3 fail=0
```

覆盖：

- `max_jobs=3` 连续写入 5 条只保留最近 3 条，先写入后清理不越界
- `\r\n` / `\r` 预览文本统一转为空格
- 同一时间戳按自增 `seq` 倒序排列

### 本地克隆预览专项（`test_clone_preview_142.py`）

```text
RESULT pass=3 fail=0
```

覆盖：

- 纯中文与中英混合 `ref_text` 自动匹配中文固定试听句
- 纯英文 `ref_text` 自动匹配英文固定试听句

### 音色描述编辑专项（`test_voice_meta_142.py`）

```text
RESULT pass=2 fail=0
```

覆盖：

- `PATCH /v1/voices/{id}` 更新描述与固定 `metadata`（`gender` / `age` / `language` / `use_case` / `tags`）
- 空字段自动传 `None` 删除对应键值

### WebAPI 全路由契约专项

```text
RESULT pass=61 fail=0
```

覆盖全部 15 个 WebAPI 路由（`status` / `start` / `stop` / `restart` / `voice` / `voices` / `voice_add` / `voice_preview` / `voice_update` / `voice_delete` / `cloud_clone_preview` / `cloud_clone_save` / `preview` / `open_webui` / `open_external`）：

- 本地 `/voice_preview`：`cfg_scale=1.0`、`seed=42`、无 `instructions`、强制 `volume=1.0` 绕过全局音量增益
- 临时音色隔离：预览合成期间并发轮询 `/status` 与 `/voices` 不闪现 `temp_id`；0 音色首次克隆时 `detect_voice()` 与 `_refresh_voice()` 不误绑未保存音色
- 并发与异常安全：并发 `/voice_preview` 返回 `409`；合成报错（`502`）时 `finally` 仍必定 `DELETE` 服务端临时音色并归零 `_inflight`
- 跨模式防呆：云端模式下调用本地专属路由、本地模式下调用云端专属路由均返回 `400`

## 二、云端接口

| 项目 | 结果 |
| --- | --- |
| `/models` 健康检查 | 通过 |
| `/voices` 我的克隆音色（`personal`） | 通过，支持刷新与 `preview_url` 透传 |
| `/voices` 官方音色库（`default`） | 通过，单次拉取 50 条、本地每页 5 条切片 |
| 音色切换与名称查询 | 通过，落盘配置并清理音色缓存 |
| 错误映射 401/402/403/404/409/422/429/5xx | 通过 mock 验证 |
| 官方克隆预览（`clone` → `stream` → `save`） | 通过 mock 验证 |
| 云端合成拟声标签剥除 | 通过，不朗读 `[笑]` / `(sigh)` 字面文本 |

## 三、本地接口

| 项目 | 结果 |
| --- | --- |
| 本地服务启停与重启 | 通过 |
| `/health` 与 `/v1/voices` | 通过，`list_voices()` 仅认 `saved=true` |
| `/v1/voices` 临时音色克隆预览与 `DELETE` 清理 | 通过，不落盘 `.breeze`、不残留内存 |
| `/v1/voices/{id}` 描述与标签 `PATCH` | 通过 |
| 本地合成 WAV（含三档采样模式与「换一版读法」） | 通过 |
| 本地参考音频限制 | WAV、`≤ 5 MB`、逐字稿必填 |

## 四、服务页面（本地 / 云端按钮点击测试）

通过 DOM + Bridge 交互模拟对 `pages/服务控制/`（`index.html` + `app.js`）全部控件逐项点击验证：

| 区域 | 测试按钮 / 控件 | 结果 |
| --- | --- | --- |
| 顶栏 | `刷新`（`#refresh-btn`） | 通过，本地刷新状态与音色，云端按当前 Tab 强制穿透缓存刷新 |
| 本地服务卡 | `启动参数` 下拉、`音色` 下拉、`启动服务`、`关闭服务`（含取消/确认）、`重启` | 通过，离线自动隐藏音色工作台与试听卡，上线自动展开 |
| 本地音色表 | `搜索`（按钮/回车）、分页 `首页 / 上一页 / 下一页`、行内 `试听 / 编辑 / 删除`（当前音色禁用删除） | 通过 |
| 编辑音色弹窗 | `保存`、`取消`、`关闭`、`Esc` 键、点击遮罩关闭 | 通过，提交 `POST /voice_update` 并刷新表格标签 |
| 本地克隆区 | `听一下原音频`、`生成预览`、`保存音色 → 设为当前音色`、更换文件/修改逐字稿自动失效、改名称/描述不失效 | 通过 |
| 本地原生入口 | `在浏览器中打开模型界面`（`#native-link`） | 通过，触发 `POST /open_webui` |
| 云端服务卡 | `云端音色` 下拉、`测试连接`、`去官方页面看看`、`获取 API Key` | 通过，外部链接均走白名单 `POST /open_external` |
| 云端音色工作台 | `我的克隆音色 / 官方音色库` Tab 切换、`搜索`（按钮/回车）、`刷新音色`、`去删除音色`、分页 `首页 / 上一页 / 下一页`、行内 `试听/停止` 与 `使用` | 通过，官方音色库 50 条缓冲在本地无请求切换第 2 页正常 |
| 云端克隆区 | `听一下原音频`、`生成预览`、`保存音色 → 设为当前音色`、更换 `#cloud-clone-file` 自动重置预览状态 | 通过 |
| 底部共用试听卡 | `合成试听`（`resample=false`）、本地 `换一版读法`（`resample=true`，云端自动隐藏） | 通过 |
| JS 语法与 DOM ID | `node --check app.js` 与 `$(id)` 引用完整性 | 通过 |

## 五、配置与安全

| 项目 | 结果 |
| --- | --- |
| 云端 API Key DPAPI 加密落盘 | 通过（`dpapi:v1:`） |
| 前端与日志密钥隔离 | 通过，前端仅返回 `api_key_configured` |
| 禁止重定向转发密钥 | 通过（`allow_redirects=False`） |
| 自动导演 Prompt 注入防护 | 通过（`html.escape` 转义 + 白名单标签/位置校验，模型不改写台词） |
| 外部跳转 URL 白名单 | 通过，非白名单地址返回 `400` |

## 六、默认值核对

```text
cloud.timeout = 90
local.timeout = 90
local.sampling_mode = natural
tts_probability = 50
auto_instruction_timeout = 4.0
```

## 七、1.4.2 主要修复验证

| 问题 | 验证结果 |
| --- | --- |
| `speech_tags.py` 标签表文件名同步为 `breeze_event_tags.json` | 已验证，72 项事件正常加载 |
| `/tts [笑] 你好` 误把拟声事件当语气吞掉 | 已验证，重写为 `#语气` + `[事件]` 分离语法 |
| 云端「官方音色库」Tab `default` / `official` 不一致导致翻页与搜索失效 | 已验证，分页/搜索/刷新/使用均走 50 条缓冲分支 |
| 顶栏「刷新」在云端模式未传 `refresh=1` 且未区分官方 Tab | 已验证，按当前 Tab 强制刷新 |
| 云端克隆更换参考音频后旧预览未失效 | 已验证，`change` 事件立即清空旧预览并禁用保存按钮 |
| 本地试听「换一版读法」透传 `resample: true` | 已验证，可覆盖 `stable` 固定种子 |
| 本地克隆预览音量被全局 `volume` 放大及临时音色轮询闪现 | 已验证，预览强制 `volume=1.0`，`/status` 与 `/voices` 过滤临时 ID |
| `clone_tts` 与 `/preview` 统一进入 `TtsJobRegistry` | 已验证 |

## 八、已知限制

| 限制 | 说明 |
| --- | --- |
| 单条最长 1000 字 | 与 Breeze Blue 单次输入上限一致 |
| 云端并发 2 | 分段并发同样受此上限约束 |
| 云端官方音色删除 | 插件内不删除，需前往 Breeze Blue 控制台 |
| 最近生成历史 | 尚未实现 |
| 文字设计音色（Voice Design） | 尚未接入 |

## 九、版本说明

本文件仅记录 `1.4.2` 当前版本的测试状态；历史版本的测试记录见对应版本归档。

