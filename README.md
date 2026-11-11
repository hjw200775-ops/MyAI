# MyAI V1.7.10 本轮修复完整包

2026-11-11：本包来自最新独立修复副本，保持 V1.7.10，未发布正式稳定版。首次使用先看 [使用说明](使用说明.md)，记事本可直接打开“使用说明.txt”。本次修复、实际验收结果和未通过项见 [最新交付说明](docs/FINALFIX_20261111.md)。下方旧版本文字和其他历史报告不代表本包已全面验收。

---

# MyAI V1.7.10 主动交互增强版

本包为完整源码验收候选。更新与回滚见 [V1.7.10 更新说明](UPDATE_V1.7.10.md)，验证范围见 [验收报告](docs/V1.7.10_ACCEPTANCE_REPORT.md)。

# MyAI

> **2026-11-01 · V1.7.9 模型切换与会话隔离（交付修订 8）**：切换立即释放旧请求占位；旧模型、旧会话结果不能提交或改变新会话界面；删除当前会话清除选图。证据见 [隔离开发报告](docs/V1.7.9_SESSION_ISOLATION_REPORT.md)。人工验收暂缓，原始数据不操作。

> **2026-11-01 · V1.7.9 长期记忆与角色状态一致性（交付修订 7）**：记忆证据只读路径复核有效期；“说错了”等既有明确更正语法可到达来源校验；保留前4项偏好详情，同时用紧凑状态检查已加载的稳定偏好。最新开发证据见 [一致性报告](docs/V1.7.9_MEMORY_IDENTITY_REPORT.md)。人工验收暂缓，本轮未调用真实模型或读取原始数据。

> **2026-11-01 · V1.7.9 断线与重启连续性（交付修订 6）**：重启按原约定时间处理提醒，区分重试退避时间；未来提醒保留且不被提前。生活规划断线时显示恢复原因并保留活动，按原退避重新构思。证据见 [恢复开发报告](docs/V1.7.9_RECONNECT_REPORT.md)。人工验收暂缓，真实模型未调用，前次交付保留。

> **2026-10-31 · V1.7.9 主动交流与虚拟生活衔接（交付修订 5）**：同一活动有新有效阶段时，旧的未分享意向不再补发；发送前复核阶段，已发送账本保留。普通聊天追问“后来/接下来”时，进展与步骤、结果、想法使用同一条最新事件。开发证据与限制见 [衔接修复报告](docs/V1.7.9_LIFE_SHARE_REPORT.md)。人工验收按用户要求暂缓；本轮未调用真实模型。

> **2026-10-31 · V1.7.9 Ollama 接话修复（交付修订 4）**：修复“不用再问一遍”被误当复述许可，以及近期明确计划被重复询问时间的问题；保留正常新细节、假设和取消/改期的澄清。最新开发与离线证据见 [接话修复报告](docs/V1.7.9_OLLAMA_QUALITY_REPORT.md)。上一交付的启动配置与托盘退出修复保留；本交付没有进行真实模型或 Windows 人工验收。

> **2026-10-31 · V1.7.9 配置与退出修复（交付修订 3）**：启动时检查当前文字模型的缺失/占位密钥，提示从 `.env.example` 准备 `.env`；系统环境变量有效时无需 `.env`。托盘不可用时点击×正常清理并退出。最新修改与定向离线验证见 [本次报告](docs/V1.7.9_STARTUP_EXIT_REPORT.md)。此前报告为历史证据，Windows 人工、真实模型质量与长期运行仍待验收。

> **当前本地版本 V1.7.9：桌面与真实模型验收修复，尚未完成全面人工验收。** 实际结果见 [验收报告](docs/V1.7.9_TEST_REPORT.md) 与 [本机清单](docs/V1.7.9_MANUAL_ACCEPTANCE.md)。本版修复实测发现的结构协议和无依据经历问题，不宣称托盘/通知、真实模型自然度或长期运行已全部通过。

> 历史 V1.7.4：可靠性修复与离线基线。 当前范围与最终验证见 [UPDATE_V1.7.4.md](UPDATE_V1.7.4.md) 和 [测试报告](docs/V1.7.4_TEST_REPORT.md)。下方 V1.7.3 说明为历史状态；本版未进行真实模型或桌面人工验收。



一个正在成长的桌面 AI Companion。

角色：**小悠（Xiaoyou）**

MyAI 不是简单的聊天机器人。它尝试构建一个具备长期记忆、角色状态、情绪与关系模型、图片理解、多模型支持，以及主动陪伴基础架构的个人 AI 助手。

