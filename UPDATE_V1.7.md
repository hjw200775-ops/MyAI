# MyAI V1.7 Complete · 源码整合验收

本包是从上传的 `MyAI(1).zip` 恢复的完整源码包，不是增量覆盖包，也不是免安装 EXE。保留原始单一根目录 `MyAI/`。请解压到一个新目录使用，不要继续叠加旧增量包。

## 源码核查结论

本次以实际文件为依据，未采用旧聊天中的“已完成”声明代替检查。上传包包含普通聊天、Vision、文字模型切换以及完整的 V1.7 主动陪伴与后台模块：

| 功能 | 实际源码 |
| --- | --- |
| 普通聊天、准备回复与提交、后处理 | `ai.py`、`ui/controller.py`、`core/presence.py` |
| Vision 与文字 Provider 切换 | `llm/`、`media.py`、`ui/model_selector.py` |
| Presence、持久边界、Topic / Opinion | `core/presence.py`、`core/topic_policy.py`、`character.py` |
| 话题注意力与 Social Drive | `core/topic_attention.py`、`core/social_drive.py` |
| 主动策略、生成与可靠投递 | `core/active_companion.py`、`core/proactive_policy.py`、`core/proactive_generation.py`、`core/proactive_delivery.py` |
| 后台接入与生命周期 | `core/companion_runtime.py`、`core/desktop_lifecycle.py`、`ui/app.py` |
| Windows 托盘与原生气泡通知 | `core/windows_tray.py`、`ui/main_window.py` |

`ui/controller.py` 导入的 `prepare_reply`、`prepare_post_reply_tasks`、`apply_post_reply_proposal` 等均有定义；Presence 的回复提交和主动投递流程均存在。560 处项目内部 from-import 符号解析未发现缺失，172 处可静态解析的直接导入函数调用未发现参数数量或关键字不匹配。这是静态检查的范围，不代表穷尽所有动态调用。

未补造缺失功能，未增加空实现，未禁用现有功能，未改变核心业务和默认开关。

## 本次最小修正

- 统一窗口与应用版本为 `V1.7 Complete · 源码整合验收`，去除旧 `Phase 2 A` 标识；不标记 Stable。
- 更新 README 的旧 V1.6.2 介绍，说明实际 V1.7 功能与验证范围。
- 修正 `scripts/build_release.py`：排除工作证据、运行数据、大小写变体、数据库伴生文件和链接；避免例外模板绕过上级目录排除；密钥报告不回显密钥内容。读取统一版本文件，并保留 `MyAI/` 根目录。
- 同步版本测试，增加 3 项发布边界回归测试。
- 加入本说明及逐文件 SHA-256 清单 `MANIFEST.json`。

## 启动与主动交流设置

1. 新目录中创建自己的 Python 环境，安装 `requirements.txt` 所列依赖，再运行 `python gui.py`。本轮没有联网安装依赖。
2. 云端使用者在本地将 `.env.example` 复制为 `.env` 并填写自己的配置。压缩包只带占位模板；Ollama 需要用户已有的本地服务和模型。
3. 保留原设置：主动陪伴总开关默认为开，但首次告知未确认；Presence 自主交流默认关闭，“仅预览，不发送”默认开启。若要使用自主交流，需要在设置中确认告知、打开“允许小悠主动发文字消息”和“启用自主交流”，再关闭“仅预览，不发送”。发送仍受静默时间、限额、边界和活动状态等策略约束。
4. 原有后台运行、后台主动陪伴和通知默认开启。关闭窗口通常进入托盘；托盘不可用时退回任务栏。彻底退出请使用托盘菜单的退出项。现有本地设置不会随包一起分发，旧用户的设置可覆盖这些默认值。

## 离线验证

- Python 3.14 / Windows 环境，最终 95 个 Python 文件语法通过。
- 原有 26 个离线入口全部通过，累计执行 436 项 unittest 检查；新增发布边界入口 3 项通过。合计 27 个入口、439 项 unittest 检查；部分入口还含独立断言检查，未另算进此数字。
- 使用项目离线入口与独立临时数据库、设置、媒体目录；网络连接被阻断，包括 Python 子进程。未调用真实模型 API。
- 首轮默认系统临时目录受沙箱权限影响，未作为有效结果；改用工作区内临时目录后完成上述测试。
- 测试使用本机已有 OpenAI 3.6.0、CustomTkinter 6.0.0、Pillow 12.2.0、python-dotenv 1.2.3；缺少的 tzdata / tzlocal 使用原上传包的依赖副本，仅供本轮离线检查，不随交付包分发。
- 后台、托盘、通知的测试使用模拟界面与 Win32 接口。本轮未进行真实模型连通性、桌面人工操作或 Windows 原生通知显示验收；其他 Python 版本也未实测。

## 清理与完整性

原包文件排除统计：Git 25、虚拟环境 5646、编译缓存 123、工作证据 23。没有将 `.env`、真实 API 密钥、用户记忆/聊天数据库、聊天历史、日志、缓存或这些目录放入交付包。保留的是源码、合成数据测试、静态资源、依赖声明和项目文档。`.env.example` 只有占位配置。

源包 SHA-256：`c6b8af32b35166935a6134dbce59016088de4b6b4d76c710895c2680037b642b`。

`MANIFEST.json` 列出除自身以外每个文件的相对路径、字节数与 SHA-256，避免自引用。ZIP 的独立 SHA-256 文件覆盖包括清单在内的完整交付包。最终打包后重新读取 ZIP，检查 CRC、路径安全、文件集合、全部逐文件哈希、敏感文件排除和密钥模式；源包 CRC 也已通过。

`docs/` 与 CHANGELOG 中早期阶段的记录作为历史文档保留，当前交付范围以本说明为准。未提交、推送或发布仓库版本。
