# 长时间瞬态监控和交付复用

适用于 Windows OpenFOAM 的外部原生作业。Open 负责跟踪本次日志、读取宿主退出记录、比对证据和生成报告。求解器与强制终止由批准的作业宿主管理。常规稳态和网格命令见 [本地工作流](live-workflows.md)。

## 用一个进程等待

确认目标工况、物理时间、资源与风险后，用已批准的宿主启动一次。为每个作业使用新目录。执行以下命令前，用真实参数替换示例值。

```powershell
$nf = (Resolve-Path -LiteralPath .agents/skills/navifield-cfd/scripts/nf.py).Path
python -I -B "$nf" watch-run --solver pimpleFoam --log run/log.pimpleFoam --exit-file run/exit.json --target-time 0.3 --expected-dt 0.00003 --expected-steps 10000 --max-co 1 --events progress.jsonl --heartbeat 300 --milestone-steps 1000 --timeout 18000 --stall 300 --report report.html
```

- 调用方的等待时限应覆盖整个作业，命令未结束时复用同一进程。心跳和进度只写到新建的事件文件。进程内的检查次数与模型请求次数分开统计。
- 目标、步长用秒。固定步长能逐步检测漏步。变步长时省略固定步长参数，确切步数未知时省略对应参数。未给出的条件会注明证据不足。需要全面验收时核对所有预期条件，不要仅依赖进程退出码。
- 完整步必须具有速度、压力、连续性、Courant 数与计时记录。已识别的 kOmegaSST 还需 k 和 omega。多个压力校正保留末次残差和求解次数。明确区分物理时刻与墙钟。稳态 SIMPLE 的 residualControl 不适用于此判断。
- 遇到日志重启、数值异常、步长不符、未到终点、Co 超限或无进展时检查返回状态和已有原始证据。不要自动启动第二个求解器。若调用进程意外中断，可另选空的事件路径，从本次作业原始日志重新核查已有内容。

## 宿主退出证据

沿用 [job-exit 格式](live-workflows.md)。求解器退出、日志关闭、进程树清空后由受信任的宿主原子写入。监控器核对读取字节与最终日志和宿主记录中的 SHA256。仅校验摘要无法证明提交者身份。

如需验证宿主报告的流量结果，追加 --require-flow。宿主在退出 JSON 加入 flow_check 字段，提供 inlet_mL_min、outlet_mL_min、flow_error、body_flux_error、fields_sha256 和布尔 passed。两项误差均为相对误差。可附上非空 checks 字典记录各项判定。阈值、面集合和单位由案例宿主定义，监控器不假设所有工况流量都相同。宿主结果不能代替独立场量验算。

宿主可给出内部截面流量 body_m3_s、正整数面数 section_faces 和 checkpoints。每帧包含严格递增的 step 与 time_s、fields_sha256，可同时提供最大速度 max_speed_m_s、运动压力范围 p_range_m2_s2 和两项相对误差。程序仅保留约定的数据字段，按保存时刻展示，避免重新摘录。

## 直接交付

从一开始将 --report 指向最终文件名，HTML 和同名 JSON 为一对。先检查 covered、missing、运行状态及工程边界，保留失败证据。未给出的关键指标需单独复核。若需核对文件是否被改动，可将首次返回的 json_sha256 保存至可信记录，随后运行下列只读命令。

```powershell
python -I -B "$nf" verify-report --report report.html --expected-sha256 $jsonHash
```

不提供外部摘要时只能证明两份内容一致。按钮、格式或数值被手工更改的报告不能通过确定性重建检查。版本不同可能导致渲染变化，应使用生成该报告的版本进行校验。历史自定义标题需在 Python 调用时提供同一标题。文件配对完整与网格合格、时间步完整、流场收敛分别判断。


## 长等待的两层时限

宿主负责计算预算和强制终止，监控器负责进度与异常。调用工具的等待窗口只决定何时把控制权交回模型。延长内层脚本超时时间不会自动减少外层等待回合。支持持久命令会话时，复用同一个会话，在工具内部合并无输出等待。遇到错误或进程结束立即返回。详见 [Codex 调用示例](../skills/navifield-cfd/SKILL.md#减少等待回合)。

复盘时要同时统计总输入、缓存输入、输出、命令数和等待调用。报告快照数量可能包含脚本自己刷新的中间版本，不能直接折算为模型输出次数。
