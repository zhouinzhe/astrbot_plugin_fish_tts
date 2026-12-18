# Fish TTS 优化 · v4.1.0

让 AstrBot **短句发语音，长文发文字**。默认直连 [Fish Audio](https://fish.audio)（S3 Pro），支持情绪与作用域标签、音色试听、定时消息和语音引用。

## 快速开始

1. 在 **AstrBot 4.30.0+** 的插件管理中，上传 ZIP 或填写[仓库地址](https://github.com/zhouinzhe/astrbot_plugin_fish_tts)安装并启用插件。
2. **关闭 AstrBot 流式输出**，否则普通回复可能不会转成语音。直连 Fish 无需开启 AstrBot 内置 TTS；若已开启，将内置 TTS 的触发概率设为 `0`，避免重复转换。
3. 在插件详情页打开 **控制台 → 设置**，填入 [Fish API Key](https://fish.audio/app/api-keys) 并保存。默认模型为 `s3-pro`（Fish Audio S3 Pro），使用免费开发者额度请选择 `s3-pro-free`。
4. 打开 **音色库 → 试听当前音色**。想换声音，可粘贴 Fish 音色页面地址或 ID，保存后点「使用」。选中的音色对所有聊天生效。

> **计费提醒：** v4.0 起已移除音频缓存。试听和每次合成都会请求 Fish，同一句话在不同轮次也可能重复计费。

已有 AstrBot TTS 提供商？在「高级设置」中将「语音合成方式」改为 `astrbot`，无需填写 Fish API Key。此时不使用 Fish 音色库，也无法试听 Fish 音色。

## 模型选择

| 模型 | 说明 |
| --- | --- |
| `s3-pro`（默认） | Fish Audio S3 Pro，综合表现最佳，支持配对作用域标签与 S3 Pro 高级参数 |
| `s3-pro-free` | S3 Pro 免费开发者额度；升级后原 `s2.1-pro-free` 配置会自动迁移至此（Fish Audio 不会自动路由 `s2.1-pro-free`） |
| `drama-3` | 可选高表现力模型，情感张力更强，调用成本更高 |
| `s2.1-pro` / `s2-pro` | 保留的旧版 S2 模型 |
| `s1` | 已弃用，建议切换至 `s3-pro` 或 `s3-pro-free` |

## 哪些回复会转成语音？

| 默认规则 | 处理方式 |
| --- | --- |
| 朗读字数 1～80 | 转为语音；超过 80 字、含代码块或 @ 提及时发文字 |
| 含链接 | 朗读正文，链接以文字附在语音后 |
| 合成失败或超时（默认 30 秒） | 改发文字 |
| 定时任务等主动消息 | `send_message_to_user` 发送的纯文字也按上述规则处理 |
| 同一轮、同一会话重复回复 | 普通回复丢弃重复正文；主动工具调用无法取消，重复时改发文字 |

朗读字数按过滤后的正文计算：一个汉字、一个英文单词或一串数字各算 1，标点、空格、情绪标签及配对作用域标签不计（标签内的朗读正文正常计入）。例如 `[happy] <whisper>晚安，明天见！</whisper>` 算 5 字。

## 控制台常用操作

控制台将**常用设置**与**高级设置**分开展示，搜索可直接定位选项，保存后立即生效。

- **调整语音频率**：降低「短文本转语音的概率」，或调小「语音长度上限」。上限设为 `0` 表示不限长度，不是关闭语音。
- **同时发送原文**：开启「转语音时同时保留原文」。
- **情绪与作用域标签**：开启「自动给大模型加标签使用说明」，可同时使用两类标签：
  - **S2/S3 自由方括号标签**：如 `[happy]`、`[whispering]` 等[情绪标签](https://docs.fish.audio/developer-guide/core-features/emotions)。若普通英文方括号被误删，可将「哪些方括号算标签」改为 `whitelist`。
  - **S3 Pro 配对作用域标签**（7 种）：`<whisper>`、`<emphasis>`、`<soft>`、`<fast>`、`<slow>`、`<stress>`、`<forceful>`，用于精确包裹需要改变语气的片段。
  - 以上两类标签仅在语音合成时保留；在**纯文本回退、同时发送原文、朗读字数统计和语音记忆**中，插件会自动剥离标签本身，同时完整保留标签内的朗读文字。
- **让模型记得说过什么**：语音记忆按聊天保存朗读文本，默认每个聊天最多 30 条，保留 7 天。引用语音或提到「语音」「声音」时，插件会为本轮对话补充相关内容。不希望写入磁盘可关闭「保存到磁盘」。

## S3 Pro 高级参数

以下 S3 Pro 参数均已原生接入控制台与 AstrBot 插件配置，无需手动拼接 `extra_body`：

- **`latency`（延迟模式）**：默认 `balanced`，可选 `balanced` / `low` / `normal`。在 `s3-pro-free` 上选择 `low` 会自动回退为 `balanced`。
- **`language`（语言提示）**：可选 BCP-47 语言标签（如 `zh-CN`、`zh-TW`、`ja`、`en`），用于上下文感知的文本规范化；对纯汉字日语显式指定 `ja` 尤为有效，留空则自动检测。
- **`normalize_loudness`（响度归一化）**：对应 `prosody.normalize_loudness`，默认开启（`true`），让不同语音片段音量更一致。
- **`quality_guard`（质量保护）**：可选开关，开启后向请求附加 `features: ["quality-guard"]`。
- **`pronunciation_dictionary`（发音词典）**：支持填写 JSON 对象或数组，可使用 Fish Audio 服务端托管的发音词典，或直接配置内联别名 / 音素规则。

> **参数说明：** `temperature` 和 `top_p` 仅对旧版 S2 模型（`s2-pro` / `s2.1-pro`）生效；在 `s3-pro` 与 `s3-pro-free` 上由服务端自动托管，无需手动调节。

## 排查问题

在 AstrBot 日志中搜索 `[fish_tts]`。如果试听正常但聊天只发文字，先检查流式输出、长度上限、触发概率和「跳过的平台名」。

- `401`：检查 API Key；使用代理时确认转发了 `Authorization` 和 `model` 请求头。
- `402`：检查 Fish 账户余额和所选模型的可用额度。
- `429` / `503`：接口限流或繁忙，默认额外重试 1 次。

## 更新日志与升级说明

### v4.1.0（Fish Audio S3 Pro 升级）

- 默认模型升级为 `s3-pro`，新增 `s3-pro-free` 与可选的 `drama-3`，保留 `s2.1-pro` / `s2-pro`，标记 `s1` 为弃用。
- **免费模型自动迁移**：因 Fish Audio 不会自动路由旧版 `s2.1-pro-free`，插件在加载旧配置时会自动将 `s2.1-pro-free` 迁移为 `s3-pro-free`。
- 完整支持 S3 Pro 7 种配对作用域标签（`<whisper>`、`<emphasis>`、`<soft>`、`<fast>`、`<slow>`、`<stress>`、`<forceful>`）的提示注入与文本剥离。
- 控制台与配置原生支持 `latency`（默认 `balanced`）、`language`、`normalize_loudness`、`quality_guard`、`pronunciation_dictionary` 等 S3 Pro 高级参数。

### 从 v3.8 升级

先备份插件配置和 `data/plugin_data/astrbot_plugin_fish_tts/`，再覆盖安装并重载。音色库和语音文字记录无需迁移。旧设置 `fish_advanced.cache` 不再生效，旧 `tts_cache` 目录不会自动删除；确认旧版本停用后，可单独清理该目录。

[MIT 许可证](LICENSE)
