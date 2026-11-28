# ROOM-P1 · 小悠的像素房间

2026-11-29 · Windows 本机 · MyAI V1.7.10 · 本地功能分支 `codex/room-p1`

| 阶段结果 | 本轮证据 |
| --- | --- |
| 房间接入与基础互动完成 | 从 MyAI 标题栏打开非模态房间。原生窗口逐一点击 14/14 个目标，覆盖六种姿势、灯开关和两处观景。 |
| 真实活动只读映射完成 | 已初始化的自主陪伴运行时提供经来源复核的 VirtualWorld 快照。在临时数据库中驱动该运行时，验证计划、进行、暂歇、完成、自由模式缓存及返回跟随时重新取数。 |
| 目标 UI 实测完成 | 实际 Windows Tk 窗口完成连续操作、5 次关闭重开、两档画布缩放。房间可见时，同一聊天会话收到本机 Ollama 回复。 |

[逐目标结果、SQL 来源及模型请求](docs/room_p1/native-ui.json) · [100% 房间截图](docs/room_p1/room-100.png) · [150% 工作姿势截图](docs/room_p1/room-work-150.png)

## 启动与体验

双击本目录的 [体验像素房间.cmd](体验像素房间.cmd)，在 MyAI 主窗口顶部点击 **小悠的房间**。默认进入自由互动。点小悠脚边的空地散步，点白猫玩偶会走到旁边把它抱起来。抱起时原位的玩偶消失，按 Esc 后回到原位。点电脑可以看见她坐在桌后，点床边的灯可切换亮暗。画布获得焦点后可用 WASD 或方向键走动。点击聊天框即可继续打字。右上角的“回到聊天”或系统关闭按钮会关闭房间，标题栏入口可再次打开。

选择“跟随活动”可查看运行时当前活动。有新活动时，小悠会走向对应物品；没有匹配动作时，保留活动标题并待机。点选房间或使用移动键会切回自由互动。需要观察小悠自己产生的活动时，可按 MyAI 原有流程配置文字模型并启用主动陪伴。

