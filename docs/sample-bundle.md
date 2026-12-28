# 从已归档的数值表导出样本

若同一工况对应多个规则网格点，可从此处导出的文件直接进入[场代理建模接口](field-surrogates.md)。样本导出和验证本身不依赖 PyTorch。

本地源码入口 `navifield.sample_bundle` 读取一个已完成的 evidence capture 运行。适用数据包括外部发表资料 `external_publication` 和外部仿真结果 `external_simulation`。Open 保存来源、逐行导出和重开核验。数据作者、文献版本、列量义和单位由归档者声明。原件哈希用于核对归档后字节的一致性。

## 准备 capture

在项目内准备 UTF-8 CSV，可带 BOM。在现有 evidence capture 请求的 `files` 中用 `sample_table` 标记唯一的样本 CSV。用其他明确的 role 登记支持该表的原件，例如工作簿、提取说明或校核表。每个文件均按 capture 接口给出项目相对路径和 SHA-256。保留 capture 所需的 `producer`、`input_versions` 及实际工况。

在 capture 的 `conditions.sample_spec` 中登记以下十个字段。本例量、单位和文件均为合成示例。

```json
{
  "dataset_id": "synthetic-flow",
  "source_kind": "external_publication",
  "source_version": "table-revision-1",
  "citation": "Synthetic example, Table A",
  "scope": "Single geometry at fixed inlet temperature",
  "features": ["speed", "time"],
  "target": "power",
  "reference": "measured_power",
  "units": {"speed": "m/s", "time": "s", "power": "W", "measured_power": "W"},
  "group_by": ["speed"]
}
```

缺少独立参考列时，令 `reference` 为 JSON `null`，同时从 CSV 和 `units` 中省去该列。`group_by` 为特征的非空有序子集。表头逐名匹配，允许改变 CSV 列顺序。特征、目标和参考各占独立列。每个特征向量对应一行，保留原始数字字符串与 CSV 行号。同组各行使用相同的组坐标写法，例如统一使用 `2`。空值、额外列、非有限数和超出双精度范围的值会被拒绝。

## 导出与核验

将 `conditions.sample_spec` 复制为 `spec.json`，补上 `csv_path` 和 `csv_sha256`。从对应运行的 `evidence show` 取 `sample_table` 的 `path` 和 `sha256`。路径形如 `result/r001/captured/001-data.csv`。

```powershell
py -3.12 -B -m navifield.sample_bundle export --project .\project --run-id r001 --spec .\spec.json --output .\samples.json
(Get-FileHash .\samples.json -Algorithm SHA256).Hash.ToLowerInvariant()
py -3.12 -B -m navifield.sample_bundle verify --project .\project --bundle .\samples.json --sha256 <预先从交付方取得的小写摘要>
```

在 Open 增量工作树下运行，或把其根目录加入该进程的 `PYTHONPATH`。接口随本次源码提供。导出目标须为新文件。对照时从可信交接记录取得预期摘要。核验端用同版本导出器从当前项目重开运行，核对回执、全部归档文件、声明和每行数值，再比对完整导出物。带入其他运行的路径、不同项目的同名运行、修改过的导出物和被替换的归档原件均会使核验失败。

Python 调用为 `export_bundle(project: Path, rid: str, spec: dict, output: Path)` 与 `verify_bundle(project: Path, bundle: Path, expected_sha256: str)`。两者成功时返回完整样本字典，校验失败抛出 `ValueError`。导出物包含 `navifield.sample-bundle/1`、项目和运行身份、原样 spec、原件清单、归档回执摘要、Open 版本，以及带行号的数值字符串。证据说明数据经该项目登记。论文与原表之间的抄录准确性及科学有效性仍需独立核对。
