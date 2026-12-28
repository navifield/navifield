# 单块分段网格的 Windows 优化与复检

`navifield.mesh_block` 只运行已核对的 Windows OpenFOAM v2606 `blockMesh`、标准 `checkMesh` 和 `checkMesh -allTopology -allGeometry`。它不启动求解、不导入用户库、不读取原算例的 `controlDict`，不支持任意脚本。每轮在独立目录写入纯网格所需的最小字典。

## 预览、批准与运行

```text
python -m navifield.mesh_block optimize --dict D:/input/system/blockMeshDict --tool-json D:/tools/tool.json --project D:/NFJobs/trial-a --max-rounds 4 --max-cells 352512 --wall-seconds 600
```

上面只读输入及本机程序，返回一行预览 JSON。核对方案和工具后，用户确认整批范围才可用同样命令加 `--execute --approve <approval_sha256>`。摘要绑定原始字典、模式、输出路径、工具配置及程序、控制逻辑、轮数、时限、单元上限和允许的调整范围。请选独立的本地短路径，限 100 字符、ASCII 字母数字与 `_-. /:` 中除空格外的字符。禁止链接及源目录内输出。程序拒绝复用已有的 `project/mesh-block` 批次目录。

- `optimize` 在本机按实测结果继续，达标即停，最多四轮含原始基线。每个网格工具最多 90 秒，整个批次最多 600 秒，每网格不超过申报上限且至多 100 万个单元。Windows Job 采用 Open 的 ResourceOwner，单核额度、4 GiB 提交内存上限，异常或中断时清理进程树。
- `once` 每次只执行同一底层的一轮。首轮同样预览并确认。仅当状态为 `continue` 时，在原命令和审批参数后加 `--previous <details>`。省略 `--grading` 时按实读结果选择下一轮。需要人工调整时可同时加 `--grading x1,x2,x3,y1,y2,y3,z1,z2`，各值为该段末单元宽除以首单元宽，介于 0.25 与 4 之间，x2、y2、z2 必须为 1。首轮固定为原始值。不得重复试过的组合。轮与轮之间的判断时间计入同一批次的连续墙钟。
- 两种模式使用各自独立项目及摘要。Python 宿主可调用 `navifield.mesh_block.run(mode, dictionary=path, tool_json=tool, project=out, max_rounds=4, max_cells=352512, wall_seconds=600, execute=False, approve=None, previous=None, grading=None)`。传入人工渐变时使用八个数的列表。

## 工程范围和判据

输入限显式 ASCII 单块、标准次序轴对齐长方体、三个方向分别 3、3、2 段的 `simpleGrading`，各段原始渐变比为 1。须写明实际分段长度及每段单元数，段长之和等于对应边长，每段至少两个单元。仅支持 wall、patch、symmetry 与 symmetryPlane。禁止变量、外部引用、动态代码和附加条目。

保留各轴物理端点、分界坐标、分段数、各段单元数、外形、边界类型和面数。固定 x、y 中段及 z 末段。依据网格点反算实际相邻宽度，在发生突变的可调段上二分求解几何渐变比，直接以约 1.78 的接缝宽度比为目标。首轮已满足全部检查时不做调整。每次重新运行生成与两次检查，对照实际坐标、单元与边界清单和原生日志。缺失或冲突的检查不能放行。

| 指标 | 判据 |
| --- | --- |
| 标准、扩展检查 | 均以 Mesh OK 和 End 正常结束，单连通区 |
| 最小面插值权重 | ≥ 0.35 |
| 最小相邻单元体积比 | ≥ 0.50 |
| 最大纵横比 | ≤ 10，且严格不高于原始基线。按两遍日志的十进制原值比较，允许增量为 0 |
| 最大非正交角、最大偏斜度 | ≤ 0.01°、≤ 0.001 |
| 体积、分区 | 正体积，坐标和体积读回与约束相符 |

预览中的 `plan.aspect_policy` 明确纵横比严格不升。每轮的 `aspect_check` 保存基线及当前十进制读数 `baseline_raw`、`current_raw`，增量 `delta`、`delta_decimal` 和判断 `strict_pass`。任意正增量都会阻止通过。相对增量在 0 至 1e-12 之间时，`near_rounding` 提示可能存在舍入影响，终态为 `needs_decision`。提示阈值不参与放行。

`details` 指向整批目录，`round_dir` 指向本轮目录。查看 `request.json`、`case/system`、`case/constant/polyMesh`、`blockMesh.log`、`standard.log`、`extended.log`、各程序的 `owner.json` 以及 `record.json`、`result.json`。各段实测首末宽度以米计，体积以立方米计。终态写入 `terminal.json`。无改进、纵横比恶化等情况返回 `needs_decision`。失败、取消、预算耗尽或历史不完整时不能按同一批次继续。退出码 0 表示预览、单轮可继续或网格达标，1 表示需要判断或预算与取消，2 表示输入或运行错误。网格通过不证明求解精度、网格独立性或实验吻合。
