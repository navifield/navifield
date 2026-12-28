# 一次生成网格或监测报告

宿主在一次网格检查或日志观察返回后调用 `write_terminal_report`。它只处理传入的结果字典，不另读工程、调用模型、启动求解或等待下一次轮询。HTML 可独立离线打开，JSON 保留完整源记录。终端只需回传简短摘要。

```python
from pathlib import Path
from navifield.terminal_report import write_terminal_report, verify_terminal_report

def publish(result: dict, output_dir: Path) -> dict:
    return write_terminal_report(result, output_dir / "复核.html")

def reuse(output_dir: Path, saved_json_digest: str) -> dict:
    return verify_terminal_report(
        output_dir / "复核.html", expected_sha256=saved_json_digest
    )
```

`output` 可为不带扩展名的文件基名、`.html` 或 `.json` 路径。可通过 `title=` 给出报告标题。若父目录不存在，程序创建该目录。需要在长任务开始前确定双方文件名时，调用 `report_paths(output)` 获取 HTML 和 JSON 路径，不创建文件。

- 以同一份结果和标题再次调用，若两份文件均与预期内容相同，直接返回 `reused=true`，保留文件时间戳。
- 碰到其他文件、内容冲突、只剩一份报告或链接路径时拒绝覆盖。新的测量应使用新的文件基名。避免让单独的 JSON 记录器提前占用配套文件名。
- `navifield.terminal-report/1` 摘要含 `html`、`record`、`source_schema`、`status`、`reused` 及少量观测值。记录中的原状态和终止原因仍决定业务结果。写出报告不会使失败变成成功。
- 返回的 `json_sha256`、`html_sha256` 按各文件实际字节计算。HTML 页脚保留旧版约定，按 UTF-8、LF 的 JSON 正文计算内容摘要。Windows 上正文摘要可能与文件摘要不同。传给校验器的是首次返回的 `json_sha256`。
- 摘要中的 `covered` 说明哪些数据已收入报告，`missing` 说明哪些组未提供。记录了失败结果的项目同样属于已覆盖。监测状态、进程退出、条件检查和工程验证分别判读。不要因为核验失败或存在可选缺项就重跑原生任务、改写主报告或另做一套 HTML。

## 无需重跑的核验

保留第一次返回的 JSON 文件摘要。后续会话使用同一版本和原始文件基名核验，例如在 PowerShell 中运行 `navifield verify-report --report 复核.html --expected-sha256 $digest`。Python 接口若使用了自定义标题，核验时须给出相同的 `title=`。

核验仅读取同名 HTML 和 JSON，根据 JSON 在内存中重建 HTML 并逐字节比对，不打开报告引用的外部工程或日志。两份文件必须完整且与本版输出格式和本机换行约定一致。JSON 上限 32 MiB。残缺、重复属性、修改、重命名、换行转换和摘要冲突均可能使核验失败。失败后保留现有文件，并先核对版本、来源和原始摘要。

`pair_verified=true` 仅说明配套内容一致。`expected_sha256_matched=true` 还说明记录与另行保存的可信摘要一致。未提供摘要时该值为空，同时替换两份相符文件无法单靠配对检查识别。核验过程不认证作者身份，不重新检查原始网格或场文件，也不改变工程结论。

## 工程解释

| 输入 schema | 报告内容 | 证据范围 |
|---|---|---|
| `navifield.mesh-block/1` | 基准与最近已核对网格的单元数、非正交角、偏斜度、体积、权重以及标准和扩展检查 | 仅为背景网格检查。中途退出时，已有指标可能来自前一轮。不能据此推断部件几何保真、网格独立性或求解精度。 |
| `navifield.step-mesh/1` | STEP 与工具摘要、审批和预算、原始与优化网格指标、逐轮修复、缺陷、CAD 覆盖、端口及日志位置 | 分开显示生成阶段的内置调整与另一次局部修复。缺少端口映射时标记未核验。不据网格质量推断物理工况或求解精度。 |
| `navifield.watch/1` | 单个日志、批次快照或样本表的终止事件、监测等待时长及已有测量 | 稳态迭代号、本段记录数、求解器计时各自独立。初始和最终线性残差分列。未给出 CSV 单位时明确标记缺失。 |
| `navifield.watch.batch/1` | 各来源分节列出，每节展示自己的事件和指标 | 不跨文件拼接计数，不把历史快照当作当前运行证明。 |

外部宿主可附带 `process` 对象。支持 `exit_code`、`job_empty`、`elapsed_s`、`check_mesh_ok`、`cells`、`solver_started`、`reason` 和 `log_sha256`，另可在顶层给出布尔值 `process_verified`。这些字段记录宿主的核对结果。监测工具自身保持 `solver_started=false` 和 `convergence_verified=false`。即使外部作业正常退出，仍需按具体工况复核末场、守恒及工程验收条件。

对 `pimpleFoam` 分列物理时刻、记录步数、完整步数、步长范围、Courant 数、执行时间、日志行号和宿主通量。一次时间步可能有多次压力校正，残差表同时显示最近一次线性求解、求解次数和该步最大初始残差。看 `transient_check` 判断所列条件，缺少的项显示未核验。`flow_check` 仅引用宿主给出的场文件校核，连续性累计值不能代替截面流量偏差。时间步精度与实验符合程度仍需独立验证。
