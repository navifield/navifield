# 按项目续做课题

在新会话中运行一次。显示的运行号和证据编号按目标显式绑定。整份项目移动到另一目录后使用新路径。

```text
navifield continue show --project DIR
navifield continue show --project DIR --json
```

每行包括当前状态、可复用性、缺项、最小下一步和原始位置。JSON 还返回数值、单位、条件核对、来源摘要、关联历史及依赖。输出中的“可复用”指所列计算原场或表可继续用于该项工作。只有 verified 表示本次对照在记录的判据下成立。实时状态取自当前需求和重新打开的归档。切换目录须复制整个项目，包括隐藏的 .navifield 目录。

## 首次建立关联

1. 保存需求 JSON，或用 [需求和方案指南](assessment.md) 的 `assess requirements` / `assess alternative` 生成记录。每个目标填入稳定的 id、object、quantity、definition、unit、region、time、conditions；在 depends_on 列上游目标 ID。需问询的资料列入 unknowns。
2. 运行 `navifield continue init --project DIR` 取得 project_id。已有项目返回原编号，只有评估文件的目录也可以建立项目，运行数为零。用 `navifield evidence show --project DIR --rid r001` 找到正确运行下的 attempts 或 comparisons 及完整 ID。单点参阅[原始记录指南](execution-evidence.md)，多点参阅[两表比较指南](evidence-csv-comparison.md)。
3. 将关联保存为 spec.json，用以下命令登记一次。requirements 与 assessment 是项目内路径。若需求仍只有原话，可省略 assessment、使用空 links；此时先补目标。保存 A 的需求及方案文件，并保留有定位的本地来源，供下次复核。

```json
{
  "project_id": "p_<copy from project>",
  "requirements": "requirements.json",
  "assessment": "assessment.json",
  "links": {
    "g1": {
      "run_id": "r001",
      "evidence_id": "a<copy exact attempt ID>",
      "input_files": {"material": "content/material.json"},
      "reference_file": "content/reference.json"
    },
    "g2": {"run_id": "r003", "evidence_id": "c<copy exact comparison ID>"}
  }
}
```

```text
navifield continue bind --project DIR --spec spec.json --json
```

省略无结果目标的链接，它仍显示在进度里。输入文件和另行指定的参照均为可选。input_files 的键要对应运行归档中的 input_versions 键，值为项目中现在要用的输入文件。给出此项即逐次核对文件摘要。单点 reference_file 的内容须等于原 attempt.reference 的完整 JSON 对象。多点 reference_file 为所选实验表，按字节与所选比较的参照摘要核对。省略 reference_file 时，仍采用归档内该条证据的参照。项目侧应给每个需要跟踪更新的外部参照或输入指定明确位置。

**单点**的目标 id、quantity、definition、unit、region 对应归档目标的 id、quantity_id、definition、unit、region。**多点**的 quantity、unit、region、time 对应模拟和参照的 quantity、unit、location、statistic。目标 conditions 逐项对照留存的工况及原始绑定。使用该次读数的准确字段、范围与时刻，工程师负责核对私有模型的物理意义。来源缺失、无法核实的量或条件、未配齐、只描述差异及超差，分别保留。

## 更新资料

- 只变参照时，在原运行下用现有场/计算表和新参照生成一条新的 `evidence record` 或 `evidence compare`，再登记新 ID。原证据的来源和原编号可继续查。历史单点缺参照时可按原规则使用 retry_of。
- 修改需求中的工况或目标定义后直接 `continue show`，查看哪些目标及下游需要重审。仍可复用的无关目标会单列。完成对新工况的工作后，登记属于新工况的运行及证据。若另一目标正在等待重审，保留它原来的链接即可。
- 来源摘要不符时，根据回执的路径先找回对应版本。归档输出的数值与它用于的历史结论保存在原运行。新进程只读取资料，历史运行的执行许可不授予另一次试算；如需新的计算，向用户提交具体方案并单独确认。
