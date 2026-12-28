# 守候 Windows simpleFoam 日志

使用 [watch](watch.md) 观察**本次运行的独立本地日志**。程序可先于日志启动，只读新增内容。它不启动或终止求解，不访问网络，不检查进程。标准输出仅在返回时写一行 JSON。

```powershell
navifield watch --log .\log.simpleFoam --interval 5 --stall 300 --timeout 1800 --record .\summary-01.json --events .\progress-01.jsonl
```

默认根据日志的 `Exec` 行识别 `simpleFoam` 或 `simpleFoam.exe`。无头日志请显式指定 `--solver simpleFoam`，不能凭整数时间或文件名判定稳态。每个文件只含一次启动的日志。对已有日志可加 `--snapshot` 快速复盘，不能据此推断进程仍在运行。

如果启动器能保证**在关闭日志后**写独立退出标记，可加 `--exit-file .\exit-01.json`。每次运行须用新标记路径。该选项仅支持单份日志，监控只检查标记是否存在。检测到标记且尚无结束行或错误时，监控最后读一次日志，包含结尾无换行的 `End`。仍无结束行就返回 `exited_without_end`。即使已观察到 `End`，调用方仍须另查退出码、进程清理和结果文件。

### 调用方式

```python
from navifield.watch import watch_log

code, result = watch_log(
    "log.simpleFoam", solver="auto", interval=5, stall=300, timeout=1800,
    record="summary-02.json", events="progress-02.jsonl",
    exit_file="exit-02.json", snapshot=False,
)
```

Python 接口不打印，返回与单文件命令相同的退出码和字典。`record`、`events` 和 `exit_file` 均可省略。输入和输出必须为互不相同的本地常规文件，路径不得经过目录联接或符号链接。输出文件父目录须已存在。程序启动时独占创建新文件，避免覆盖。等命令返回后再读 `--record` 的完整 JSON。中途进度可查 `--events`，只在进度或状态变化时追加，最后一条包含方程明细。

### 读数与边界

单文件沿用 `navifield.watch/1`，多文件沿用 `navifield.watch.batch/1` 的 `rows`。不同日志可各自自动识别求解器。显式 `--solver simpleFoam` 会应用于所有日志。

| 字段 | 含义 |
| --- | --- |
| `solver`、`axis` | 对原生 simpleFoam，`axis=iteration`。支持以整数 `Time` 标识迭代的稳态日志，不输出物理 `time_s`，不接受 `--target-time`。瞬态日志和 CSV 的秒数规则沿用原命令。 |
| `first_iteration`、`last_iteration`、`steps` | 首末迭代号与实际观察到的不同迭代数。重复编号不重置停滞时钟，跳号会报警。续算时首号可能大于 1。 |
| `residuals` | 当前迭代各方程最近一次线性求解的初残差 `initial`、末残差 `final` 和内迭代次数 `iterations`。最多保留 24 个方程，超限提示 `residuals_truncated`。`max_abs_residual` 为所列方程的最大初残差绝对值。 |
| `continuity` | 同一迭代最新的 `sum_local`、`global`、`cumulative`，按日志原值保留符号。不能直接解读为质量流量或验收阈值。新迭代缺项不会沿用上一轮残差和连续性数据。 |
| `execution_s`、`clock_s` | 日志最近一次 `ExecutionTime` 和 `ClockTime`，单位秒，所属迭代见 `timing_iteration`。缺失项省略。续算时间仅覆盖本次启动。`waited_s` 是监控等待秒数，无法替代求解用时。 |
| `evidence` | `bytes` 是已读取的字节数，`*_line` 是原日志中从 1 开始的行号。可由 `last_iteration_line` 向下复查方程，再检查 `continuity_line`、`timing_line`、`convergence_line` 和 `end_line`。 |
| `alerts` | 包括启动器报告允许系统调用的 `allow_system_operations`、`foam_warning`、`bounding`、`iteration_gap` 和 `no_convergence_marker`。提示保留在结果中，不会单独终止守候。 |
| `reported_converged_iteration` | 仅转录求解器打印的 `SIMPLE solution converged in … iterations`。出现该行后仍等待 `End` 或异常。 |

**退出码 0** 表示看到了目标或完成了快照。`End` 对应 `event=end_marker`。**退出码 1** 表示异常，例如 `fatal`、`reported_nonconvergence`、`exited_without_end`、无迭代即结束的 `incomplete_log`、`time_regressed` 或 `input_restarted`。**退出码 2** 表示参数、文件或格式有误。**退出码 3** 表示停滞 `no_progress` 或超过总等待期限 `timeout`。后两者均不会终止外部进程。

所有返回值均保持 `solver_started=false` 和 `convergence_verified=false`。运行退出码、残差阈值、守恒误差和工程精度需分别核查。

## 长时瞬态 pimpleFoam

