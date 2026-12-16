# 参与开发

**简体中文** · [English](#contributing)

在独立 Python 环境执行 `python -m pip install ".[test]"`，再从解压根目录执行 `pytest` 验证命令行安装、运行记录和翅片模型。（测试同时包含 unittest 和 pytest 风格的用例，仅用 `python -m unittest` 会漏掉 `tests/test_fin_conduction.py`。）修改 `skills/cfd-postprocessing` 时改装 `".[test,plots]"`，缺少绘图依赖时其出图测试会跳过。修改求解器输入或结果读取时，请记录使用的公开输入、运行命令、求解器版本、观察值和单位。修改求解器知识库或软件目录时，见[知识库维护说明](docs/capability-database.md)。

提交前请阅读 [Developer Certificate of Origin 1.1](https://developercertificate.org/)，确认有权提交该改动后使用 `git commit -s` 添加 Signed-off-by。提交说明写明解决的问题和复现步骤。贡献沿用本项目的 Apache License 2.0。请使用有权公开的输入和示例。

## Contributing

In a separate Python environment run `python -m pip install ".[test]"`, then run `pytest` from the extracted root to check the CLI installation, run records and fin model. (The suite mixes unittest- and pytest-style tests; `python -m unittest` alone skips `tests/test_fin_conduction.py`.) When you change `skills/cfd-postprocessing`, install `".[test,plots]"` instead: its figure tests are skipped without the plotting packages. When you change solver inputs or result readers, record the public inputs, command, solver version, observed values and units. To change the solver database or software catalogue, see [Maintain the solver database](docs/capability-database.en.md).

Before submitting, read the [Developer Certificate of Origin 1.1](https://developercertificate.org/) and, once you confirm you have the right to submit the change, add a Signed-off-by line with `git commit -s`. Describe the problem solved and how to reproduce it in the commit message. Contributions are licensed under the project's Apache License 2.0. Use only inputs and examples you are entitled to publish.
