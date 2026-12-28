# 物理量接口检查

将生产方实际输出与消费方要求写在同一个 UTF-8 JSON 文件，再执行以下只读命令。

```text
navifield assess interface interface.json
```

Python 调用为 `from navifield.quantity_interface import check_interface`。传入解析后的 JSON 对象可取得相同的判定。工具根据声明的元数据检查交接条件。客户 agent 用 `source` 和 `evidence` 回查原文、配置及结果文件，并在项目中保留同一份判定记录。

## 输入

每端都应给出以下字段。能使用同一份稳定标识时应复用它，并将独立软件名、版本、读回变量及原文标注留在各自的 `source` 中。字符串会去掉首尾空白。物理定义和项目标识按原值比较。

| 字段 | 写法和比较口径 |
| --- | --- |
| `quantity_id`、`definition` | 规范量标识及共同的物理定义。写清计算量的物理含义，例如比例的分母或应力的物理定义。形态、区域、时间和参考零点放在下列字段。不同软件变量须先核对物理定义，确认等同后才能改用共同标识。 |
| `dimension`、`unit` | 量纲用常用英文名称（如 `force`、`pressure`、`temperature`、`dimensionless`）或 SI 基本单位指数对象（键为 `kg`、`m`、`s`、`A`、`K`、`mol`、`cd`，省略的指数为零）。无量纲单位填 `1` 或实际表示，例如 `%`。每端的单位和量纲都要相符。 |
| `rank`、`basis` | `scalar`、`vector`、`tensor`，也可填整数 `0`、`1`、`2`。基准写清数据承载方式、离散或抽样定义，例如 `cell_average:mesh-rev-2` 或 `point:probe-03`。 |
| `frame`、`orientation` | 坐标系和方向约定。对无方向的标量，可填 `not_applicable`。分量、法向及正负号等约定须写明，例如方向用 `outward`，坐标系用 `chamber-frame-v2`。 |
| `region` | 用项目内可重查的几何、实体、边界、采样集合或数据域标识，注明需要的版本或空间范围。全局量也需用能定位的模型或区域标识。 |
| `reference` | 零点、基准或差值定义，如 `gauge:lab-barometer`、`absolute:vacuum`。量在定义上没有参考状态时可填 `not_applicable`。压力、绝对温度、电势等有基准的量须写明。 |
| `time` | 已确认的稳态用 `"steady"` 或 `{"kind":"steady"}`。瞬时点用 `{"kind":"instant","statistic":"instantaneous","clock":"trigger","at_s":0.5}`。历史和统计量用同样的 `clock`，`kind` 分别填 `history` 或 `summary`，给出 `statistic` 和以秒为单位的 `window_s`，例如 `[0,2]`。频域网格用 `{"kind":"frequency_grid","grid_id":"grid-rev2"}`。两端的统计权重、采样约定及窗口应一致，或有明确转换。 |
| `operating_state` | 两端使用的同一工况定义或能回查的共同工况标识。可用包含参数和修订号的对象。仅对不随时间或工况变化的 `design_parameter`、`material_property`，相应字段可以填 `not_applicable`。 |
| `source` | 每端各自的来源定位，例如软件手册页码、配置条目、结果路径、变量名和版本。两端可以不同。 |

自由文本时间备注可保留在需求或来源证据中。接口检查只接受上述时间类型，或符合适用条件的 `not_applicable`。两端仅填写相同的自由文本时，接口返回资料不足。

可使用普通 SI 单位、前缀和简单乘除方幂，例如 `mm`、`MPa`、`kg/m^3`、`W/(m^2*K)`。等价单位拼写可直接对齐，例如 `W/m²` 与 `kg s^-3`，以及 `Ω`、`ohm` 与 `V/A`。涉及相位时，用 `rad/s`、`Hz`、`rpm` 等带明确约定的单位。空值、未知、未识别的单位、上下文不允许的 `not_applicable` 会触发补资料。

