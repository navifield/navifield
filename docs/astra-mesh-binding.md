# 一次注册已验收的本机 Astra 网格工具

供已安装 Open 与 Codex 技能的本机使用。需要经过核验的 Astra 快照、Python 环境、OpenFOAM 工具和完整的 40 位小写源码版本号。注册只生成数据文件，不运行 Astra，不授权任何网格或求解作业。

在受信任的 Open 源码根目录或安装包的 `share/navifield` 目录运行。以下为 PowerShell 示例，替换为已核实的绝对路径。把 JSON 放到独立于项目的、仅本机可信用户可写的现有目录，文件名必须未使用。

```powershell
python -I -B tools/bind_astra_mesh.py --trust-local --astra-root D:\Astra\source --astra-python D:\Astra\runtime\Scripts\python.exe --tool-json D:\Astra\Workbench\tool.json --revision $revision --output D:\NFConfig\mesh.json
python -B tools/install_codex_review.py --update --astra-binding D:\NFConfig\mesh.json
```

如果隔离解释器找不到 Open，首行加 `--open-root` 指向受信任的 `navifield` 包的父目录。仅在需要额外依赖时显式指定 `--astra-site`，指向已核验的 `site-packages`。注册会核对路径、源码清单、解释器、工具配置，以及 Astra 静态 `BINS` 表中的 `checkMesh`、`gmshToFoam`、`transformPoints` 程序摘要。额外依赖目录只检查路径，不验证目录中每个依赖包。摘要不能证明陌生来源可信。

注册后，用安装的技能脚本预览，示例采用默认技能目录。

```powershell
python -B "$HOME\.codex\skills\navifield-cfd\scripts\nf.py" mesh-loop --step D:\Study\fluid.step --project D:\Study\runs --mode layered
```

核对每个 STEP、模式与资源预算。仅在用户确认本次计划后，沿用同一条命令和参数并补上 `--execute --approve <本次预览返回的 approval_sha256>`。绑定不保存执行许可。直接使用 Open CLI 仍可显式传入全部安装参数。若安装内容改变，重新核验并用新 JSON 重新绑定。移除技能中的绑定可运行 `python -B tools/install_codex_review.py --update --without-astra`，外部工具与原 JSON 文件保留。
