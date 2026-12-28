# JAXA 着陆构型的外翼与翼尖流场

[English](README.md) · **简体中文**

[CFD 后处理 Skill 的真实算例试用](skill-trial/README.zh-CN.md)收录计算域、网格、切面、三维尾迹图、风洞对照，以及这次实跑发现的兼容问题。

也想把自己的翼面压力与风洞测点对上？可以先[准备本地咨询草稿](../../../docs/feedback.zh-CN.md)，或[公开提交目标量](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml)。

![示踪标记在 JAXA 半模的外翼和翼尖附近沿稳态流线运动](wingtip-preview.gif)

[播放或下载粒子示踪短片 · 8 秒，1.29 MB](wingtip-tracers.mp4?raw=1)

亮端表示运动方向。示踪标记沿 99 条从同一稳态速度场积分得到的流线移动。播放速度已放慢，画面展示固定速度场中的输运方向。

![从下游观察翼尖，色标给出局部气流速度](wingtip-closeup.jpg)

[播放或下载速度着色短片 · 10 秒，1.96 MB，1080p](wingtip-streamlines.mp4?raw=1)

镜头从半模全景转向外翼，保留 12 条流线。沿线颜色对应局部速度大小，单位为 m/s。

## 计算工况与风洞对照

两段视频都来自带短舱的 JAXA Standard Model 着陆构型。客户侧 coding agent 准备算例，Windows 原生 OpenFOAM 求解自由空气中的稳态 RANS，NaviField Open 开发候选版记录运行及结果来源。画面采用细网格运行 `r049` 第 5600 步的速度场，共 3,458,035 个单元，迎角 18.59°、马赫数 0.172、雷诺数 193 万。

按 JAXA 风洞运行 009 的两个测站配对，100 个测孔的压力系数平均绝对差为 1.116。外翼缝翼一处实测为 −9.263，计算为 −3.816，预测低估了当地吸力。对照修正后的风洞整机力，升力低 33.2%，阻力高 20.7%。[HLPW-3 官方几何与风洞数据](https://aiaa-hlpw.org/HLPW3/) · [同构型的壁面建模大涡模拟论文](https://doi.org/10.1017/flo.2021.17)