温度的量纲相同，量的定义可能不同。每端可按原资料加填 `temperature_kind: "absolute"` 或 `temperature_kind: "difference"`。绝对摄氏温度用 `degC` 或 `°C`。单独的差值单位可用 `delta_degC`、`delta_degF`、`delta_K` 或相应的 `Δ°C`、`Δ°F`、`ΔK`。这些温差写法也接受 U+2206 的 `∆`，例如 `∆°F`。裸 `K` 可表示两类量，按定义识别。温差使用区间倍率，温标原点偏移只在两端都明确为绝对温度时适用。若来源的温差列只标了 `°C`，先从字段定义核查并在接口记录中用差值单位。

两端已明确为温差时，倍率恰为 1、偏移为 0 的单位交接无需数值操作。摄氏温差与开尔文温差可直接传递，包括以明确量定义使用的裸 `K`。其他必要字段也对齐时，整条路径返回 `direct`、`path_ready: true` 和空 `conversions`。参考、区域、时间等差异仍按各自证据判定。裸 `K` 的量义未明时应补充定义。异尺度温差按实际倍率换算，例如华氏温差转开尔文温差仍需乘以 5/9。

声明式关系中，绝对温度相减后以无量纲量缩放，结果仍是温差。同一基准下，两个绝对温度可用已明确的归一化权重形成绝对温度，例如 `(A+B)/2`。温度量经复合表达式传递时，检查器依据温标原点变化判断结果类型。不能确定类型时返回资料不足，例如输入温度含义未明或权重无法核对。由其他量纲按独立物理关系产生的温度由调用方核查其量定义和依据。仅将温差比用作无量纲系数时，该比例不会替独立物理关系确定温度类型。

```json
{
  "producer": {
    "quantity_id": "optical_transmittance",
    "definition": "Transmitted optical power divided by incident optical power for the same spectral band.",
    "dimension": {},
    "unit": "1",
    "rank": "scalar",
    "basis": "detector_aperture_power:fixture-b",
    "frame": "not_applicable",
    "region": "fixture-b:detector-aperture",
    "orientation": "not_applicable",
    "reference": "not_applicable",
    "time": "steady",
    "operating_state": {"fixture": "B", "spectral_band_id": "band-03", "revision": 2},
    "source": "test-setup.pdf#page=7"
  },
  "consumer": {
    "quantity_id": "optical_transmittance",
    "definition": "Transmitted optical power divided by incident optical power for the same spectral band.",
    "dimension": "dimensionless",
    "unit": "%",
    "rank": "scalar",
    "basis": "detector_aperture_power:fixture-b",
    "frame": "not_applicable",
    "region": "fixture-b:detector-aperture",
    "orientation": "not_applicable",
    "reference": "not_applicable",
    "time": "steady",
    "operating_state": {"fixture": "B", "spectral_band_id": "band-03", "revision": 2},
    "source": "reader-input-spec.pdf#page=2"
  }
}
```

上述调用返回 `conversion_required`，输出单位换算 `y = 100*x + 0`。将消费方 `unit` 改为 `1` 可检查直接传递，将消费方 `region` 改为另一处区域可检查不兼容，将它留空可检查资料不足。

## 拟议转换

`conversion` 可选。单位倍率及仿射偏移根据已知单位给出。其他字段的转换由客户 agent 提供，记录按字段名组织。每条需写 `method`、与两端对应字段一致的 `from` 和 `to`，以及支撑转换的 `evidence` 定位。以下是各方法所需的其余字段。

