# 长任务执行模型补充

这套 skill 在原有“防 transcript 膨胀”之外，新增了一个可复用的长任务执行骨架，核心是四个对象：

1. `goal`：要达成什么
2. `criteria`：什么叫达标
3. `state`：当前做到哪里了
4. `terminal_status`：为什么结束

推荐所有长任务都输出统一状态文件，至少包含：

```json
{
  "goal": "导出 2025 全年订单",
  "criteria_signature": "sha256:...",
  "attempts": 3,
  "consecutive_failures": 0,
  "terminal_status": null,
  "last_result": {"items": 240, "done": false},
  "criteria_report": {
    "passed": false,
    "reason": "criteria_checked",
    "details": {
      "done": {"expected": true, "actual": false, "passed": false}
    }
  }
}
```

## 推荐目录

- `scripts/goal_loop.py`：可复用执行 helper
- `scripts/cli.py`：状态查看 CLI
- `templates/long_task_runner.py`：可直接改造成自己的批处理脚本
- `data/batch_state/`：状态与断点续传文件
- `data/batch_output/`：中间结果与最终结果

## 推荐用法

1. 先定义 goal
2. 再定义 criteria
3. 每轮结果落盘
4. 对话中只读取状态和最终结果
5. 中断后优先 `resume=True` 恢复，而不是重新跑
6. 如果状态已经进入终态，`resume=True` 应直接返回缓存结果，不重复执行
