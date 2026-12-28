# 在本机第一次使用 NaviField Open

启动语：“请用当前项目指定的 Python 和同版安装指南运行 NaviField 环境检查，告诉我这次任务能做哪一步，以及还缺什么。”

打开 PowerShell，把下例的解释器换成本项目实际使用的绝对路径。使用已激活的环境也可以直接运行 `navifield doctor`。用解释器的完整路径可以避开其他环境中同名的 CLI。

```powershell
$py = 'C:\My Project\.venv\Scripts\python.exe'
& $py -I -B -m navifield.local_cli doctor
& $py -I -B -m navifield.local_cli doctor --task evidence --json
& $py -I -B -m navifield.local_cli doctor --task solve --tool ccx --json
```

默认任务 `selection` 检查选型入口和知识库。对已有表格作校核用 `evidence`。这两项均可在没有外部求解器的电脑上完成。`solve` 需要给出具体程序名，也支持目录外的自研工具。遇到重名或者程序没有加入 PATH，可点名检查单一路径，例如 `--tool mysolver --executable 'D:\本机工具\solver bin\mysolver.exe'`。程序名须与文件名一致。

退出码 0 表示当前检查所需项齐备，1 表示存在 `blockers`，2 表示命令参数有误。`tool.status` 分别给出 found、missing、ambiguous 或 invalid_configuration。查找优先使用显式程序路径；其次检查与该名称相关的已有环境配置，例如 ccx 的 NAVIFIELD_CCX_BIN、mpiexec 的 NAVIFIELD_MPI_BIN，以及 OpenFOAM 程序的并行目录、程序目录或项目根目录。配置失效时报告来源。其余程序只查本机 PATH 中的绝对目录。远程路径、链接和重解析点不参与查找。`tool.runtime = not_tested` 表示这次只检查了文件位置。CPU、内存和当前目录磁盘余量是即时快照。权限、DLL、模型规模和运行耗时仍须结合实际任务验证。

`commands` 来自当前解释器载入的命令注册表。`guides` 指出同一安装里的指南路径和可读状态。`path_cli.first` 是绝对 PATH 目录中的第一个本机启动器。显示 other、missing 或 unverified 时，后续沿用同一个 `$py -I -B -m navifield.local_cli`。`install_source.archive_sha256` 是安装器留下的归档摘要，可与提供者的 SHA-256 比较。unknown 或 null 表示此安装没有可归属的记录。源地址、整套环境变量、项目内容均无需提供给外部服务。

若旧版本提示没有 doctor，用同一解释器运行 `-I -m navifield.local_cli --help` 并查看实际子命令。已有同版 wheel 和离线依赖目录时，可以在本地新建环境后使用 `& $py -I -m pip install --no-index --find-links 'D:\离线依赖' 'D:\安装包\完整文件名.whl'`，无需 GitHub 账号。`python_dependencies` 用发行元数据和模块位置核对基础依赖。未经过 DLL 加载或导入运行验证。缺项时可在该解释器运行 `-I -m pip check` 并用匹配版本的离线依赖修复。

若解释器本身无法启动，先在 PowerShell 查看 `Test-Path -LiteralPath $py`、`Get-Command python -All`；装有 Windows Python Launcher 时还可用 `py -0p` 列出本机解释器。用完整路径单独执行 `& $py -I -S -V`。若此步仍失败，记录 Windows 的具体缺失 DLL 或架构错误，用现有可信安装介质修复相应 Python 运行时，再重做环境检查。
