# 用 CPU 自动设计试验、生成样本并训练 POD + GP

适用于有一组连续标量参数、同一网格上的场标签和明确质量检查的项目。通用入口在 [navifield.experiment](../navifield/experiment/__init__.py)。除 Open 本身依赖，基础路线只使用 NumPy。Sobol 另需 SciPy。Python 源码接口无需 PyTorch、显卡或联网。求解软件由项目自行配置。

## 第一次跑

从源码根目录使用已有 Python 环境。每次选择全新的输出目录。以下算例不需要外部输入文件。

~~~powershell
$env:PYTHONPATH=(Get-Location).Path
$env:PYTHONUTF8='1'
$env:OPENBLAS_NUM_THREADS='1'
$env:MKL_NUM_THREADS='1'
$env:OMP_NUM_THREADS='1'
$dst=Join-Path $env:TEMP ('nf-doe-'+[guid]::NewGuid().ToString('N'))
py -3.12 -B -m examples.surrogates.plate_study $dst
Get-Content "$dst/study/report.json"
~~~

[导热板示例](../examples/surrogates/plate_study.py)用 NumPy 求解矩形板二维稳态导热方程，改变热导率和高斯热源位置。11×8 网格，边界 300 K。训练池是 4 个角点与 32 个拉丁超立方候选。先解 12 组，再各解 4 组，另解 5 组验证、6 组测试，共调用 31 次。质量门检查离散方程、边界和温度下界。这个合成数值例只说明生成、验算、归档和训练链路可执行。未校核网格收敛或实物。

## 怎样接自己的问题

1. 按 [Problem 接口](field-surrogates.md) 给定有序参数名、单位、bounds、轴、坐标、场和物理假设。当前工作流要求每个候选有一组变化的数值参数、两条等距坐标轴和同单位输出场。不同量纲请分开建模。可将第二轴用于时间。变网格、图网格、空间输入场、离散拓扑和自动重映射不在本工作流范围内。
2. 调用 design(bounds, n, method='lhs', seed=..., feasible=...) 生成候选。bounds 按参数顺序给出物理单位上下界。feasible 每次接收一行，须返回布尔值。支持 random、lhs、sobol，最后一种要求 2 的整数次幂。过滤和补抽后不保证原有分层或低差异性质。factorial(levels) 可以枚举给定水平。连续采样不保证端点，显式加入可行极值有助于覆盖。
3. 调用 make_cases(problem, train=pool, validation=val, test=test) 或直接给出 Case(id, group, split, parameters)。在取标签前固定划分。每行代表完整工况，组键使用物理输入。每组只允许一行，网格版本、帧和重复试验须在上游合并或择一。额外的构型族隔离规则由适配器在进入通用接口前检查。相同输入或相同组键会拒绝。相近工况无法自动识别。
4. 项目提供 observe(case) 函数，调用自己的数值程序或按运行号读回 Open 原件。返回 Observation，含实际 Case、Problem、字段数组、质量检查布尔表及来源字典。来源至少含 version、run_id 和 sha256。摘要应绑定原件，补充原始路径、质量量值和单位。通用模块检查声明和形状，原件真实性由可信适配器核验。拒绝错误单位、错工况、非有限值、缺门槛或任一失败。失败立即停下并保留 calls.jsonl，项目应在自己的运行库持久化每次原始解，重试须新建目录。不会自动重跑或跳过坏点。
5. 调用 fit_study，获得 freeze.json 的 SHA-256。按该摘要在另一进程调用 predict 或 score_study。后者只执行一次，取回全部测试参考并返回标准 Dataset 和同序预测。将评分产物与已知摘要分开保管。调用 capture_dataset 可将 Dataset 的每个输出字段分别写入现有 Open capture 和 sample-bundle/1，并经 from_bundle 核验。pins.json 记录各字段运行号和摘要，group_plan 按参数向量分组，study_lineage 绑定原物理组和 ID。新归档保留证据分类。跨机器传递时须另行确认可信摘要和原件路径。

下面是对已定义项目回调的调用方式，字段、边界和残差定义均由项目提供。

~~~python
from navifield.experiment import Policy, fit_study, predict, score_study, capture_dataset

policy = Policy(initial=12, batch=4, budget=32, checks=('equation', 'edges'),
                strategy='physics', seed=13, tolerance=0.2, max_array_mib=512)
pin = fit_study(problem, cases, policy, observe, folder, residual=residual,
                provenance={'solver': solver_version, 'sampling': 'LHS + feasible extrema'})
field = predict(folder, pin, parameters, units=problem.parameters, feasible=joint_check)
dataset, predictions = score_study(folder, pin, observe)
capture_dataset(dataset, new_folder, identity='my-solver', version=solver_version,
                citation=source_description, evidence_class='numerical')
~~~

predict 使用命名参数和单位。joint_check 接收参数字典，约束轴范围内不可能的组合。轴范围检查无法证明联合工况得到充分覆盖。若仅需标量、已经对齐的数组或自选截断，可直接使用 PodGP.fit(x, y, energy=..., max_rank=...)、predict(x)、save(path) 和 PodGP.load(path, expected_sha256=...)。此低层入口按列序处理数组，分组、单位和适用性检查由调用者负责。

## 预算和算法

- budget 只限制训练标签，验证和测试另计。首批先贪心覆盖各轴极值，然后随机或最远点填满。若预算放不下极值会拒绝。固定预算使用最后一批模型。可选 tolerance 以验证集中最差工况的全场 RMSE 为准，达到即停，单位与输出场相同。预算耗尽仍可能不达标，查看 validation_met。测试只评分，禁止据此追调或补算后重复称盲测。
- random 为带极值的随机对照。maximin 按归一化参数空间最近邻距离 D 选点。active 使用 0.5D + 0.5U。physics 使用 0.5D + 0.25U + 0.25R。每次入选刷新 D 并除以当步最大距离。模型标准差代理 U 与预测物理残差 R 按批首未选候选各自极差缩放到 [0,1]，常数项记零。残差回调接收二维参数批和 [批, 轴0, 轴1, 字段] 预测，返回每组一个有限非负值。回调不接收任何参考标签。权重属于启发式选择，不能保证节省样本。
- 仅对已选训练组进行输入缩放、快照中心化和薄 SVD。默认保留 0.9999999999 的中心化平方能量。模态系数由仿射最小二乘趋势和共享 RBF 核的 GP 预测。趋势截去相对奇异值低于 1e-6 的方向。若在单位输入盒上某模态的趋势变化跨度超过训练最大绝对模态系数的 10 倍，回退到常数趋势。这项防护无法验证联合工况可用性。长度尺度按训练残差剖面似然选择。U 是单位先验的潜在标准差，未计趋势和截断误差，无物理置信区间含义。适合小数据，稠密 GP 训练随样本量增长可达立方开销。max_array_mib 是数组估算上限，不限制 BLAS 工作区、归档或外部求解进程。
- plan.json 保存候选、单位、分组、环境和策略。proposal-*.json 先写入各批提议，calls.jsonl 记录回调和门槛。freeze.json 绑定训练和验证数组、模型、预测、分组顺序和回执摘要。reference.npz 与 report.json 只在独立评分时写入。本机文件可重写，摘要不证明事先无人查看过标签。适配器是可信代码，无法阻止其自行读取外部文件。
