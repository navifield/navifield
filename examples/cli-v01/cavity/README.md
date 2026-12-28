# 顶盖驱动方腔的中心线速度

用 OpenFOAM 的 simpleFoam 求二维稳态方腔流动，并读出两条中心线上的速度。方腔边长 1 m，顶盖以 1 m/s 水平向右移动，其余三面静止，运动黏度为 0.001 m²/s。按顶盖速度和边长计算，Re = 1000。对照数据取自 Ghia、Ghia 与 Shin 的数值基准。[原论文](https://doi.org/10.1016/0021-9991%2882%2990058-4)

## 配置环境

在 Windows 命令提示符（cmd.exe）中完成基础安装并激活虚拟环境。示例使用 Windows MinGW 版 OpenFOAM，从仓库或解压包根目录执行下列命令。把占位符换成含有 etc\controlDict 的 OpenFOAM 项目目录。配置脚本默认从该目录下的 platforms\win64MingwDPInt32Opt\bin 查找求解器。如果发行包另设可执行目录，在调用脚本前将 NAVIFIELD_FOAM_BIN 设为其完整路径。[快速开始](../../../docs/quick-start.md) · [求解器下载与版本](../../../THIRD_PARTY_NOTICES.md)

```bat
set "NAVIFIELD_FOAM_ROOT=<OpenFOAM 项目根目录>"
call configure-toolchain.cmd
```

速度切面需要安装 NaviField 的 `plots` 可选依赖。从当前源码安装时可执行 `python -m pip install ".[plots]"`。

## 顺序运行

给生成器指定一个新案例目录，依次生成 80 × 80 × 1 网格、检查网格和串行求解。原生探针跟随写场时刻采样，包括 SIMPLE 提前收敛时的末场。每步成功后再执行下一步。[输入生成脚本](make_case.py)

```bat
"%NAVIFIELD_PYTHON%" examples\cli-v01\cavity\make_case.py work\cavity\case
navifield.cmd run --project work\cavity --cwd case --wall-seconds 30 -- blockMesh
navifield.cmd run --project work\cavity --cwd case --wall-seconds 30 -- checkMesh -allTopology -allGeometry
navifield.cmd run --project work\cavity --cwd case --wall-seconds 780 -- simpleFoam
set "CAVITY_RID=r003"
navifield.cmd wait --project work\cavity --rid %CAVITY_RID%
navifield.cmd status --project work\cavity --rid %CAVITY_RID% --full
```

将 `CAVITY_RID` 设为 `simpleFoam` 实际返回的运行号。从该运行的 `velocity_outputs` 选取最新的 `time`，将值原样填入 `CAVITY_TIME`。生成 z = 0.005 m 中平面上的速度模量图。将速度图命令返回的 `details` 项目相对路径填入 `CAVITY_DETAILS`，再运行校核。[结果检查脚本](check.py)

```bat
set "CAVITY_TIME=<velocity_outputs 中的 time>"
navifield.cmd report --project work\cavity --rid %CAVITY_RID% --velocity-time %CAVITY_TIME% --field-axis z --field-position 0.005
set "CAVITY_DETAILS=<上一步返回的 details>"
"%NAVIFIELD_PYTHON%" examples\cli-v01\cavity\check.py work\cavity --run %CAVITY_RID% --time %CAVITY_TIME% --field-report "%CAVITY_DETAILS%" --json
```

## 如何核对

竖向中心线取 15 个内点的水平速度，水平中心线取 15 个内点的竖向速度，均按顶盖速度归一化。脚本检查两个剖面对应的 30 个探针坐标，并读取与速度切面同次运行、同一写场时刻的原生探针行。通过条件为这 30 个值的最大绝对差不超过 0.05，且输出场中顶盖和固定壁的速度边界设置正确。`--json` 输出逐点对照、源文件路径、探针行号与 SHA-256。任一时刻不匹配时退出 1。

对已保存的独立案例可以继续用 `check.py CASE_DIRECTORY` 检查活动目录中的最新 U 和最新探针行。这个入口也要求两者时刻相同，输出为 `same_run_verified=False`。该对照适用于本例 Re 和边界条件，评估网格敏感性需另行加密网格。
