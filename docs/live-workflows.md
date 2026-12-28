# 单块建网和外部求解监控

Open 在本地跑循环，把每轮明细和日志留在工作目录。Codex 只需要读取终态摘要。安装与绑定使用 tools/install_codex_review.py 以及已核实的 Astra 工具记录。可选工作区指引通过 --workspace 安装，遇到已有其他指引会停止写入。两项能力均无需企业扩展。

## 通过工作区技能调用

以下为 PowerShell 示例。监控外部作业需先由用户已批准的宿主启动。命令仅读日志。

```powershell
$nf = (Resolve-Path .agents/skills/navifield-cfd/scripts/nf.py).Path
python -I -B "$nf" watch-run --log job/log.simpleFoam --exit-file job/exit.json --fv-solution data/system/fvSolution --interval 3 --stall 300 --timeout 3600 --report check.html
```

可选 --fv-solution 对静态 SIMPLE residualControl 中的 p、U、k 和 omega 逐分量核对末轮初始残差是否严格小于阈值。保留原文摘要，输入改变、字典不受支持、证据不足或任一变量未达标均返回非零。该核对不替代独立的守恒与工程验证。未提供参数时不评价原字典阈值。

停滞门限指迭代或记录进展。调用命令的超时时间需要覆盖实际等待。--events 可附加新建 JSONL 事件路径。文件持续写入时保留同一个监测进程。省略 --exit-file 时只核查日志，process_verified 为 false。--exit-file 指向宿主在日志关闭后原子写入的本地 JSON。使用独立作业目录避免读取旧记录。外部宿主需受信，摘要只用于核对日志内容相符。格式示例如下，摘要占位符由宿主替换。

```json
{"schema":"navifield.job-exit/1","solver_started":true,"exit_code":0,"job_empty":true,"check_mesh_ok":true,"cells":1000,"elapsed_s":60.1,"reason":"completed","log_sha256":"填入最终日志的 SHA256 小写十六进制"}
```

监控出现正常 End 后，会在原超时预算内等待退出记录。发现致命错误、停止推进、退出状态异常或摘要不符时返回非零。没有独立核验场量或守恒时，convergence_verified 始终为 false。稳态的迭代号无时间单位。日志示例与其他来源见 [监测说明](watch-native.md)。

## 本地背景网格

```powershell
python -I -B "$nf" mesh-block --dict mesh/system/blockMeshDict --project audit --max-rounds 4 --max-cells 352512 --wall-seconds 600
```

查看预览中的几何、工具版本、质量指标、范围与预算。确认方案后，将预览中返回的 approval_sha256 赋给 $digest，原命令加上以下执行和报告参数。

```powershell
python -I -B "$nf" mesh-block --dict mesh/system/blockMeshDict --project audit --max-rounds 4 --max-cells 352512 --wall-seconds 600 --execute --approve $digest --report grid.html
```

工作区技能始终从已绑定工具链取配置。独立使用 navifield mesh-block 需明确传入本机可信的 --tool-json 绝对路径。仅支持规定结构的分段正交单块。保留完整基线和后续实测记录，一旦达标、没有改进或达到预算即停止。另见 [范围与判定](block-optimization.md)。原生单域 STEP 仍走 mesh-loop --step。

两个入口均生成同名 HTML 和 JSON。为避免覆盖结果，请使用未占用的报告名。CLI 已生成结果时直接交付。若退出状态异常，先看终态记录，再决定是否需要进一步工程复核。
