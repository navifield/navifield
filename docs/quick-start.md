# 快速开始

[English](quick-start.en.md) · **简体中文**

在 Codex 中打开一个新项目目录，在 WorkBuddy 中选择本地工作区，或在项目目录启动 DeepSeek Harness。把[中文首页](https://github.com/navifield/navifield/blob/0e6f8c09e1402f74e5989d48e40e43df73160d26/README.zh-CN.md)的提示词连同论文 DOI 或问题发给它，显式读取 [AGENT.md](../AGENT.md)。助手需要能读仓库、在工作区写文件并运行本地命令。无法执行命令时，可手动执行下文的查询，再将输出带回会话。

助手先用 `python -m pip show navifield`、`navifield capabilities --help` 检查版本和查询子命令。环境可用就复用；需要准备环境时，按下节安装公开发行版并记录解释器路径。已有 DOI 就直接查询；普通问题由助手把原话写入 JSON。首答给出命中的论文或模型、依据、推断和影响目标量的缺项。再次提问沿用同一工作区与解释器，变更工况时分开保存输入与结果。

## 使用当前开发源码

下方 v0.2.0 安装说明适用于此前公开版本。试用新增功能时，在独立环境中从本版源码根目录执行 `python -m pip install .`，再用 `navifield doctor --task evidence --json` 检查。可依次阅读[选型评估](assessment.md)、[数据对比](compare-table.md)和[样本归档](sample-bundle.md)。

[导热板试验](cpu-experiments.md)使用合成观测和 POD 加高斯过程，在同一环境安装 `.[experiment]` 即可。需要 Sobol 采样时安装 `.[sobol]`。基于 PyTorch 的[场模型](field-surrogates.md)需要 `.[surrogate]`。从同版源码运行示例，结果只用于检查软件行为。

## 安装公开版

从 [v0.2.0 发行页](https://github.com/navifield/navifield/releases/tag/v0.2.0) 下载 `navifield-0.2.0-source.zip` 并解压。在包含 `pyproject.toml` 的目录打开 Windows 命令提示符（cmd.exe）。需要 64 位 Python 3.10 或更高版本。下文命令均从该目录执行。

```bat
py -3 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install .
```

## 只查询时也可以安装 wheel

本地构建也可能显示相同版本号。要确认结果来自正式公开版，在发行页取得 `SHA256SUMS.txt`，核对 wheel 或源码 ZIP 的 SHA-256。例如在 PowerShell 执行 `Get-FileHash -Algorithm SHA256 .\navifield-0.2.0-py3-none-any.whl`。已有安装来源无法确认时，用校验过的发行文件建新的项目环境，重查同一条记录。

已有项目环境，可用 `python -m pip show navifield` 和 `navifield capabilities --help` 核对版本和查询命令。首次安装使用 Python 3.10 或以上版本。在工作区打开 Windows 命令提示符（cmd.exe），以下命令使用 GitHub 公开的 v0.2.0 wheel。

```bat
py -3 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install "https://github.com/navifield/navifield/releases/download/v0.2.0/navifield-0.2.0-py3-none-any.whl"
python -m pip show navifield
```

macOS 或 Linux 使用 `python3 -m venv .venv` 和 `. .venv/bin/activate`，再执行相同的 pip 命令。如果直链下载失败，可在 [GitHub 发行页](https://github.com/navifield/navifield/releases/tag/v0.2.0) 下载 wheel，再用 pip 安装本地文件。同页的 `SHA256SUMS.txt` 可供核对。若从其他渠道安装，也请核实版本和命令是否齐全。

## 按目标量或论文查询

安装后即可离线查询。譬如，你要预测壁温，先查看候选模型适用的工况、需要哪些边界条件和物性、耦合时交换什么量、怎样校核结果。

```bat
navifield capabilities target-inventory --target wall_temperature
```

如果目标是压降，可以先按目标量列出库中的论文，再按返回的 DOI 打开一条记录。下面的 DOI 来自该查询。阅读时分别看论文的观测量、模型和复算范围，区分论文作者的计算、实验测量和本项目已有的验证。

```bat
navifield capabilities paper-cases --target pressure_drop
navifield capabilities paper-cases --doi 10.3390/mi12121580
```

手头已有工况时，可以试用随包的结构化请求，查看某个模型或求解链的候选、依据和待补输入。

```bat
navifield capabilities select-models examples\cli-v01\model-selection\heated-bracket.json --brief
navifield capabilities select-chains examples\cli-v01\device-chains\evaporator-net.json --brief
```

也可以把自己的需求保存为 UTF-8 编码的 `request.json`，例如 `{"original_request":"已知进出口截面和流量，想求两截面间的压降。"}`，执行 `navifield route request.json --brief`。这句简短描述在 v0.2.0 中返回 `needs_review / no_match`。此时可直接执行 `navifield capabilities target-inventory --target pressure_drop`，按已知目标查找候选模型。0.2.0 之后的版本还可以用日常用语搜索，例如 `navifield capabilities search 压降`；`navifield capabilities software --domains` 按领域列出开源软件。选定路线前，核对软件版本、物性、边界条件和结果读回位置。论文记录的来源和可核验范围见[公开证据说明](../navifield/capability_data/PUBLIC_EVIDENCE_BOUNDARY.txt)。

## 运行一个公开案例

打开[公开案例目录](https://github.com/navifield/navifield/blob/0e6f8c09e1402f74e5989d48e40e43df73160d26/examples/cli-v01/README.md)，按想计算的量选择案例。每页都列出所需求解器、建模和运行命令、读回量与比较方法。按[第三方程序与官方下载地址](../THIRD_PARTY_NOTICES.md)安装该例使用的求解器及配套库，再回到源码根目录运行案例。基础安装可生成运行记录和文字 HTML 报告，绘图可选装 `python -m pip install ".[plots]"`。

运行后可用项目路径和运行号查看日志、输入副本和终态。[运行记录与监控](local-runs.md)

## 查完之后怎么继续

请助手先指出能执行的案例脚本，核对几何、物理假设、边界条件、目标量读法及参考值。举例来说，圆翅片侧壁换热系数可以改，绝热端部改为对流则要调整建模、端部散热读回和热平衡校核。冷板选型可给出流固换热候选，实际最高壁温还需要工况、网格、求解和芯片区域的温度读回。

- **条件齐备就算。** 确认模型适用、参数与单位齐全、本机求解器可运行，请助手汇总方案，待你明确确认后，再用公开模板或你已有的兼容输入实际求解。请助手从原生文件读出目标量，给出数值、单位、文件位置、运行号和参考对照，并点明尚缺哪项验证。已有可用结果时可直接读回。
- **少一个参数就先问它。** 例如梁的长度、材料和截面均已给出，只有端面总载荷未知。助手应问载荷是多少牛顿，说明它决定挠度；补齐后继续原工况求解。如果缺的是本机可执行文件或 DLL，先按所选案例配置。首轮查无结果或部分命中时，先按 DOI、目标量或具体工况复查。
- **需要开发或协助。** 请助手说明已查到的途径、还缺的模型或接口和受影响的目标量。愿意公开时可[提交仿真需求](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml)，已有功能故障可[反馈 Bug](https://github.com/navifield/navifield/issues/new?template=bug-report.yml)。课题需保密时可[准备本地咨询草稿](feedback.zh-CN.md)，也可以只在工作区继续。助手代发前须展示完整内容，单独取得本次发送许可。

## 客户端实测

以下为 Windows 上公开 v0.2.0 首用路径的观察。表中只列相应客户端自身执行的动作。

| 客户端 | 怎样开始 | 实测结果 |
| --- | --- | --- |
| Codex CLI 0.171.0-alpha.13 | 打开项目工作区，粘贴首页提示词。 | 空工作区首次查 DOI 时复用了另一份 0.2.0 构建。另行提供已校验的 GitHub wheel 后，Codex 安装并查到论文。首答说明了目标量和来源，漏写完整记录 ID 和 DOI。对于翅片，助手只追问缺少的侧壁换热系数，补齐后在同一工作区启动 CalculiX，读回并核对了八站温度。 |
| DeepSeek Harness 0.2.2-rc.1 | 配好模型服务，在项目目录中启动会话，再发送提示词。 | 原生客户端已接收提问，模型服务在首次答复和工具调用前返回 `MISSING_CREDENTIAL`。认证后的首答及环境复用未测。 |
| WorkBuddy | 登录客户端、选择本地工作区，粘贴提示词。 | 本轮未测。 |

## 逐项检查选型答复

只想知道该用什么软件时，可以先用 `navifield route request.json --brief` 查软件名称、适用范围、出处和还要核实的条件。若已经整理了目标，用 `navifield assess selection requirements.json --output first.json` 逐项查看。已有数据需要读数、新建模型需要独立求解时，分别说明。

客户助手查好候选和缺口后，可运行 `navifield assess selection requirements.json --proposals proposals.json --require-answer` 检查交付。返回 1 时，`missing_target_ids` 列出仍需补答的目标；返回 0 说明每项目标都有符合检查条件的答复。选型过程在本地完成。[补交候选的示例](assessment.md#check-a-selection-handoff)