| 字段和方法 | 前提 |
| --- | --- |
| `orientation` / `sign` | 有方向约定的标量，`factor: -1`，`relationship: "opposite"`。证据中能核对同一物理方向的符号约定。 |
| `reference` / `offset` | `offset` 是从生产值到消费值所需的有符号加量。给出同量纲线性差值 `unit`，`scope: "constant_over_interface"`。证据应覆盖该偏移适用的区域、时段和工况。 |
| `frame` / `rotation` | 向量或二阶张量的生产坐标分量到消费坐标分量的 3×3 正交旋转 `matrix`，行列式为 +1。旋转映射约定为向量 `y = R x`、二阶张量 `Y = R X Rᵀ`。空间场还需核对数据基准与区域。 |
| `region` 或 `basis` / `mapping` | `mapping` 指向可核的定义或工件。用 `relationship: "same_physical_region"`、`coverage: "complete"` 声明目标覆盖。插值、顺序、两侧标识对应及网格关系写入映射及其证据。 |
| `basis` / `reduction` | `operation` 可为 `weighted_mean`、`mean`、`sample`。给出 `data` 和 `weights_or_selector` 的定义或定位及 `coverage: "complete"`。归约须保持量纲和同一量定义。 |
| `time` / `reduction` | 从瞬时历史归约到已声明时间窗口的统计量。共享时间零点，生产窗口覆盖目标窗口。`operation` 与目标 `statistic` 一致，支持 `mean`、`rms`、`min`、`max`、`weighted_mean`；另给 `sampling_rule` 和 `coverage: "complete"`。 |

例如确认两个网格的边界代表同一物理面，并有整个目标面的对应关系后，可附以下声明。

```json
{
  "region": {
    "method": "mapping",
    "from": "mesh-rev-a:optical-window",
    "to": "mesh-rev-b:window-contact",
    "mapping": "window-map.csv#rev-2",
    "relationship": "same_physical_region",
    "coverage": "complete",
    "evidence": "window-map-check.md#coverage"
  }
}
```

对于任一转换步骤，提供的记录仅用于检查其定义和已声明的前提。客户 agent 根据实际源文件核对完整覆盖、量纲或映射质量，并单独安排求解、结果转换和验证。

## 由已有量派生另一物理量

在同一请求中可选填 `derivation`，写明 `relation`、可回查的 `evidence`，以及该关系需要的 `companions`。每个辅助量与 `producer`、`consumer` 一样，用完整接口端结构描述。写明物理定义和数据来源。现有关系按数据语义、量纲、数据秩和单位检查绑定，客户端提供的表达式无法代替受支持的关系。

```json
{
  "relation": "kinematic_to_dynamic_viscosity",
  "evidence": "lab-method.md#density-and-viscosity-protocol",
  "companions": {
    "density": {
      "quantity_id": "mass_density",
      "definition": "Sample mass divided by its volume at the viscosity measurement temperature.",
      "dimension": "density",
      "unit": "kg/m^3",
      "rank": "scalar",
      "basis": "specimen_measurement:batch-b",
      "frame": "not_applicable",
      "region": "batch-b:sample-02",
      "orientation": "not_applicable",
      "reference": "not_applicable",
      "time": "steady",
      "operating_state": {"batch": "B", "temperature_K": 293.15},
      "source": "lab-results.csv#density-b-02"
    }
  }
}
```

把该对象作为请求的 `derivation` 字段。示例的主接口端分别用 `kinematic_viscosity` 和 `dynamic_viscosity`，填写相同样品、基准和工况。公式用各 operand 所列单位转换到一致物理单位后解释，再转换到消费端单位。

