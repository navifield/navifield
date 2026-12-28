# 单表分组对照 · Comparing groups in one CSV

用 `navifield doctor --task evidence --json` 查看当前安装是否提供 `compare-table`。
这个命令将现有 CSV 中的两组数值逐一配对，复用 [evidence compare](evidence-csv-comparison.md)
保存来源和离线报告。它不会提交求解任务。请先核实两组物理量的定义、位置、单位及统计窗口。

## 例子

将下表保存为 UTF-8 文件 `readings.csv`。这些数值只用于演示。

```csv
mesh,tap,step,p,unit,mode
coarse,001,1,91.0,Pa,steady
coarse,002,1,90.5,Pa,steady
fine,002,1,91.0,Pa,steady
fine,001,1,90.0,Pa,steady
```

```text
navifield compare-table --csv readings.csv --group mesh --left fine --right coarse --keys tap,step --value p --unit Pa --quantity "static pressure" --where mode=steady --project study
```

点号 001 的差值是 −1 Pa，002 的差值是 +0.5 Pa。左组减右组，最大绝对差为 1 Pa。
在已安装该版本的 Python 环境中，`python -I -B -m navifield.local_cli` 可替代命令名。

## 使用范围

- `--csv` 和 `--project` 相对当前工作目录解析，也可指定绝对路径。命令将完整原表的副本及两组派生表保存进项目，随后由已有证据功能归档。外部文件之后的变化不会影响已存快照。请在适合保存原始数据的本地位置创建项目。
- `--group` 用原始文本精确区分两组。`--keys` 以逗号分隔多个列名，保留单元格的前导零与空格。同组键必须非空、唯一。可重复指定 `--where 列名=值` 筛选两组共同工况。若列标题含逗号或需插值，请先生成可追溯的中间表。
- `--unit` 为指定的共同单位，命令不换算单位。若有 unit、units 或“单位”列，默认核对选中行。若该列全为数值数组，则将其视作其他数据，结果明确标注单位由使用者声明。可用 `--unit-column` 指定单位列并强制一致，不匹配时拒绝处理。百分数的加减差以百分点（pp）表示。
- `rows` 含键、左右值、左减右的差值以及原始文件的起始行号，行号从 1 开始并计入表头。报告中“计算”是左组，“参照”是右组，派生表中的 `original_line` 对应原始行。用返回的 `project` 与相对路径 `report` 打开离线报告，也可运行 `navifield evidence show --project study --rid r001` 重新读取，编号以实际返回为准。
- 退出码 0 对应 `descriptive`，只说明配对完整，不能据此推断模型已通过实验验证。退出码 1 表示 `partial` 或 `no_matches`，统计只用配对项，无配对时最大差为空。退出码 2 表示无效请求或数据错误。需要独立参照、容差判定或不同来源的列映射时，使用 [two-table evidence comparison](evidence-csv-comparison.md)。

## Quick reference

Run the example from any folder with the installed CLI. Both paths resolve from the working
directory. Pick two exact group labels and one or more comma-separated key columns. Use
repeatable `--where COLUMN=TEXT` filters for common conditions. Point keys are textual.
Duplicate keys and conflicting unit labels are rejected. With no unit column, the unit is
declared by the caller. The command stores a snapshot of the entire input CSV in the project.
Run IDs can be reopened with `evidence show`. Row numbers refer to the first physical source
line, counting the header. Exit 0 means descriptive coverage, 1 means partial or no overlap,
and 2 indicates invalid input. No tolerance or experimental validation is implied.
