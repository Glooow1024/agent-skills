# Frontier tracker | 前沿论文采集器

通用无额外依赖的 Python 采集器。实际实例 JSON 及运行文件位于用户目录，项目文献阅读协议由项目保存。

入口 python collect.py --config <绝对路径>，可选 --days 30 扩大回溯。使用 arXiv Atom API 和 OpenAlex Works API 获取元信息，按配置关键词权重筛选，候选 JSON 包含来源状态、日期、作者、机构、摘要与主题分数。每次 arXiv 检索之间至少3秒。若来源请求达到条数上限标记 possibly_truncated。模型进一步查文献原文并决定推荐，采集器不调用模型。
reviewed.json 保存已深入处理的标题 key / 文献 id 列表，采集器只读，确保报告实际落盘后才由发布方更新。health.json 记录实际来源状态，来源全部失败返回非零。候选文件、每日运行快照和健康文件均写后原子替换。服务无需常驻。daily.py 是完整任务入口：Windows 计划任务或 Orbit 调用，读取用户配置，利用已有 Codex CLI 登录独立运行只读模型会话（实时网页检索、结构化审稿结果），由脚本确定性地更新周文档、导航及发布回执。每天使用独立日志和候选快照，已发布日期直接跳过。有并发时通过本机文件锁排重。

配置 notification_config 时，引用已有消息桥接私密配置，正式周报发布后调用共享 notify.send 向已授权群发送简短摘要和链接；按日期记录 notification-YYYY-MM-DD.json 和发送文本，幂等键稳定。实际发布与消息送达分别验核，发送失败返回非零便于计划任务重试。

## 安装与独立接入（Windows）

1. 安装 [Orbit](../../task-center/README.md)，登录本机 Codex CLI。确认现有知识库目录和索引 Markdown 已建立。
2. 将 [实例模板](../../examples/frontier-tracker.json)复制到 `%USERPROFILE%/.orbit/instances/<ID>.json`，替换实际绝对路径、研究主题/权重、候选分配、已知目录、学术渠道和团队。只有明确授权已有消息桥接目标时才填写 notification_config；默认 null。每个实例使用唯一 runtime 和 ID。
3. 在 PowerShell 执行以下示例（填入真实配置路径，时间为本机时区）。先使用 `-Check` 校验，不登记或启动；确认计划后去掉 `-Check`，安装会登记 Orbit 并启用每日计划，但不立即启动；已有 ID 同时加 `-Replace`。

```powershell
.\services\frontier-tracker\install.ps1 -Config 'C:\Users\Example\.orbit\instances\example-frontier.json' -Id example-frontier -Project Research -At 08:00 -Check
```

4. 在 Orbit「前沿追踪」查看状态和周报，或在任务计划程序查看 `Orbit-Frontier-<ID>`。手动“立即运行”调用完整流程，已发布日期直接跳过或补齐缺失通知。用户需保持登录及联网，独立 Codex CLI 使用现有账号授权；不依赖固定聊天或 Codex 桌面窗口。
5. 定时任务设置错过后补跑、失败间隔10分钟最多重试2次；并发执行通过锁排重。任务失败状态及模型日志保存在 runtime，发送成功与文档发布分别记录。

`review_prompt.md` 和 `review_schema.json` 为独立模型筛选契约；研究领域及偏好由实例配置传入。`collect.py` 可脱离定时任务单独刷新候选。`daily.py` 负责批次调度、结构化结果写入和通知。知识库 Skill 提供推荐与归档约定，Orbit 负责展示调用与本地调度接入。

## 验证

在仓库根目录运行 `python -m unittest discover -s services/frontier-tracker -p "test_*.py"`，覆盖年界周归档、重复日发布及通知幂等和失败重试。测试使用临时目录与模拟发送，不唤醒真实聊天。