| `relation` | 端口、辅助量和条件 |
| --- | --- |
| `kinematic_to_dynamic_viscosity` | `kinematic_viscosity` → `dynamic_viscosity`。`companions.density` 为 `mass_density` 或 `density`，使用同批材料、温度和工况。`μ = ρν`。 |
| `piezometric_head_to_absolute_pressure` | `piezometric_head` → `absolute_static_pressure`，或显式绝对参考下的 `static_pressure`。辅助量 `elevation`、`density`、`gravity`、`atmospheric_pressure` 分别为高程、质量密度、重力加速度大小和当地绝对大气压。量标识用 `elevation`、`mass_density`、`gravitational_acceleration`、`atmospheric_pressure`。水头与高程使用同一垂直基准和方向；两份压力声明共用 `absolute:vacuum`，也可同用 `{"kind":"absolute","datum":"vacuum"}`。`p_abs = p_atm + ρg(H−z)` 适用于水头定义为 `H = z + p_gauge/(ρg)`、无速度水头的情况。 |
| `voltage_phasor_to_normalized_db` | `voltage_phasor`（或 `output_voltage_phasor`）→ `normalized_voltage_amplitude_db`，目标用 `dB`。`input_voltage` 为 `input_voltage_phasor` 或 `voltage_phasor`，与输出共享相量参考。`reference_amplitude` 为线性无量纲幅值 `reference_transfer_amplitude`，与目标共享归一化参考。为两项分母提供有证据的 `nonzero: true` 或有限非零 `value`。四端共用 `time: {"kind":"frequency_grid","grid_id":"your-grid"}`，或同一 `frequency_grid:<id>` 字符串。输入量的区域与输出不同时，`derivation.input_region` 须明确绑定它。`20 log10(\|Vout/Vin\| / \|H0\|)` 的零幅输出按对数极限为负无穷，实际格式及后处理需核对是否支持。 |
| `time_integral` | 瞬时带符号速率在给定时段上的累计。支持 `mass_flow_rate` → `net_transferred_mass`、`volumetric_flow_rate` → `net_transferred_volume`、`electric_current` → `net_transferred_charge`、`power` → `net_transferred_energy`、`heat_transfer_rate` → `net_transferred_heat`。生产端 `time` 用 `kind: "history"` 和 `statistic: "instantaneous"`，消费端用 `kind: "summary"` 和 `statistic: "time_integral"`，共享 `clock` 且样本窗口覆盖目标窗口。另给 `derivation.quadrature`（`trapezoid`、`left_hold` 或 `right_hold`）、`sampling`（采样及端点规则的证据定位）和 `coverage: "complete"`。积分保留净输运量的符号。 |

除表中明确写出的对应关系，辅助量与生产端的区域、数据基准、时间口径和工况须一致。缺输入时返回 `insufficient_information` 并列出字段。物理语义、量纲、参考或覆盖冲突时返回 `incompatible`。对于当前未支持的关系，回看定义、记录需要的辅助量，并把证据留给后续核对。检查器输出已确认的关系及其操作数，计算值及验证证据由客户项目的后续步骤提供。

## 声明其他物理关系

已查到关系及其适用证据时，可在 `derivation.relation` 选择 `declared`，用有限的符号表达式说明现有数据如何生成消费量。选择此入口时，`derivation` 需有以下字段。

| 字段 | 内容 |
| --- | --- |
| `law` | `id` 为项目内稳定关系名，`statement` 写物理关系及参数意义，`application` 写本次适用条件和假设。`scope` 逐项绑定生产端的 `basis`、`region`、`time`、`operating_state`。不存在依据即可填写缺项，工具会返回需补资料。 |
| `evidence` | `{"source":"method.pdf","locator":"p. 8, equation (4)"}`。也可定位到项目规程、校准记录或公开源码。 |
| `bindings` | 键为 `producer`、`consumer` 和表达式所用的每个辅助量。每个键绑定相应端口的 `quantity_id`、`definition`、`dimension`、`unit`、`rank`、`reference`。量纲和秩支持正常接口的等价写法。 |
| `companions` | 按表达式引用的名字保留各辅助量的完整接口端。名字由英文字母开头，可含英文字母、数字和下划线，最长 48 字符。可附已有资料中的有限标量 `value`，软件用它核对输入域。 |
| `expression` | 操作量名称用字符串，例如 `"producer"`、`"wave_speed"`。数值常量默认无量纲。带单位常量用 `{"value":...,"unit":"...","evidence":{"source":"...","locator":"..."}}`。运算用 `{"op":"mul","args":["producer","wave_speed"]}`。最大 64 节点、12 层、20 个辅助量。 |
| `law.requires`、`prerequisites` | 可加输入域前提。`law.requires` 把操作量名映射为前提数组，例如 `{"range_m":["positive"]}`。`prerequisites` 把该操作量及前提映射到来源和定位，例如 `{"range_m":{"positive":{"source":"run.csv","locator":"range_m valid rows"}}}`。支持 `positive`、`nonnegative`、`nonzero`、`unit_vector`。复合表达式的数值域证据可放在该节点的 `guarantees`，使用相同的前提到来源的格式。 |
| `alignments` | 默认绑定值按同一作用范围、数据基准、时间、工况和参考处理。确有已知对应时，按 `alignments.<辅量名或consumer>.<字段>` 写 `method`、`from`（生产端原值）、`to`（该端原值）、`evidence` 和 `rationale`。区域和数据基准用 `sample_correspondence`，其证据要覆盖本次的样本或测点对应。对与输入物理定义独立的辅助量参考，或不同量纲的消费量新参考，用 `independent_reference`。同量纲参考变换用 `reference_transform`，须有使用相加或相减的表达式，并绑定另一操作量或有证据的带单位常量。 |