> 当前程序版本号：**V1.7.9，桌面验收修复（待人工验收）**。功能范围、验证结论和使用限制见 UPDATE_V1.7.9.md；启动步骤仍可参考 QUICKSTART_V1.7.md。连续真实聊天和桌面人工验收不在本轮结论中。

---

## Features

### Intelligent Conversation

- DeepSeek API
- Ollama Local Model
- Multi Provider — 文字 Provider 可在 DeepSeek 云端与 Ollama 本地之间动态切换
- 多轮上下文对话

### Memory

- Long-term memory（用户信息记录）
- Memory management（记忆管理界面，支持增删改）
- System Prompt 自动刷新

### Character System

- Emotion state（情绪状态）
- Relationship state（关系状态）

### Vision

- Image understanding（图片上传、分析、消息展示）
- 独立的 DeepSeek Vision 路线，不随文字 Provider 切换

### Companion Core

- `CompanionState`
- Time Awareness（时间感知）
- Proactive Decision（`DecisionEngine` / `ActionReviewer`）
- 自主存在：每 30 秒本地更新交流倾向、好奇与回应反馈；持久保存近期交流意向，不依赖用户输入才推进。
- 动态主动：首次见面生成开场，事件跟进、延续、共同记忆、好奇与闲聊；结合时间、关系、情绪和回应决定表达。
- `AutonomousCompanion` 使用原 `DeliveryService` 事务、幂等与 UNKNOWN 对账；普通聊天、Presence 边界与角色观点机制保留。
- 后台运行、Windows 系统托盘、原生气泡通知；通知点击可返回对应会话。
- 新配置默认启用自主交流、关闭仅预览；首次说明确认前不生成或发送。已有配置中的显式关闭、预览选择继续保留。
- 夜间降频；其他应用和全屏不禁止消息入库，通知另行降低强度。未回复会降低主动频率，连续两条未回应后等待真实输入。
- 完整使用方法见 [QUICKSTART_V1.7.md](QUICKSTART_V1.7.md)。
- User Activity（`user_activity.py`）：用户活动采样
- Event System：`EventLog`（界面生命周期事件）与 `companion_events`（数据库中的共同经历事件）分开保留

### Desktop Experience

- CustomTkinter GUI
- Message Bubble
- Input Panel
- Sidebar 导航
- Memory 页面 / Settings 页面
- Dark / Light Theme

---

## Architecture

```text
UI
 ↓
Controller
 ↓
Core / Services
 ↓
LLM Provider
```

对应到代码：

```text
ui/                     界面层：MainWindow / Sidebar / TitleBar / ChatPage / MessageBubble
 ↓
ui/controller.py        ChatController：串接界面与业务
 ↓
core/ · ai.py · memory.py · settings.py
                        核心与服务：CompanionState / TimeAwareness / DecisionEngine /
                        CompanionRuntime / EventLog，对话流程、长期记忆、用户偏好
 ↓
llm/                    Provider：DeepSeek / Ollama / DeepSeek Vision
```

`gui.py` 是唯一入口，只负责启动 `ui.app.run()`。界面实现全部位于 `ui/` 包，业务逻辑通过 `ChatController` 调用 `core/`、`ai`、`memory`、`llm`、`settings`。

---

## Project Structure

```text
MyAI
├── core/                   Companion 核心
│   ├── companion_state.py
│   ├── companion_runtime.py
│   ├── time_awareness.py
│   ├── proactive.py
│   └── events.py
│
├── ui/                     界面层
│   ├── app.py              应用启动
│   ├── controller.py       ChatController
│   ├── main_window.py
│   ├── chat_view.py
│   ├── message_bubble.py
│   ├── input_panel.py
│   ├── model_selector.py
│   ├── pages.py            Memory / Settings 页面
│   ├── sidebar.py
│   ├── titlebar.py
│   └── theme.py
│
├── llm/                    Provider 层
│   ├── base.py
│   ├── deepseek.py
│   ├── ollama.py
│   ├── deepseek_vision.py
│   └── openai_vision.py
│
├── tests/                  离线测试（模拟 Provider，不发真实请求）
├── scripts/                发布打包脚本（build_release.py，自动排除敏感文件）
├── docs/                   设计文档与发布/验证报告
├── assets/                 资源（角色立绘等）
│
├── ai.py                   对话流程
├── memory.py               长期记忆
├── settings.py             用户偏好持久化
├── companion_loop.py       Companion 循环（DecisionEngine / ActionReviewer）
├── companion_events.py     共同经历事件（数据库）
├── user_activity.py        用户活动采样
└── gui.py                  入口
```

---

## Requirements

