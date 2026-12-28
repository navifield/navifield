# 一次守候多份本地仿真记录

一个 `navifield watch` 进程可同时观察 1 至 32 份文件。新进度保留在本地，标准输出只返回一行 JSON。命令不启动求解器，不连接服务，不修改输入，始终返回 `solver_started=false` 和 `convergence_verified=false`。

## 一次查看

以下命令查看一份 OpenFOAM 日志、一份无表头表格和一份批次状态。CSV 首列为时间，第七列为待统计的值。

```powershell
navifield watch --snapshot --log run.log --csv series.csv --value-column 7 --status-json status.json
```

文件可来自不同工况。程序按日志、CSV、批次状态的顺序给每个文件编号，同类文件按参数顺序编号。每个文件单独统计，不跨文件拼接数据。历史快照中的 `reported_alive` 只表示生产程序写入时的状态。

## 等到目标或异常

持续观察，任一目标达到时返回。此例的目标分别是日志出现完整的 `End` 行、CSV 达到 80 行、批次完成全部计划。任一文件报告异常或停滞也会返回。

```powershell
navifield watch --log run.log --csv series.csv --value-column 7 --samples 80 --status-json status.json --until any --interval 5 --stall 900 --timeout 3600 --events events-001.jsonl
```

以下示例要求两份日志均达到 0.005 秒。

```powershell
navifield watch --log a.log --log b.log --target-time 0.005 --max-co 1 --until all
```

| 参数 | 含义 |
| --- | --- |
| `--log`、`--csv`、`--status-json` | 可混用、可重复。每份日志只含一次运行。使用独立的本地常规文件，避开网络目录、符号链接和目录联接。 |
| `--snapshot` | 只读取一次，报告已有终点、失败或未完成行，不推断文件是否仍在更新。 |
| `--until all` | 默认等待全部目标。已达到目标的文件仍接受异常检查，停止增长不触发停滞。 |
| `--until any` | 任一文件达到目标即可返回。同一轮先查完所有输入，异常优先。如只想等特定目标，确保其他文件尚未满足各自目标，或单独守候该文件。 |
| `--time-column`、`--value-column` | CSV 共用从 1 开始的列号。时间默认第一列，统计列必须指定且与时间列不同。 |
| `--samples`、`--target-time` | 行数目标适用于 CSV。时间目标用于日志和 CSV，单位秒，相对容差 1e-12。两者并用时，每份 CSV 必须同时满足两个条件。无目标的 CSV 只提供进度及告警，等待全部文件时应指定目标。 |
| `--target-done` | 所有批次共用的已完成项数目标。默认等到计划总数。 |
| `--max-co` | 日志峰值或当前批次报告的 Courant 数超过指定值立即提醒。没有 Courant 数据时无法检查该上限。 |
| `--interval`、`--stall`、`--timeout` | 轮询间隔、各文件独立的停滞期限、总等待期限，单位秒。默认 5、900、3600。最小间隔 0.05 秒。 |
| `--events` | 可选的新 JSONL 文件，记录变化和最终各源摘要。文件必须不存在且与所有输入分开，父目录须已存在。 |

## 如何读结果

单文件保留 `navifield.watch/1` 的顶层结果。多文件使用 `navifield.watch.batch/1`，`rows` 中每项包含 `id`、`kind`、`source` 和 `event`。同名文件用编号区分。`checks` 是本机轮询轮数。需要回查时，用编号与 `after_s` 在事件文件中定位，再查原始文件。

* **日志**报告时间记录数 `steps`、首末时间、最近的 `delta_t_s` 和 `end_seen`。重复时间不增加步数。时间倒退或结束后重新出现时间记录会提示检查。指定时间目标后提前结束会返回 `end_before_target`。
* **CSV** 只读取新增的完整行，忽略空行和以 `#` 开头的注释。时间必须严格递增，所选两列须为有限数。返回 `samples`、`mean`、`last` 和首末时间。均值为所有样本的算术平均，无时间加权。单位和物理定义按生产方说明核对。
* **批次**要求布尔值 `alive`、整数 `done` 和非空数组 `plan`。优先返回 `current_phase`，与启动器的 `state.phase` 不同时另列 `launcher_phase`。仅在固定步长 `state.dt`、`state.end`、`state.steps` 一致且 `time_s / dt` 接近整数时推算 `active_step`。进度比例取 `time_s / end`。`recent_residuals` 是生产程序定义的量，可能仅用于物理收支，不能按线性方程残差解释。

日志和表格按字节位置增量读取，检查文件身份、长度和上次读取位置附近的内容，不保证检测所有原位改写。批次 JSON 可原子替换，按文件变化重新读取。心跳、残差变化以及其他文件的增长不会重置本文件的进度时钟。重启监控后从头读取。

| 退出码 | 判断 |
| --- | --- |
| 0 | 快照已读或观察到目标。多文件事件为 `snapshot`、`target_reached` 或 `targets_reached`。 |
| 1 | 需检查异常或输入变化，如 `fatal`、`producer_alert`、`courant_limit`、`input_lost`、`invalid_status`。 |
| 2 | 参数不合法、数据格式错误或文件不可用。 |
| 3 | `no_progress` 或 `timeout`。 |

上述状态均不能证明数值收敛、物理正确性或实验精度。
