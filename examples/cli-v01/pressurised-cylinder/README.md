# 内压厚壁圆筒的位移与应力

内半径 50 mm、外半径 100 mm 的长钢筒，内壁受 100 MPa 压力，外壁自由。用 DOLFINx 0.12.0 求出变形和等效应力，再与 Lamé 精确解比较。弹性模量为 200 GPa，泊松比为 0.3，按平面应变计算。

> 状态：本例尚未在 DOLFINx 中运行。脚本所用接口已对照 0.12.0 源码，检查脚本已用一套独立的 NumPy 计算验证。首次运行由 GitHub Actions 的 [solver benchmarks](../../../.github/workflows/benchmarks.yml) 完成。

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

| 检查项 | 通过条件 | NumPy 独立计算 |
| --- | --- | --- |
| 位移误差，全部节点的均方根 | ≤ 1e-6 | 2.0e-7 |
| 等效应力误差，全部节点的均方根 | ≤ 0.002 | 0.00064 |
| 最大等效应力误差，精确值 231.3 MPa | ≤ 0.002 | 0.00086 |
| 剖面上的环向合力与内压合力之差 | ≤ 1e-6 | 3.4e-8 |
| 网格加密一倍时位移误差的下降阶数 | ≥ 3.5 | 4.0 |
| 网格加密一倍时应力误差的下降阶数 | ≥ 1.7 | 2.0 |

误差均为相对值。表中第三列不是 DOLFINx 的结果。故意改用平面应力、改错压力、压力反向或改错外半径后，检查均不通过。

本例只覆盖小变形、线弹性和光滑圆筒。实际容器的开孔、焊缝、端盖和屈服需另行分析；钢材在 231 MPa 时可能已接近屈服。
