# 更新记录

## 未发布

- 新增[可追溯样本导出](docs/sample-bundle.md)与[场代理建模](docs/field-surrogates.md)，支持按工况分组和模型重载。
- 新增[CPU 试验设计与主动学习](docs/cpu-experiments.md)，可按预算生成训练集，用 POD + GP 预测规则网格上的物理场。见[数值示例与限制](docs/progress.md)。
- 补充求解路线评估、物理量接口检查、网格和作业监测、按运行号复核证据等工具。见[英文进展摘要](docs/progress.en.md)。
- 命令行遇到无效运行编号、缺失文件或非法项目路径时，输出一行 JSON 失败信息并返回 1，不再打印 Python 回溯。
- 新增 `test` 可选依赖、pytest 配置和 Windows GitHub Actions 测试流程；参与开发说明改为用 `pytest` 运行全部测试，并补充英文版。
- Windows 测试流程安装绘图依赖，并运行 `cfd-postprocessing` 技能的出图测试。
- `cfd-postprocessing` 技能在没有可用 OpenGL 的 Windows 环境中给出明确提示并退出，不再直接崩溃。
- 新增 `navifield capabilities search`，可用中文或英文日常用语搜索求解器能力、论文、功能和开源软件，并列出未识别的词。
- 新增 `navifield capabilities software`，按领域浏览 32 个开源仿真软件，给出许可证、最近核对的版本和来源。其中 23 个仅有目录信息，没有能力记录。
- 新增 OpenFOAM v2606 的力系数、壁面剪切应力、y+、传热系数、压力系数和涡识别六条能力记录，依据官方文档编写，未在本项目中运行验证。
- DOLFINx 能力记录和功能索引从 0.10.0.post3 更新到 0.12.0：新增 10 条记录，覆盖屈曲后路径、曲面方程、网格分区、区域分解等新示例，并说明已移除的 Newton 求解器接口及 Windows 安装限制。依据官方文档和源码编写；除线弹性和 SuperLU_DIST 线性求解两条外，未在本项目中运行验证。
- 更正 DOLFINx 混合拓扑示例的说明：该示例求解 Helmholtz 方程，不是泊松方程。记录编号 `dolfinx.mixed_topology_poisson` 保持不变。
- 新增[内压厚壁圆筒](examples/cli-v01/pressurised-cylinder/README.md)算例和 `solver benchmarks` 流程，在 GitHub Actions 中用 DOLFINx 0.12.0 求解并与 Lamé 精确解比较，首次运行已通过。
- `solver benchmarks` 流程增加 CalculiX 悬臂梁算例：在 Windows 中按 README 的步骤通过 `navifield.cmd` 运行 2.22 和 2.24。该例命令改用 4 核，逻辑处理器不足 8 个的电脑也能启动。
- `navifield capabilities query` 接受用空格代替下划线的量名；没有结果时在标准错误输出中提示改用 `search`。
- 能力记录中指向未公开文件的证据路径改为公开示例，或标为 `[internal evidence path withheld]`。
- 新增知识库测试、目录核对脚本 `tools/check_catalogue.py` 和[知识库维护说明](docs/capability-database.md)。

## 0.2.0

- 新增离线求解器能力与论文知识库、版本化模型选型、求解链和耦合传量查询。
- 新增 `navifield fin build` 与 `navifield fin read`，支持参数化三维直圆翅片、按指定轴向位置读回温度和核对带符号的热收支。
- 新增 CalculiX 2.22 黄铜翅片公开示例，分别列出对先前原生计算、作者 COMSOL 5.2 和论文实验的温度偏差。

## 0.1.0

- 提供 `navifield` 本地命令行，可运行外部求解器、保存输入副本和记录、跟踪后台作业并生成 HTML 报告和自检页。
- 提供公开方腔、八进程湍流圆管和悬臂梁示例，附参考结果和检查脚本。
- 增加残差与监测表快览、阻塞式等待和可展开的运行摘要。
- 支持用户自行安装的 Windows 原生求解器，附当前会话配置脚本。
