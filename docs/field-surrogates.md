# 用 Open 归档训练场代理

这是 NF Open 的可选 Python 源码接口。它负责数据检查、二维规则网格上的网络训练、验证选模、模型重开和逐工况评分。具体课题的方程、边界、输出约束和适用条件由调用方提供。企业数据、专用模型、工程验收和产品界面留在 Pro。本页不表示已发布或已安装。

有标量工况和固定网格、希望少算一些直接求解工况时，可先试 [CPU 试验设计与 POD + GP](cpu-experiments.md)。该路线只在需要神经模型时才导入 PyTorch。

## 本地复现

使用已有的 NumPy 和 CPU PyTorch 环境。依赖声明见 pyproject.toml 的 surrogate 可选项。只使用常规 Open 命令或样本导出时无需导入模型库。在源码根目录执行以下命令，使用全新的输出目录。

~~~powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = (Get-Location).Path
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
py -3.12 -B -m pytest -p no:cacheprovider -q tests -rs
$out = Join-Path $env:TEMP ('nf-fields-' + [guid]::NewGuid().ToString('N'))
py -3.12 -B -m examples.surrogates.manufactured $out --steps 150
~~~

[制造解示例](../examples/surrogates/manufactured.py)由解析公式写入 CSV，经 init_project、capture、export_bundle、verify_bundle 和 from_bundle 重建整组数据，再训练、重载、预测和比较。膜挠度满足稳态 Poisson 方程，使用 10×13 空间网格。温度为一维非稳态热传导，使用 9×11 空间与时间网格。各题按载荷整组分成 5 个训练、2 个验证、2 个测试工况。每个问题的 report.json 记录三种模型、预先固定的两个训练端点插值、统一离散残差及边界误差。两题的场随载荷线性变化，端点插值应近乎精确。这里主要验证代码路径、梯度和单位。没有使用外部实测。

## 只读重开和推理

下面示例在同一 PowerShell 会话使用上面的输出。新进程从本次报告取得模型摘要。跨信任边界时应从独立可信来源取得摘要。

~~~powershell
@'
import json, sys
from pathlib import Path
from examples.surrogates.manufactured import Heat
from navifield.surrogate import load_model

root = Path(sys.argv[1]) / "heat"
summary = json.loads((root/"report.json").read_text(encoding="utf8"))
pin = summary["methods"]["pino"]["manifest_sha256"]
model = load_model(root/"pino", Heat(), expected_sha256=pin)
fields = model.predict({"amplitude": 15.0}, units={"amplitude":"K"})
print(model.metadata["selected_step"], fields["temperature"].shape)
'@ | py -3.12 -B - $out
~~~

predict 返回每个输出名对应的二维数组，使用已声明的物理单位。返回网格与训练网格完全相同。查询时必须提供全部参数、输入场及其单位。可选 coordinates 与已保存的两条坐标轴逐点比对。输入超出训练参数或输入场逐通道全局范围时拒绝。这个包围盒无法保证物理可行性，联合约束由 check_request 补充，未见构型需重新验证。

## 换一个问题

1. 定义 Problem。parameters、axes、inputs 和 fields 均为按通道顺序排列的名称到单位字典，无量纲写 "1"。名字不能重叠。coordinates 为两条严格递增、等间距、float32 可分辨的坐标向量。顺序与 axes 一致。fields 是输出，inputs 可选，表示预测时已经知道的空间输入场。bounds 可声明更严格的参数区间，scope 说明几何、介质、初始条件和模型限制。单位精确匹配，不自动换算。
2. 优先使用[已有 sample-bundle/1](sample-bundle.md)。表格每行是一个网格点，features 的顺序为参数、两条坐标、可选输入场。target 只允许一个输出场，独立 reference 列不作为输入。每个参数组合必须覆盖完整笛卡尔积一次。group_by 只能含参数，应选足以把同一物理工况、重复测量、帧和网格绑定的键。角色 group_plan 的可选归档附件是分组 JSON，存在时必须与调用者的 split 相符。每个集合为组键数组列表，按 group_by 顺序解释。缺组、重复、数值别名或跨组泄漏会拒绝。
3. 对多输出或特殊原件，先调用 verify_bundle，再核验附件摘要、来源、工况和单位，转换成 Sample(id, group, split, parameters, fields, inputs)。各字段数组均为 [H,W]。用 Dataset(problem, samples, provenance) 记录来源。直接构造的 Dataset 只受结构和内容检查，不能证明其数据在 Open 归档中。一个组可含多个不同请求，同一输入组合不能重复。分组由数据作者负责，库无法识别被改名或经人为变换的标签泄漏。
4. 继承 Physics，定义版本化 identity、validate(problem) 及必要的 check_request(parameters, inputs)。模型不从归档执行任何代码。代码、方程、常数、缩放或解码有变化时，调用方必须变更 identity。自定义适配器须可信，无副作用，不从闭包或文件读取标签。
5. 用下列接口训练。把实例、单位和权重替换为课题配置。示例中 Heat 的幅值为 K，温度为 K，时间为 s，位置为 m。