启动器优先用项目的 `.venv`，其次用本机研究目录已安装依赖的 Python，最后用 PATH 中的 Python。独立安装可在源码目录创建 Python 3.12 虚拟环境并执行 `.venv\Scripts\python -m pip install -r requirements.txt`。试用数据和偏好保存在 `%LOCALAPPDATA%\MyAI-ROOM-P1\`。首次试用默认连接本机 Ollama 的 `qwen3.5:2b`。房间的图片、移动、动作全部可以离线使用。[启动器实测](docs/room_p1/launcher.json)

## 基线与素材

- 工作目录 `D:\C-Migrated\Documents\ChatGPT\MyAI` 的外层 Git 为无提交的 `master`，已有 R001 研究目录均为未跟踪内容。项目内的 `R001_M0.1/source` 是干净的原生源码仓库，检出 `abc09a7bf07dc4e0e624cafe260d2e0a4e0947f5`，其本地 `main` 同指此提交。已检查源码、工作目录及其上级目录，未发现适用的 AGENTS.md。
- 采用独立工作树 `D:\C-Migrated\Documents\ChatGPT\MyAI\ROOM_P1\MyAI`，从原生应用基线建立功能分支。功能提交为 `185d7e51d8d43371861bbd63b82da95b2b0f053b`。本报告及验证凭据另作本地提交。用 `git log -2 --oneline` 可查看两次记录。
- 原启动链为 `gui.py → ui.app.create_app → MainWindow`。沿用 CustomTkinter、Tk Canvas、Pillow 和项目相对资源目录。本机验证使用 Python 3.12.14、CustomTkinter 6.0.0、Pillow 13.0.0。
- 源文档位于 `E:\MYAI_ROOM_P1_NEXT_STAGE.md`，素材位于 `E:\Xiaoyou_Pixel_Room_v0.1.zip`，解压原件在工作树旁的 `../import/xiaoyou_pixel_v01/`。运行资源位于 [assets/pixel_room](assets/pixel_room)。44 张 PNG 和两个 JSON 逐字节与 ZIP 比对，并核对了原包 SHA-256 清单。三个图集、独立帧及墙面和地板分图均随运行资源交付。[素材指纹](docs/room_p1/assets.json)
- 开工时核对了 M0.6 的 `assessment.json` 和 M0.7 的 `status.json`。两者的准入结论均为 **CONDITIONAL GO**；M0.7 独立盲评为 **PENDING，0/2**。本次工作树从原生应用建立，ROOM-P1 单独验收。

## 实现与数据边界

[主窗口入口](ui/main_window.py) 创建原生非模态子窗口，聊天页面、会话和原有轮询继续运行。[房间窗口](ui/pixel_room.py) 负责局部键鼠事件、画布缩放和生命周期。路径按模块位置解析。原始 PNG 首次使用时解码，Tk 图片在当前视口尺寸下缓存。隐藏时取消帧回调、停止快照采样并舍弃旧任务结果；重开按当前运行时恢复。没有全局键盘监听。

[场景与动作](ui/room_scene.py) 使用 384×256 逻辑坐标、4 像素四邻接 A* 和半径 3 像素的脚底碰撞。角色速度读取配置，以经过时间推进。普通帧为 48×64，锚点为 [24,60]。工作与休息用 posePlacement 改变绘制位置，脚底留在交互点。家具与角色按 sortY 和脚底深度排序，透明像素及地毯允许点选穿透。拿起物品按 actionHiddenIds 和 parentId 隐藏关联图片；合上书本的素材没有显式隐藏表，拾取该书时额外隐藏它自身。动作完成、取消或被替换后恢复显示。灯使用 alternateSrc。首版固定家具布局。

[活动适配](ui/room_activity.py) 从 `controller.proactive_runtime.world` 获取现有实例。在工作线程内用 `query_only` 只读事务调用原有 `world.snapshot(conn)`，保留现有来源、事件投影与隔离规则。可见期间正常采样间隔为 2 秒，切回跟随时请求新快照。只向表现层传递活动身份、标题、目标及灯的期望状态。更新去重忽略无关修订和 due；自由模式的新快照只更新缓存。跟随姿势随权威活动变化，自由姿势展示约 4 秒。房间没有模型、记忆、活动完成或文件任务执行入口。

## 验收记录

| 项目 | 操作与结果 |
| --- | --- |
| A01 入口、聊天 | 从实际标题栏按钮打开房间。在房间可见期间发送合成问候，本机 Ollama 回复已显示为同一会话的持久化气泡。独立启动器另从其他工作目录调用，实际进入 gui.py 主循环并打开房间。 |
| A02 资源与失败处理 | 44/44 PNG 可解码，46/46 运行素材来源指纹匹配。以缺少 scene.json 的目录创建房间可见错误提示，主应用继续完成聊天。 |
| A03 比例与画质 | Windows 本次报告 96 DPI。窗口实测画布为 384×256 与 576×384，分别对应素材 100% 与 150%。已查看两张原生窗口截图，工作姿势的脸部露出桌面和电脑上方。系统显示设置保持原值。 |
| A04 移动与遮挡 | 点击空地后抵达目标，键控移动和四向帧通过。定向测试在每次前进后检查脚底可行走性，覆盖家具前后顺序、非法落点、地毯穿透、工作与休息的物理落点。 |
| A05 目标与姿势 | 14/14 在原生 Canvas 上用实际可见像素命中，并抵达配置的 approach。窗、挂画观景；床休息；书架和两本书阅读；书桌、椅子、电脑工作；植物浇水；茶几和杯子喝茶；白猫玩偶拥抱；灯连续亮灭。逐件落脚坐标和隐藏列表见原始 JSON。 |
| A06 连续与取消 | 连点床和玩偶，最终执行拥抱。Esc 与方向键各自实现中断。定向验证超时恢复原图，关闭重开清空旧动作。 |
| A07 焦点隔离 | 真实 Tk 聊天输入框收到 `wasd`，角色脚底坐标保持不变。聊天发送后的模型回复正常显示。 |
| A08 活动来源 | 计划保持待机；活动开始后执行阅读，due 已过仍维持姿势。同活动仅增加快照修订，路径和动作没有重启。自由拥抱期间缓存更新为浇水，返回跟随前将源改为喝茶，实际执行最新的喝茶。暂歇、完成后清理姿势。未知活动和灯光重复刷新另有定向覆盖。 |
| A09 模型与写入 | 自由互动及跟随活动各为 0 条房间来源的 SQL 变更、0 次模型请求。检查了独立库 54 张表，并按 SQL 调用栈核对来源。自由互动期间产生差异的表为 autonomy_state、proactive_control 和 sqlite_sequence。主动运行时在自由/跟随阶段分别执行 15/11 条变更语句，聊天键入触发 6 条。两个本地 /api/chat 请求均发生在显式聊天阶段，截至回复气泡出现。 |
| A10 生命周期 | 隐藏时帧回调和读取器释放；5/5 次关闭重开，每次初始画布 17 个节点、17 张缓存图、1 个绘制回调。主窗口隐藏后子窗口也停止，恢复后重新绘制。整轮 Tk 回调异常为 0。[主从窗口记录](docs/room_p1/tray-visibility.json) |
| A11 相关回归 | 既有 8 个 unittest 套件 219 项、ROOM-P1 定向 3 项，合计 **222 项通过**，另有 **smoke 1/1 通过**。覆盖原有 UI、VirtualWorld、主动陪伴、生活连续性、会话隔离、桌面可见性、运行时清理和打包。各套件独立离线运行。[计数与审计](docs/room_p1/regression.json) · [逐套日志](docs/room_p1/runs) |
| A12 打包与复现 | 现有发布脚本递归收集源码及资源，运行包附带房间清单。根目录 MANIFEST.json 和 SHA256SUMS.txt 按原仓库约定保留为 V1.7.10 历史包记录。房间文件使用独立资源指纹核对。 |

第一次比较整库前后值时，原生主动陪伴心跳与聊天键入使比较失败。第二次调用栈记录又捕获到清空输入框之后延迟执行的 note_edit。最终复跑保留这些既有机制，按调用来源核对，另对记忆和活动表检查前后差异。早期与最终运行分别保存在工作树旁的 `../evidence/`、`../evidence/final/`、`../evidence/accepted/`。本报告引用最后一次完整原生验收。

## 复跑

在本工作树用 PowerShell 执行。验收脚本自行设置临时数据路径、配置、关闭主动发送和限制网络。带 `--live-chat` 时需本机 Ollama 服务已安装 `qwen3.5:2b`，可见窗口在运行期间接受自动化输入。

```powershell
$py = (Resolve-Path ..\..\R001_M0.1\.venv\Scripts\python.exe).Path
& $py scripts/verify_pixel_room.py --output ../evidence/rerun --live-chat
foreach ($suite in 'pixel_room','ui_foundation','virtual_world','active_companion','life_continuity','session_isolation','desktop_visibility','runtime_cleanup','release_packaging','smoke') {
    & $py tests/run_offline.py "tests/${suite}_test.py"
    if ($LASTEXITCODE) { throw "$suite failed" }
}
& $py scripts/build_release.py --output ../MyAI-ROOM-P1-rerun.zip
```

## 限制与回退

活动标题是自然语言，首版按明确的阅读、休息、工作等关键词映射。未知或匹配多个动作时保持待机；运行时未连上时界面提示状态，仍可自由互动。权威接口在隔离库中以合成活动记录实测，真实模型问候用于验证聊天通路。素材提供静态互动姿势，坐下和起身是切帧。DPI 证据覆盖同一 96 DPI 桌面的两档画布缩放，跨显示器系统 DPI 切换尚未实测。

退出体验版后，照常从原 MyAI 目录启动即可回退，体验数据继续留在专用目录。需要在代码层查看或运行基线时，可使用原干净工作树 `R001_M0.1/source`。本次提交留在本地功能分支。