Windows OpenFOAM v2606 的单次三维不可压瞬态日志也可使用 `watch`。自动识别 `Exec` 中的 `pimpleFoam.exe`，无头日志须显式指定求解器。以下示例要求固定时间步 30 微秒，末步物理时间至少 1.5 秒。参数用于核验已有求解，不修改算例。

```powershell
navifield watch --solver pimpleFoam --log .\log.pimpleFoam --exit-file .\exit.json --target-time 1.5 --expected-dt 0.00003 --max-co 1.6 --interval 5 --stall 300 --timeout 28800 --events .\ticks-01.jsonl --heartbeat 60 --milestone-steps 5000 --record .\terminal-01.json
```

```python
code, result = watch_log(
    "log.pimpleFoam", solver="pimpleFoam", exit_file="exit.json",
    target_time=1.5, expected_dt=3e-5, max_co=1.6,
    interval=5, stall=300, timeout=28800,
    events="ticks-02.jsonl", heartbeat=60, milestone_steps=5000,
    record="terminal-02.json",
)
```

* `--target-time` 指绝对物理时刻。即使时间标签达到目标，仍需该步有完整证据且日志出现 `End`。提前结束返回 `end_before_target`。未给目标时不产生 `target_reached`，不可推断满足原计划。续算请分文件观察。
* `--expected-dt` 用于固定时间步，逐步比对日志中的 `deltaT` 和相邻时刻差。首步优先核对 `Create mesh for time` 的时间差。既无起点又无显式首步长时返回 `time_step_unverified`，发现不符返回 `time_step_mismatch`。比较只容忍数值舍入，绝对上界为参考步长的千分之一。自适应步长省略该选项。
* 指定 `--max-co` 后，观察到峰值超过限值即返回 `courant_limit`。进程崩溃或非有限数值返回 `fatal`。时间倒退、重复时间、日志截断或重启均需另查。程序不会终止外部进程。
* 长作业可用 `--events` 配合 `--heartbeat` 和 `--milestone-steps`。每次轮询检查一次，按监控秒数写本地心跳，按完整步数跨越指定间隔写里程碑。一次跨过多个间隔只写当前读数，避免生成虚构中间状态。心跳不会重置停滞时钟。最后一条包含完整摘要。建议轮询间隔小于心跳周期。
* 指定 `--exit-file` 后，瞬态正常结束会继续等到退出标记并读完剩余字节。退出后仍无 `End` 返回 `exited_without_end`。`observed_log_sha256` 是本次增量读取字节的哈希。`watch` 单独使用仅检查标记存在性。使用 `watch-run` 还需通过宿主退出记录和关闭后文件的字节核验。

### 瞬态读数

| 字段 | 核验范围 |
| --- | --- |
| `axis=physical_time`、`start_time_s`、`first_time_s`、`time_s` | 网格起始时刻（如有）、首个时间标签、最新时间标签。单位均为秒。 |
| `steps`、`completed_steps`、`last_complete_time_s` | 标签数、通过逐步结构检查的步数、最近完整物理时间。末步中断时可从 `last_complete_step` 复查前一完整步。 |
| `first_delta_t_s`、`delta_t_s`、`min_delta_t_s`、`max_delta_t_s` | 有记录或可由时间差得到的首步、当前及范围。指定固定步长后另报 `expected_dt_s` 和 `dt_verified`。 |
| `first_co`、`co`、`peak_co`、`max_co` | 首步和当前步的最大 Courant 数、全程峰值、调用方显式指定的限值。 |
| `residuals`、`continuity` | 逐步清空。每个方程记录最近一次线性求解的初末残差、内迭代次数、本步求解次数 `solves` 和最大初始残差 `max_initial`。压力多次校正正常。连续性取本步最近的完整三项，保留符号。 |
| `outer_iterations`、`pimple_nonconverged_steps` | 如日志有 PIMPLE 外迭代编号则记录本步最大编号。后者按步统计求解器明确打印的未收敛提示，零次不证明收敛。 |
| `execution_s`、`clock_s`、`timing_time_s` | 最近 CPU 和墙钟计时、计时对应的物理时刻。监控等待时长另见 `waited_s`。 |
| `log_complete`、`target_reached` | 分别检查日志结构与目标时刻。结构检查要求有结束标记和至少一个完整步，每步可读三维速度、压力、Courant 数、连续性与计时。识别到 kOmega 模型时还要求 k 和 omega。缺项返回 `incomplete_log`。 |
| `evidence` | 已读字节数及原始行号，如 `first_time_line`、`last_time_line`、`peak_co_line`、`timing_line`、`end_line`。 |

仅识别所述日志协议。不能单靠日志确认初始场来源、全量场已写盘、工程精度或实验一致性。瞬态不套用稳态 SIMPLE 的残差阈值。
