# agent-batch-guard v1.1.0

这次版本把 `agent-batch-guard` 从“防卡死指南”推进成“防卡死 + 可复用长任务执行骨架”。

## 这次版本最重要的变化

### 1. 从原则升级到可执行 helper
新增：

- `scripts/goal_loop.py`
- `scripts/cli.py`
- `templates/long_task_runner.py`
- `references/long-task-execution-model.md`

现在不只是在文档里告诉 agent “超过 5 页就写脚本”，而是提供了统一的长任务执行模型：

- `goal`
- `criteria`
- `resume=True`
- `terminal_status`
- `criteria_signature`
- 状态文件落盘

### 2. 强化了生产稳态

新增稳态能力：

- 原子写状态文件
- 文件锁，避免并发写坏状态
- telemetry：`elapsed_seconds / started_at / ended_at`
- 最小 CLI：`python -m scripts.cli status --state-dir <dir>`

### 3. 修掉了真实会踩的坑

这一版专门对抗了几类容易误判完成的情况：

- 已完成任务被重复执行
- 已终态失败任务被错误继续执行
- `goal` 变化却错误复用旧状态
- `criteria` 变化却错误复用旧成功
- `custom checker` 变化却错误复用旧成功
- 坏 JSON / 坏 state shape / 坏 timestamp 导致 resume 崩溃
- custom checker 脏返回类型导致误判成功

## 当前适合的使用方式

适合：

- 批量采集
- 翻页导出
- 有断点续跑需求的任务
- 希望把中间状态从 transcript 挪到磁盘的 agent workflow

不适合：

- 分布式队列系统
- 多机调度
- exactly-once 严格语义场景

## 验证结果

- `pytest -q` → 21 passed
- 模板脚本可执行
- CLI 状态命令可执行
- 锁冲突、resume、state 污染场景已覆盖