运算以标准一致单位表示量纲和数值域。输入单位的尺度和偏移应在客户项目应用表达式前处理，结果再按消费端单位表示。

| `op` | 签名及前提 |
| --- | --- |
| `add`、`sub` | 同量纲、同秩、角度类型一致。`add` 可用 2–8 项，`sub` 用 2 项。 |
| `mul`、`div` | `mul` 可用 2–8 项，最多一项为向量或张量。`div` 用两项，分母须为非零标量。量纲按乘除传播。 |
| `pow`、`sqrt` | 一项标量。`pow` 另填整数 `exponent`（−8 至 8），零次或负次幂须给非零域。`sqrt` 须给非负域，每个量纲及角度指数可整除 2。 |
| `cos`、`log10` | `cos` 用一项能用相干弧度表示的标量角度。`log10` 用正的无量纲无角度标量，当前用 `dB` 表示派生的对数结果。 |
| `dot`、`projection` | 两个向量，使用同一坐标系。`projection` 的第二项须为无量纲单位向量，并提供其证据。两个运算都产生标量。 |

生产量应实际参与表达式。同量纲同秩的派生需要有物理意义的另一操作量或有依据的带单位非零常量。纯重命名、乘 1、加已知的零等形式会触发不兼容。已知参数值、适用范围、签名或参考对齐冲突也会触发不兼容。缺量、依据、适用前提或某项数值域证明时，查看 `required_fields`。时间积分仍用上节的 `time_integral` 接口。时间起点、实际工况或适用窗口变化需要明确来源和证据。

通过时，`conversions` 中的 `method: "declared_physical_derivation"` 附带所声明的表达式和操作量来源，`scientific_verification: "pending"` 表明还要核对物理依据及应用范围。公开入口可组合已给数据、明确前提或单独给出的相应物性。读取或拟合外部关系、执行表达式和读取数据中的具体值属于客户项目步骤。

## 输出

| `status` | 中文结论 | 含义 |
| --- | --- | --- |
| `direct` | 可直接传递 | 所有必要声明已对齐。 |
| `conversion_required` | 需明确转换 | 所列步骤具备已知的换算关系或已声明的必要定义和证据。交接时须实施这些步骤。 |
| `insufficient_information` | 资料不足 | `required_fields` 列出需要补齐的字段。 |
| `incompatible` | 不兼容 | 已有信息建立了物理冲突，或当前拟议路径无法消除差异。 |

`reasons` 逐项给出 `field`、`code`、`outcome`、中文 `message` 和 `required_fields`。已确认不兼容优先于资料不足，资料不足优先于已明确的转换。`conversions` 可列出审查中成立的单步转换，整条路径以 `path_ready` 为准。单位换算公式为 `y = factor*x + offset`。初始信息来自同一项目记录时，先写好各自的来源，再核对定义、适用区域和工况，避免只凭变量名或单位判定。
