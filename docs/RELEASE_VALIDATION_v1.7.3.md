# v1.7.3 本轮验证

43 个离线入口全部尝试：40 个 PASS，1 个 FAIL，2 个 TIMEOUT（每入口上限 40 秒）。这是组合检查结果，不是一次完整套件通过。

- conversation_continuity_test.py：43 个用例中 1 项失败、1 项错误。两项均涉及 semantic_OFF_TOPIC 等独立审核拒绝是否允许被二次规则覆盖；当前实现严格拒绝，旧测试期待放行。需要核对契约与旧测试，未擅自修改。
- novel_share_test.py、virtual_world_test.py：在 40 秒上限内未结束，不能记为通过，也不能仅据超时断言产品功能失败。
- 首次默认临时目录权限故障，改用工作区临时目录；缺失的 tzlocal 只安装到本任务临时目录，active_companion_test.py 补跑通过。
- 禁用 dotenv，阻断 socket 网络连接，使用独立合成数据库；未读取原包数据库，未调用真实模型，未进行桌面人工验收。
- Python 3.14；openai 3.6.0；CustomTkinter 6.0.0；Pillow 12.2.0；python-dotenv 1.2.3；tzlocal 5.4.5（临时测试依赖）。

产品源码保持原 ZIP 字节；只更新公开发布文档、排除规则与清单。连续对话、通知和桌面行为仍待验收。
