# NaviField Open

[English](README.md) · **简体中文**

用 NaviField Open 查找开源求解器、复核仿真结果，再用这些结果训练代理模型。可先用 NumPy 在普通电脑上试试 [CPU 自动采样与 POD + GP](docs/cpu-experiments.md)，也可用 PyTorch 训练 [PINN、FNO 和 PINO](docs/field-surrogates.md)。

<img src="docs/images/research-pixel-cover.webp" width="600" alt="像素画中的研究生在工作站观察仿真网格与流线，桌上放着晶格模型和研究笔记。">

**论文里的这张仿真图，我也能用开源软件算出来吗？**

把论文和图号发给你的 coding agent，或者告诉它你想预测产品的哪个量。NaviField 帮它查找合适的开源求解器和可复用的算例，告诉你还缺哪些条件。有适用算例时，你确认后就能在本机复算。

**复制提示词开始试用**

```text
请按 NaviField Open 的助手指南
帮我查找开源求解路线。
https://github.com/navifield/navifield/blob/main/AGENT.md
我的课题：[填写论文和图号，或想预测的工程量]
```

想知道自己的课题能不能算？说说研究对象和最想得到的结果。<br>
[公开提交论文或仿真需求](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml) · [公开反馈 Bug](https://github.com/navifield/navifield/issues/new?template=bug-report.yml) · [准备本地咨询草稿](docs/feedback.zh-CN.md)

无需 GitHub 账号即可试用。想在自己的 GitHub 账号下保留或修改项目？[Fork 一份](https://github.com/navifield/navifield/fork)。

[安装与调用](docs/codex-review.md) · [使用指南](docs/quick-start.md) · [公开案例](examples/cli-v01/README.md) · [最新进展与复现示例](docs/progress.md)
