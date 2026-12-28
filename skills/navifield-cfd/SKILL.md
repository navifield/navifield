---
name: navifield-cfd
description: 本地 CFD 仿真、网格和时间步敏感性复核、单块网格预算与优化、复杂 STEP 分层建网和局部修复、OpenFOAM 稳态与瞬态、pimpleFoam 长作业监控、日志与 CSV 监测、报告校验。免费 Open 工具通过脚本等待、复核并返回摘要。企业专用求解器与代理模型才需要 Pro。
---

# 本机仿真工具

使用本技能的 scripts/nf.py 作为 $nf，保持当前工程目录。安装异常用 status --brief，参数按需查子命令 --help。

## 终态只交付一份报告

一次把用户要求的最终 HTML 路径传给 --report。命令同时保存完整 HTML 和同名 JSON。读取摘要中的 covered、missing 和状态即可判断覆盖情况。检查现有交付是否一致可运行下列命令。即使工程验收失败，内容完整可信的报告依然可以直接交付。已有记录和检查项应保留原值。按用户要求独立复核，确有缺项时仅补缺失的证据或在答复中说明。避免再写模板、另存中间报告或把整个日志读回对话。

```powershell
python -I -B "$nf" verify-report --report report.html
```

有已知可信摘要时追加 --expected-sha256 $jsonHash。校验报告配对不能替代工程验收。

## 瞬态长作业

使用已批准的宿主启动一次，再用一个 watch-run 进程跟到退出。为调用设置覆盖总预算的超时，命令未退出就继续等待同一进程。不要在对话中按步轮询。按实际工况替换下面的终点、步长、步数、Co 上限、文件及超时。事件日志使用新路径。--heartbeat 的单位是秒，--milestone-steps 是物理步数。

```powershell
python -I -B "$nf" watch-run --solver pimpleFoam --log run/log.pimpleFoam --exit-file run/exit.json --target-time 0.3 --expected-dt 0.00003 --expected-steps 10000 --max-co 1 --stall 300 --timeout 18000 --events progress.jsonl --heartbeat 300 --milestone-steps 1000 --report report.html
```

宿主退出记录须为 navifield.job-exit/1。没有时省略 --exit-file，另核验退出状态。宿主提供流量验收 flow_check 且本题需要时加 --require-flow。变步长时省略 --expected-dt，按实际时间读取结果。区分日志完成、宿主自报与独立工程验证。

### 减少等待回合

长时间的 watch-run 或 mesh-loop 尚未退出时，保留它的执行会话。只需终态时，让本地监控器负责心跳、停滞和超限判断。避免再开命令定时读 progress.jsonl 或求解日志。宿主与监控器的时限仍为已批准的预算。

在提供 functions.exec、tools.write_stdin 和 session_id 的 Codex 环境，可在同一个工具调用中连续等待。将下面的 12345 替换为本次仍在运行的命令返回的 session_id。首行设置 30 分钟的外层等待窗口。若外层返回 cell_id，用 functions.wait 和相同的长等待窗口继续该 cell，不要另开读者。窗口按用户需要汇报的间隔缩短。没有这些接口时，使用当前工具允许的长等待选项。

```javascript
// @exec: {"yield_time_ms": 1800000}
const job = 12345
for (;;) {
  const r = await tools.write_stdin({session_id: job, chars: "", yield_time_ms: 240000, max_output_tokens: 1600})
  if (r.exit_code != null || r.output || r.session_id !== job) {
    text({session_id: r.session_id, exit_code: r.exit_code, output: r.output})
    break
  }
}
```

命令返回非空消息时先处理。连接断开或会话丢失时，先核对现存进程和结果文件。禁止仅因等待失败就重复启动原生作业。等待结束后，根据退出码与报告中的状态分别核对。

## 复杂单流域 STEP

使用配对的 STEP 和同名 .ports.json。先核实毫米单位、流体域、工具、端口、几何和预算，再用 mesh-loop --step 预览。分层模式显式传 --mode layered，--divisions 取已确认的分段数。已获批的整批任务用相同参数和确认的审批摘要执行，一次调用完成适用的局部修复与双检。以实际工况调整参数。已有批准摘要可直接执行。无授权时不能运行原生。