~~~python
from navifield.surrogate import Config, from_bundle, train, load_model
from examples.surrogates.manufactured import Heat

case = Heat()
data = from_bundle(project, bundle, pinned_sha256, case.problem(), split=case.groups())
config = Config(kind="pino", steps=150, seed=241225, width=16, depth=3,
                modes=(3, 3), padding=0, batch_size=5, validate_every=30,
                lr=.003, data_weight=1., equation_weight=.1, boundary_weight=.1)
trained = train(data, case, config, new_model_directory)
model = load_model(new_model_directory, case, expected_sha256=trained.manifest_sha256)
stats = model.evaluate(data, output=new_score_directory)
~~~

## 网络、损失与梯度检查

- PINN 使用逐点 tanh 网络，输入为参数及坐标。适配器可对 ctx.coords 做连续自动微分。为避免把空间输入场的链式导数遗漏，首版拒绝 PINN 的空间 inputs。设置 data_weight=0 可只用方程和边界优化，此时输出使用恒等缩放。仍需完整数据合同和验证、测试标签。示例采用混合监督。
- FNO、PINO 使用相同的二维实数傅里叶变换、可学习的双向频带复权重、逐点支路及可配置填充。modes 为每侧行频带宽、非负列频带宽。行频带不能重叠，列数不能超出实半谱。FNO 只用数据项。PINO 要求数据与方程项均为正权重。坐标全局耦合时不能沿用逐点网络的求和求导技巧。示例提供离散物理残差。
- Context 只有 kind、物理坐标 coords [B,H,W,2]、物理参数 parameters[name] [B,1,1] 和可选输入场 inputs[name] [B,H,W]。decode(ctx, raw, physical) 可以从网络原始输出或按训练统计反变换的输出构造 [B,H,W,F] 物理场。默认直接返回 physical。equation(ctx,y) 和 boundary(ctx,y) 返回非空残差张量或命名张量字典。逐项均方，乘所属权重，再求和。不同方程和边界需自行无量纲化。硬解码已强制满足且没有额外边界项时，将 boundary_weight 置零。
- 每步分别检查启用项到网络参数的计算图、非有限值和实际梯度范数。空钩子、断图和只依赖外部变量的损失被拒绝。损失梯度为零时先检查不同投影的残差雅可比，覆盖样本抵消。对仍为零的物理项，沿三个确定方向扰动物理输出，同时检查值响应和对扰动幅度的自动微分响应。该探针可区分常见伪连接与硬边界，允许可核对的驻点和精确解。探针不更新权重，离约束面的响应不代表实际学习梯度。有限探针无法证明任意插件正确。局部平坦、饱和或无法由这些扰动激发的有效约束可能返回 Inconclusive sensitivity，此时应独立核查适配器，不能把该诊断当作断图证明。
- metadata.json 的 gradient_checks 按项记录首步范数、首次实际非零梯度、残差全零和非零批数、零梯度的诊断类别。没有实际非零梯度时 first_nonzero_norm 为 null。只验证了连通性不等于该项改善了物理准确度。

## 数据隔离与重开

程序只从训练工况估算参数、输入和监督场的均值及总体标准差，常数通道尺度取 1。坐标直接按声明区间映射。模型按验证集的平均标准化场 MSE 最低选取，并列取最早检查点。测试标签不进入模型、梯度、归一化或选模。输入核验和数据摘要会访问全部归档，属于同进程逻辑隔离，未提供盲测沙箱、第三方时间戳或访问控制。

训练目录独占创建，包含数值 weights.npz、metadata.json 和 manifest.json。元数据记录通道及顺序、网格、适用范围、数据摘要、来源、分组、种子、库版本、验证曲线和选中步。重开校验摘要、物理身份和权重结构，禁止 pickle。模型重开和评分时需使用同版本代码与环境。评分目录先写 predictions.npz 和 predictions.json，再按同一数据集测试标签计算 metrics.json。字段指标为每个工况及全测试集的 MAE、RMSE 和最大绝对误差。留存文件是本地一致性证据。跨机器、版本和线程数不能保证逐字节相同。
