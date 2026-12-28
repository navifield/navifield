# JAXA 着陆构型的 CFD 后处理 Skill 试用

[English](README.md) · **简体中文** · [飞机案例与视频](../README.zh-CN.md)

这次用 **345.8 万单元**的真实 OpenFOAM 结果测试后处理 Skill。原版成功读入速度和压力，在第一张物理切面叠加二维流线时中断。调整案例侧的渲染设置后，沿用 Skill 的三维流线积分和截面绘图，得到以下 9 张图。[Skill PR #11](https://github.com/navifield/navifield/pull/11) · [实测源码版本](https://github.com/navifield/navifield/tree/7105032917607be14f3f80de72a1a8d45a8e80ad/skills/cfd-postprocessing)

需要从已有流场提取特定切面或测线？可以先[准备本地咨询草稿](../../../../docs/feedback.zh-CN.md)，或[公开提交目标量](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml)。

![外翼速度流线与两个下游截面上的低总压区](figures/fig_composite_3d_upstream.png)

| 图件 | 内容 |
| --- | --- |
| [计算域](figures/fig01_domain.png)和[网格](figures/fig02_mesh.png) | 保留原生远场、对称面和六组飞机壁面。箭头表示几何 +x 轴，实际来流与该轴夹角为 18.59°。 |
| [外翼纵向切面](figures/fig03_plane_y3.png) | y = −1.77 m，接近 G–G 主翼测站。风洞的缝翼、主翼和襟翼各有自己的倾斜测压平面。 |
| [近尾迹截面](figures/fig04_plane_x4.png)和[更下游截面](figures/fig05_plane_x5.png) | x = 3.92 m 和 4.42 m，垂直于几何 x 轴。三个切面对同一物理量共用色标范围。 |
| [三维流线](figures/fig_streamlines_3d.png)、[上游视角](figures/fig_composite_3d_upstream.png)和[下游视角](figures/fig_composite_3d_downstream.png) | 外翼上游、翼尖附近各放 9 个种子。流线颜色显示速度比，框内截面显示估算总压系数小于 0.98 的区域。 |
| [风洞 100 孔对照](figures/wind-tunnel-pressure.png) | 用原生壁面读数与 JAXA 试验 009 逐孔配对，压力系数平均绝对差为 1.116。外翼缝翼的分组误差最大，为 2.79。 |

## 试用记录

- Windows、Python 3.12、PyVista 0.47.3、VTK 9.3.1、Matplotlib 3.10.8。流场取自原生 OpenFOAM v2606 的自由空气可压缩稳态 RANS（k–ω SST），运行号 `r049`，第 5600 步。原生单元字段 `U`（m/s）和绝对压力 `p`（Pa）的非有限值均为零。[图件清单与色标范围](figures/figures.json)
- 参考弦长 0.5292 m，来流速度 60.36650 m/s，来流密度 1.13283978 kg/m³，静压 99,685.149 Pa，动压 2,064.099 Pa。总压图采用 Skill 的定密度估算 p + ½ρ∞|U|²。末段计算通过本案例的稳定性检查，网格敏感性和与风洞的偏差仍需考虑。[HLPW-3 官方数据](https://aiaa-hlpw.org/HLPW3/)
- 原版脚本生成计算域与网格图后，在 `figure_plane → draw_streamplot → triang.get_trifinder()` 报 `RuntimeError: Triangulation is invalid`。本地适配关闭这层二维流线叠图，补入原生边界标签并调整三维镜头。VTK 对个别非流形多面体仍报告无法生成等值切面。
- 原体场约 332.4 MB，SHA-256 为 `31f842512f4cb81d696054edcd7e6a61def53d60be7ea70a8b6820061fa88be1`。此页收录后处理图件与测试记录。[原版实测命令](command.txt)
