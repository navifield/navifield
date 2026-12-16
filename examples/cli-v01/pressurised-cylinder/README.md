# 内压厚壁圆筒的位移与应力

内半径 50 mm、外半径 100 mm 的长钢筒，内壁受 100 MPa 压力，外壁自由。用 DOLFINx 0.12.0 求出变形和等效应力，再与 Lamé 精确解比较。弹性模量为 200 GPa，泊松比为 0.3，按平面应变计算。

> 状态：2026-12-16 在 GitHub Actions 的官方 DOLFINx 0.12.0 Linux 容器中[运行通过](https://github.com/navifield/navifield/actions/runs/49827792871)。PETSc 单进程和双进程、SuperLU_DIST 双进程、SciPy 单进程四次计算的误差在下表精度内相同。尚未在 Windows 本机运行。

## 求解

截面左右、上下对称，只算四分之一。[求解脚本](solve.py)在三套网格上计算，每套比前一套密一倍，结果写入 `results.json`。它不含精确解。在仓库根目录执行：

```bash
docker run --rm -v "$PWD:/work" -w /work dolfinx/dolfinx:v0.12.0 python examples/cli-v01/pressurised-cylinder/solve.py work/cylinder
```

镜像约 1 GB。已安装 DOLFINx 0.12.0 时可直接用 `python` 运行。没有 PETSc 时加 `--solver superlu_dist` 或 `--solver scipy`，后者只能单进程运行。

## 核对

[检查脚本](check.py)只需要 Python。它单独写出载荷、尺寸和材料，因此求解脚本填错输入时不会通过。

```bash
python examples/cli-v01/pressurised-cylinder/check.py work/cylinder
```

| 检查项 | 通过条件 | DOLFINx 0.12.0 | NumPy 独立计算 |
| --- | --- | --- | --- |
| 位移误差，全部节点的均方根 | ≤ 1e-6 | 2.05e-7 | 2.05e-7 |
| 等效应力误差，全部节点的均方根 | ≤ 0.002 | 0.000641 | 0.000641 |
| 最大等效应力误差，精确值 231.3 MPa | ≤ 0.002 | 0.000864 | 0.000864 |
| 剖面上的环向合力与内压合力之差 | ≤ 1e-6 | 3.39e-8 | 3.39e-8 |
| 网格加密一倍时位移误差的下降阶数 | ≥ 3.5 | 3.99 | 3.99 |
| 网格加密一倍时应力误差的下降阶数 | ≥ 1.7 | 1.98 | 1.98 |

误差均为相对值。NumPy 计算使用相同的网格和单元，但程序另行编写。在 NumPy 计算中故意改用平面应力、改错压力、压力反向或改错外半径后，检查均不通过。

本例只覆盖小变形、线弹性和光滑圆筒。实际容器的开孔、焊缝、端盖和屈服需另行分析；钢材在 231 MPa 时可能已接近屈服。
