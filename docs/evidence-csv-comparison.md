# 两份 CSV 的多测点实验对照

把计算与参照两张 UTF-8 CSV 放在同一项目中，例如 `content/model.csv`、`content/measurement.csv`。每张表需要表头，以及能唯一标识测点的文本列。客户助手可在本地从原场、公开数据或仪器导出 CSV。请保留上游原件，在 `source` 说明来源、版本、原列、提取步骤以及另存表的行号如何追溯。合表拆列时说明共同文件和两列的不同出处。

保存以下内容为 `comparison.json`，把两个源各自的列名、工况、物理量及定义换成实际资料。路径相对于 `--project`。先分别从两侧核实定义，再填写一致的口径。摘要由程序从实际文件计算。每一侧可加 `originals`（上游原件的项目相对路径数组），一起保留并校验。例如 `"originals": ["content/run-data.json"]`。可用 `source_columns` 列出需逐点保留的原表行号、场单元号或其他来源列。可在任一侧额外给出预期的 `sha256`。

```json
{
  "simulation": {
    "path": "content/model.csv",
    "source": "计算记录 S1，静载输出，第 4 列",
    "columns": {"id": "gauge", "value": "u_y"},
    "quantity": "竖向位移", "unit": "mm",
    "location": "测头中心，竖直向上为正", "statistic": "静载保持结束时的值",
    "conditions": {"load_N": 40, "setup": "A"},
    "point_fields": {"测点横坐标 mm": "x_mm"}
  },
  "reference": {
    "path": "content/measurement.csv",
    "source": "位移计导出 M1，校准单 C2，第 2 列",
    "columns": {"id": "sensor", "value": "reading"},
    "quantity": "竖向位移", "unit": "mm",
    "location": "测头中心，竖直向上为正", "statistic": "静载保持结束时的值",
    "conditions": {"load_N": 40, "setup": "A"},
    "point_fields": {"测点横坐标 mm": "position"}
  }
}
```

```powershell
navifield evidence compare --project . --request comparison.json
navifield evidence show --project . --rid r001
navifield evidence report --project . --rid r001
```

首条命令只归档已有数据，返回实际 `run_id`、两侧 SHA-256、逐点读数和报告路径。直接在浏览器打开返回的 `report/<run_id>/execution-evidence.html`。两个图及全表已嵌入 HTML，旁边按比较编号保存 `points.csv`、`overlay.svg`、`deviation.svg`。完整搬移项目可保留源文件链接，重跑后两条命令会重新核验原件、归档和运行身份。已经导出的 HTML 显示生成时的结果。

## 用已有运行号

用 `evidence show` 查看 `sources`、`run.inputs` 里的实际项目相对路径。把计算端 `path` 改为该列表中的路径，加 `--rid r001` 再 `compare`，比较将追加到 r001。参照可用项目中的另一张 CSV，也可在 `reference` 中指定 `"run_id": "r002"` 和 r002 的归档路径。多次对不同参照执行，每次有独立的比较编号。已有单点 `record` 的历史和校核仍可用 `show/report` 查看。

## 判断与复核

- 逐字匹配点号，保留前导零、大小写与空格。点号重复或空白、缺映射、定义冲突、无效数值均会给出错误。两表中实际存在逐点位置、时刻或工况列时，在两侧的 `point_fields` 映射同一字段，逐点核对其原始文本。标量 `conditions` 与上述共同定义由提供数据的人核实。程序不进行单位换算或坐标插值。
- 返回两侧总数、单边点号、逐点原值及对应的 CSV 起始行、值列。每个匹配点等权。差值为计算减参照；有符号相对差分母取参照绝对值，零参照留空。最大绝对差并列时列出全部点号。
- 无容差时状态为 `descriptive`；缺点为 `partial`，只统计交集。无交集为 `no_matches`。有合适的独立参照和约定的逐点容差时才填写顶层 `abs_tolerance`（数值）和 `acceptance_basis`（依据）。完整配对时输出 `within_tolerance` 或 `outside_tolerance`。来源的局限或名义工况近似写在顶层 `limitations`。观测对象不一致时应补充资料或重新提取。报告保留两侧原始声明供复查。
- 两侧若使用相同字节和同一读数列，即使使用不同点号列或文件名，也会拒绝提交。同一表格内独立的计算列和测量列可以显式配对。逐点绝对容差含边界，容差判定和最大差并列按 CSV 原始十进制读数计算。
- 新提交的工况由两端显式声明，见每侧的 `condition_binding`。`declared` 表示来源于本次声明。选择已有运行的归档表时，`matched` 表示提交字段和值与运行留存声明一致。不同名、遗漏或新增的字段列入 `omitted_run_fields` 和 `unbound_fields`，对应比较状态为 `conditions_unverified`，算术结果另见 `numeric_status`。补齐两侧字段及单位后可用同一运行重新比较。已知同名字段冲突时拒绝提交。
- `compare` 退出码 0 表示已记录比较，包含部分配对。退出码 1 表示未配对、超差或工况待核对，退出码 2 表示请求或提交失败。`show/report` 正常读出历史后可返回 0，须继续查看目标比较的 `status`。封存文件损坏时，能读取的同运行比较仍会列出，运行标为 `integrity_error`，返回 1。运行自身身份或收据无法核验时返回 2。

## 更新一份参照并保留历史

1. 先用 `evidence show --project . --rid r001` 找到原比较 `id` 及 `sources.simulation` 的归档 `path`、`sha256`。如果还有另一份独立对照，记下它的比较 `id`。
2. 将更新后的参照保存到项目。原路径内容变化或外部工作副本缺失后，旧比较为 `source_changed`。`source_changes` 同时给出封存及当前摘要，缺失时当前摘要为空。原表能从归档读取时，`archived_comparison_status` 和表中数值均对应封存版本。归档文件或记录摘要损坏时，该比较为 `integrity_error`，无法提供可用数值。历史同源同列自比显示 `invalid_reference`。
3. 新请求的 `simulation.path` 和 `simulation.sha256` 使用上一步核对的归档计算表。`reference.path` 指向新的参照，若填 `reference.sha256`，请使用新版本摘要。运行 `evidence compare --project . --rid r001 --request revised.json`，在同一运行下取得新的比较 `id`。该命令只比较已有数据。再用 `show/report` 按编号核验新旧比较及独立对照。
4. 复用时记录项目、`run_id`、比较 `id`、两侧 `sources.*.sha256` 及所用上游 `originals` 的 SHA-256。`integrity.status=verified` 表示封存字节通过核对。原表版本是否仍适用、工况是否绑定、该目标的容差结论分别查看 `status`、`condition_binding` 和参照依据。新记录的 `recorded_status` 是提交时的状态，老记录可能没有此字段。
