# MyAI

> **本次发布候选：v1.7.3 开发快照（预发布）。** 原上传包已清理运行数据，并重新核对清单；离线检查存在未通过与超时项目，连续真实对话未验收。当前实现、验证限制和下一步以 [RELEASE_NOTES_v1.7.3.md](RELEASE_NOTES_v1.7.3.md) 为准。旧交接文档中的测试数字仅作历史记录。

> 本包是 **V1.7.3 Cursor 完整源码开发快照（未验收）**。不是增量包，也不是已完成的正式版。先读 [CURSOR_HANDOFF.md](CURSOR_HANDOFF.md) 和 [本次交接说明](UPDATE_V1.7.3_HANDOFF.md)。后文保留原功能与历史使用说明。

一个正在成长的桌面 AI Companion。

角色：**小悠（Xiaoyou）**

MyAI 不是简单的聊天机器人。它尝试构建一个具备长期记忆、角色状态、情绪与关系模型、图片理解、多模型支持，以及主动陪伴基础架构的个人 AI 助手。

> 当前程序版本号：**V1.7.3，接话结构修订开发版**。普通聊天、Vision、模型切换、虚拟世界、主动交流和后台/可靠投递等源码保留；连续自然对话验收仍未通过。启动步骤可参考 QUICKSTART_V1.7.md，当前开发任务以 CURSOR_HANDOFF.md 为准。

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
