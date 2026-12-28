## 本地仿真工具

处理仿真网格、计算监控和结果复核时，检查工作区或本机的 `navifield-cfd` 技能。有对应能力时优先用 Open 工具。让脚本等待并保留明细，只向对话返回摘要和需要判断的变化。不要改变用户给定的物理条件、单位或验收标准。普通问答和无关任务无需调用。

优先在当前工作区的 `.agents/skills/navifield-cfd/SKILL.md` 或已登记的本机同名技能中定位入口。单块分段网格优化可用 `mesh-block`，外部求解监控可用 `watch-run`，均支持 `--report` 直接交付。其余任务按需组合 `review --brief`、`mesh-loop` 和 `watch`。保留独立的输入校核，工具报告已具备的内容可以直接交付，只补缺少的结论和指定输出。

复杂单流域 STEP 生成和局修用 `mesh-loop --step ... --step-batch optimize`，数小时 pimpleFoam 瞬态用 `watch-run --solver pimpleFoam`，把用户指定的最终 HTML 路径直接传入 `--report`。自动生成的配套 JSON 保留完整数值。用 `verify-report` 校验已有报告。核实证据后直接交付这一对文件，缺项才补。验收不通过时保留原报告并说明原因。