- Windows 10 / 11
- Python 3.10+（本包离线验证使用 Python 3.14；其他版本未在本轮验证）
- CustomTkinter

```bash
pip install -r requirements.txt
```

---

## Configuration

复制示例配置并填入自己的 API Key：

```bash
cp .env.example .env
```

```env
DEEPSEEK_API_KEY=your_deepseek_api_key_here
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

`.env` 已被 `.gitignore` 排除，**请勿提交到公开仓库**。

如需使用 Ollama，请先安装并启动 Ollama，并准备一个本地模型，默认服务地址为 `http://127.0.0.1:11434`。可用的 Ollama 变量见 `.env.example`（`OLLAMA_MODEL`、`OLLAMA_BASE_URL`、`OLLAMA_TIMEOUT`、`OLLAMA_KEEP_ALIVE`、`OLLAMA_NUM_CTX`、`OLLAMA_THINK`）。

---

## Run

```bash
python gui.py
```

---

## Tests

测试全部使用模拟 Provider / HTTP，不需要真实的 DeepSeek 或 Ollama 服务，也不会发送真实 API 请求。部分测试需要隔离入口（临时数据库、屏蔽网络）：

```bash
python -m compileall -q .
python tests/run_all_offline.py
```

`tests/run_offline.py` 需要一个目标测试文件作为参数；用同一入口可以运行全部 `tests/*_test.py`。

---

## Roadmap

| Version | Theme |
| --- | --- |
| **V1.6.1** | Companion Foundation |
| **V1.6.2** | Stable — Companion Loop |
| **V1.7** | Desktop Companion |
| **V2.0** | Multimodal AI Companion |

- **V1.6.1 — Companion Foundation**：GUI 组件化重构、Companion Core 基础、Memory / Settings 页面、时间感知与主动行为决策基础。
- **V1.6.2 — Stable（历史版本）**：基于人工验收的 V1.6.1 UI 稳定版本，增量集成 Companion Loop、User Activity、Decision Engine、Action Review 与 Companion Events；保留原 UI 设计，仅在应用入口接入后台循环并更新版本标记。数据库迁移新增 `companion_events` 表与索引，`pending_actions` 增加 `reviewed_ready` / `review_outcome`。**仍未实现真正的主动发送消息，该能力属于 V1.7。**
- **V1.7 — Desktop Companion（本源码包）**：Presence、Topic / Opinion、Social Drive、主动发送、可靠投递、后台运行、托盘和通知。Live2D、语音和桌宠模式不在此次恢复源码的交付范围。
- **V2.0 — Multimodal AI Companion**：多模态理解、语音交互、更完整的人格成长系统。

---

## License

本项目基于 [MIT License](LICENSE) 开源，可自由使用、修改与分发。


> 2026-10-28：V1.7.9 同版本后续验收修复已交付；最新[本轮报告](docs/V1.7.9_FOLLOWUP_REPORT.md)和[人工清单](docs/V1.7.9_FOLLOWUP_MANUAL.md)。51入口1093例离线通过，真实模型质量/人工/长期验收尚未全面通过。


V1.7.9 交付修订9：控制器取消及退出邮箱收尾；本机验证与依赖限制见 docs/V1.7.9_REQUEST_CLEANUP_REPORT.md。


V1.7.9 交付修订10：后台邮箱退出屏障、异常退出释放主动服务锁、Ollama HTTP错误响应关闭。验证与限制见 docs/V1.7.9_RUNTIME_CLEANUP_REPORT.md。


V1.7.9 交付修订11：解决本机SDK测试依赖，补跑视觉/启动配置并测量快速切换线程峰值；业务代码未改。见 docs/V1.7.9_SDK_PEAK_REPORT.md。


V1.7.9 交付修订12：每个控制器最多4个在途工作；达到上限保留输入并提示重试。可选分析忙时跳过，主动任务沿用失败/延后策略。见 docs/V1.7.9_WORKER_LIMIT_REPORT.md。


V1.7.9 交付修订13：并发饱和时保留一份当前有效请求的分析待办，空位恢复后再启动；切换/取消/新输入仍使旧待办失效。见 docs/V1.7.9_DEFERRED_ANALYSIS_REPORT.md。


V1.7.9 交付修订14：设置原子替换对少数Windows访问错误有限重试，持续失败仍保留原配置并抛错。复现及边界见 docs/V1.7.9_SETTINGS_REPLACE_REPORT.md。


V1.7.9 交付修订15：21个入口361例整合离线回归通过，新增6例交互测试；未改业务代码。统一验收清单见 docs/V1.7.9_UNIFIED_ACCEPTANCE_CHECKLIST.md。