```powershell
python -I -B "$nf" mesh-loop --step data/fluid.step --project work --step-batch optimize --mode layered --divisions 18 --max-rounds 2 --max-cells 1000000 --wall-seconds 7200 --execute --approve $digest --report report.html
```

保留初始网格、内置调整和额外局修的区别。达标时停止。网格合格不能证明场量收敛。

## 背景网格与稳态监控

- 稳态监控也用 watch-run。需要核对 simpleFoam 的末轮初始残差时提供原静态 --fv-solution，否则省略。请区分 End、求解器声明与独立工程验证。
- 单块分段 simpleGrading 背景网格用 mesh-block。已绑定 Astra 时，按预算预览并核对审批摘要。仅在该批次已获确认时使用 --execute --approve，已有批准的摘要可以直接使用。脚本从原字典建网，依据实测指标调外围渐变并双重复检。纵横比按原值严格比较，接近舍入的上升也需保留未达标判定。

```powershell
python -I -B "$nf" watch-run --log job/log.simpleFoam --exit-file job/exit.json --fv-solution data/system/fvSolution --timeout 3600 --report report.html
python -I -B "$nf" mesh-block --dict mesh/system/blockMeshDict --project audit --max-rounds 4 --max-cells 352512 --wall-seconds 600
python -I -B "$nf" mesh-block --dict mesh/system/blockMeshDict --project audit --execute --approve $digest --report report.html
```

## 监控与等待

已登记作业用 wait --project 工程 --rid r001 --timeout 3600。外部日志、无表头数值表、批次状态可一次组合读取，按实际字段选择，列号从 1 起。已有静态文件用 --snapshot。持续等待时只在脚本里轮询，追加到目标样本数后返回一次。混合静态和动态源，用 --until any 在第一个目标达成时检查每个来源的事件。需要全部达标用 --until all。

```powershell
python -I -B "$nf" watch --csv data.csv --value-column 3 --samples 100 --log log.solve --status-json status.json --until any --interval 1 --stall 120 --timeout 600 --events changes.jsonl
```

先核对输入列定义和单位，按需省略来源。--events 要求新文件。续等同一进程即可。样本均值是算术平均。End、心跳或达标不能证明收敛。

## 结果对照与网格核查

```powershell
python -I -B "$nf" review --csv table.csv --group series --left coarse --right fine --keys position --where load=10 --value p --unit Pa --quantity 压差 --project evidence --cases ./cases --mesh-counts --brief --out review.html
```

按表头替换参数。CSV 首列可能有 BOM，另行校验时用 utf-8-sig 读取，--where 可多次指定或省略。仅对照时省略 --cases 与 --mesh-counts。只做输入预检用 preflight --scan ./cases。百分数用 --unit "%" 得到百分点 pp。--brief 仅回传前 12 对，完整 HTML 和同名 JSON 含原值、左减右、最大绝对差和结论边界。--mesh-counts 分列现有 ASCII polyMesh 标签和 blockMeshDict 字典估计，不能代替 checkMesh。可省略 --project，自动在 HTML 旁新建同名 .evidence 目录。可用 --note 加入工程判断。复核后直接交付已有 HTML 和 JSON，若用户另有格式要求，优先从同名 JSON 提取数据，避免重复生成报告。保留原输入，产物写新路径。

## 建网与策略

- 原生 Astra 单域 STEP 已绑定工具时用 mesh-loop --step 模型.step --project audit --divisions 32 --max-rounds 2 预览，未绑定时用 mesh-loop --help 了解参数。预览后核实几何、保护面和预算。用户已确认后才以同一方案追加 --execute --approve 摘要，交给脚本建网、局修、复检。重放 Curve 记录用 mesh-loop --replay 记录目录 --project audit。
- 几何决策用 decision-digest 运行目录，按需加 --request-id 编号 --evidence failure_locations。B/C 级保留人工决定。只在需要企业专用求解器或代理模型时查 pro-extensions。
