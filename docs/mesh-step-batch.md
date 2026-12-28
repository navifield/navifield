# STEP 单域网格批次

`mesh-loop --step-batch` 复用已注册的 Windows Astra，要求单个毫米制流体实体。可附同名 `.ports.json`。多域、外部引用及装配件不适用。保持几何、端口依据、工具版本、判据和已批准的分段序列，不绑定场，不调用求解器。

## 调用

已绑定工具的入口可先预览。直接运行 `python -m navifield.mesh_loop` 时须补齐受信的 `--astra-root`、`--astra-python`、`--tool-json`、`--revision` 和需要时的 `--astra-site`。以下为 PowerShell 示例。

```powershell
$batch = @('mesh-loop','--step','.\in\fluid.step','--mode','layered','--divisions','18',
           '--step-batch','optimize','--max-rounds','2','--max-cells','1000000',
           '--wall-seconds','7200','--project','.\work','--report','.\report.html')
python $launcher @batch
```

首次只读，用户确认整批计划后沿用原参数追加 `--execute --approve <approval_sha256>`。工程用至多 90 字符的本机 ASCII 短路径，不含空格，独立于输入目录。每个工程只建一次 `mesh-step`。报告输出同名 HTML、JSON，拒绝覆盖或写进网格证据目录。未装对应终态模板时，`report_error` 保留失败原因和原始网格结论，不要重复建网。

* `optimize` 自动完成可用步骤。首次原生生成包括原始和优化版本的标准及扩展检查。满足条件即停。只有已定位缺陷且 Astra 允许时才对子版本执行一次局部修复和双检。仍失败时仅可使用显式列出的下一分段重建。没有下一分段就结束。
* `once` 每次至多一次同样的原生操作。只有 `status=continue` 才能带原批准摘要、原参数并追加 `--previous <details>` 继续。会核验旧请求、父网格和日志。第一轮即通过时不会要求继续。两种模式各自预览，批准摘要不能混用。
* `layered` 用于支持的复杂曲面。其原生生成内部已有局部调整，保留在 `attempts[].internal_repair`，不会将内部调整当作额外网格作业。单独的分层修复须保留拓扑并验证落盘点位变化。自动分区 `auto` 可用原有扫掠或间隙算法，间隙路线允许 Astra 的局部合并。
* Python 宿主可用 `navifield.mesh_loop.run_step(step=..., project=..., binding=..., mode="layered", divisions=(18,), step_batch="optimize", wall_seconds=7200)`。传入显式注册的完整本机绑定字典，默认预览。执行时提供 `execute=True, approve=...`。另支持 `max_cells`、`max_rounds`、`previous`、`report`。函数返回完整字典，CLI 成功写报告后仅打印摘要。

## 资源和证据

外层 Windows Job 对整棵进程树限 2 逻辑核等效 CPU 配额和 4 GiB 提交内存，串行执行，原 Astra 各阶段时限保留。整批时限含手动等待，最多 18000 秒、12 个网格作业。单元上限最多 100 万，原始和优化网格均在读回时核对，不能预先阻止生成超限候选。不要同时运行多个批次。超限、停滞、证据不一致或进程出错立即停止。

`mesh-step/plan.json` 保留摘要依据，`request-*.json` 和 `round-*.json` 记录各轮操作及复核。原生 Job、命令和原始日志位于 `workspace/meshes/<id>/`，资源峰值与进程树回收记录在 `worker-*/resources.json`。终态为 `result.json`，模式名为 `navifield.step-mesh/1`。超时中断的残缺证据不得作为合格网格。

原门槛含单连通、正体积、最大非正交角 80°、最大偏斜 4、CAD 误差 1% 和原生双检。另核对分组、可用端口候选面积和质心、网格前后端口法向一致性。端口几何核对不能确定物理流向。网格通过也不能证明网格独立性、工况正确或计算收敛。

## 质检未放行时如何读报告

当返回 needs_review 时，先读 reason 和 attempts 中对应轮次。标准和扩展 checkMesh 分别由两份原生日志确认，native_gate 代表工具的综合质量判定。标准日志显示 Mesh OK 时，仍须核对扩展结果、非正交角、CAD 误差及其余门槛。汇总项之间可能重叠，不能把 failed_checks 的长度当成缺陷数。

出现 CAD 面超限时，cad_deviations 按面记录实际角色、原始与优化误差、1% 门槛和可用的面积变化。port_area_changes 单独列实际端口的相对变化。体积超限或连通域不唯一也会明确说明原因。自动调整遇到几何或连通性不合格会停止，未放行的网格不可启动求解。初始生成内部的翻转与优化不增加独立局修轮次。需要独立局修时，必须沿用原始授权、预算与拓扑保护，并保留重验后的结果。

新版展示字段与残差说明改变了报告字节。要复核历史 HTML，请使用生成时的 Open 版本及可信 JSON 摘要。不要再生成一对文件覆盖原件。
