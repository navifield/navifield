# NaviField Open 终端和 Codex 接入

Open 免费提供通用仿真工具。模型负责理解目标和判断变更，脚本负责建网、质量复检、数值监控、归档和复核。Pro 与 Open 使用同一套通用命令。企业版的增量是专用求解器、特定对象的物理配置和代理模型。登记一个企业扩展不代表本机已经安装对应软件、载入权重或通过验证。

## 减少对话中的数据传输

- 复核 CSV 时，省略 `--project` 会在输出 HTML 旁创建同名 `.evidence` 目录。已有同名路径时停止，须显式选定项目。`review --brief` 仅返回前 12 对与总体统计，原始结果完整保存在 HTML 和 JSON。可加 `--cases 案例目录 --mesh-counts`，分开核对 ASCII 网格标签与显式 hex 字典估算。只读取 points 和 faces 表头。单个标签文件限 32 MiB、400 万面，不支持的格式保留错误说明，不能替代质量检查。
- 单流体 STEP 建网使用 Astra。按[绑定说明](astra-mesh-binding.md)登记受信工具，用 `mesh-loop --step` 预览[批次方案](mesh-step-batch.md)，确认摘要后执行。已有网格记录可用 `mesh-loop --replay` 离线复核。
- 旧版单文件命令保留。多源 `watch` 支持组合日志、批次状态和监测表，脚本逐源读取，按目标或异常返回。只测静态文件用 `--snapshot`。动态与静态文件混用时检查各源的 event，不能从单个样本数达标推断全部结束。

在项目中试用时，可将下文的 `--skills-dir` 设为工作区内的 `.agents/skills`，并将 `--workspace` 设为该工作区。绑定包含本机绝对路径，请不要把 `scripts/local.json` 提交到仓库。

## 安装与发现

使用项目解释器安装相应 wheel。Open 发行名为 `navifield`。若需要企业扩展，可在同一环境安装匹配的 `navifield-pro`，由包管理器核对 Open 版本。请勿把同名的历史 Pro wheel 装进该环境。运行 `navifield doctor --task evidence --json` 检查命令与依赖。

普通终端可以直接运行下文命令，不需要 Codex 技能或 Pro。可选的 Codex 接入使用 Python 3.11+ 的安全路径模式。以下在 Open 项目根目录或安装目录的 `share/navifield` 执行。将示例目录替换为本机可信安装路径。包根应直接包含 `navifield/local_cli.py`。

```powershell
python -I -B tools/install_codex_review.py --open-root C:/NF/site-packages --workspace C:/Studies/Workspace
```

- `--workspace` 可省略，表示只注册技能。传入现有工作区时，安装器为该目录添加[仿真调用指引](../tools/cfd-workspace.md)。已有其他 AGENTS.md 将保留。需要时将指引合并到已有规则中。新会话会发现新配置。
- 默认地址为 `$CODEX_HOME/skills/navifield-cfd`，未设置时为 `~/.codex/skills/navifield-cfd`。可用 `--skills-dir` 指定父目录。本机 `scripts/local.json` 含解释器地址、安装根和关键文件摘要，勿随工程传出。安装器不会修改 PATH。
- 更新使用 `--update` 并指定新版根目录。用 `--open-python` 和 `--pro-python` 指定依赖已备妥的解释器。版本标签是安装者标注。关键文件改变需要重新核对并绑定，摘要不覆盖全部依赖和外部数据。
- 若需查看企业扩展，在安装或更新时附加 `--pro-root C:/NF/site-packages`。可用 `--update --without-pro` 移除企业绑定而保留安装文件。旧 Pro 只有预检入口时，新 Open 仍可独立工作。移除技能时，可将安装目录移出技能搜索路径并移除自己添加的工作区指引。
- 在技能目录运行 `python -I -B scripts/nf.py status --brief` 检查可用命令。用 `pro-extensions` 查看企业能力的适用范围和限制。普通流程用 Open 即可。若需方法检索，可用技能的 `lookup --text "pressure loss" --search quantity=pressure_drop`。

## 让作业自己等待

```powershell
navifield wait --project study --rid r001 --timeout 3600
navifield watch --log run/log.solve --interval 5 --stall 900 --timeout 3600 --events progress.jsonl
navifield watch --status-json batch/status.json --snapshot
navifield watch --csv results/series.csv --time-column 1 --value-column 3 --samples 200 --timeout 1800
```

已登记的作业使用 `wait` 读取控制器和作业状态。外部作业用 `watch` 读取一个本地数据源，只在返回时打印一个 JSON。详细记录保留在原文件，`--events` 可创建独立的变化日志。重复读取同一进度不追加心跳。长时间任务由本地进程维持等待，工具会话返回进程编号时继续等待原进程，避免每隔几秒重新询问模型。

- 日志需对应单次 OpenFOAM 作业。跟踪时间步、残差、Courant 数和致命标志。可传明确的 `--max-co`。遇到替换、截断或致命错误返回检查，未请求终止求解。End 只表示日志出现结束标记。
- 批处理状态需包含 `alive` 布尔值、`done` 整数和非空 `plan` 数组。可读取 `current_phase`、`state`、`time_s`、`recent_co`、`recent_residuals` 和 `issues`。历史快照里的心跳只描述采样时刻。仅更新时间戳不算求解进展。
- 表格为严格递增时间的无表头数字 CSV。列号从 1 起。均值是已收完整行的算术平均，非均匀采样需另算时间加权均值。未换行尾行等下一批写入。请先核对列定义、单位和采样窗口。
- `watch` 退出 0 表示取得快照、结束标记或计数目标，1 表示异常或需判断，2 表示输入、调用或格式错误，3 表示超时或停滞。上述状态均不能证明工程收敛。监控器不会连接 HPC、停止作业或调用任何模型。

## 网格循环与关键决策

```powershell
navifield mesh-loop --replay mesh-history --project audit
navifield mesh-loop --step fluid.step --project study --astra-root C:/NF/astra-snapshot --astra-python C:/NF/runtime/Scripts/python.exe --tool-json C:/NF/tool.json --revision $revision --divisions 12 --max-rounds 2 --max-cells 100000 --wall-seconds 300
navifield decision-digest first-run second-run
navifield decision-digest first-run --request-id $id --evidence failure_locations
```

- 历史重放读取 Curve 的 `all-mesh.json`，按样本、版本及实际父子关系统计。历史通过和本次运行独立记账。早期 Auto 使用同名文件但判据不同，缺少 `phase_match` 或 `original_admission` 时拒绝统计。
- 原生网格需要单独准备本机可信的 Astra 网格工具快照、匹配的 Python、Gmsh 和 Windows OpenFOAM 工具。指定 `code.json` 对应的完整版本，必要时用 `--astra-site` 明确提供依赖目录。Open wheel 自带控制器，未内置外部引擎。输入为已提取的毫米制单流体 STEP，支持配套端口依据。多区域和不明物理变更需另行处理。
- 默认只预览。确认网格方案后，以相同参数追加 `--execute --approve <approval_sha256>`。分段列表和尝试数是上限，单元数在网格读回后检查。按已确认的步骤调用现有 JobManager，复查原网格和优化网格，符合条件时对父网格做一次局部修复。质量或几何保真不足时保留失败证据。命令不运行流场求解，不自行放宽门槛。
- 工作台的 D1 至 D6 决策由原流程发布。`decision-digest` 只读请求、局部证据和用量，按需取 `options`、`mesh_attempts` 或 `failure_locations`。相同请求的去重不等于有效缓存命中。模型按新增事实选择已注册的动作，原宿主负责校验和执行，B/C 级保留人工决定。缺少真实用量时保持未知，避免把离线分词数计入实际费用。

## 预检、对照与第二次复用

```powershell
navifield preflight --scan ./cases
navifield review --csv readings.csv --group mesh --left fine --right coarse --keys tap,step --where mode=steady --value p --unit Pa --quantity "静压" --project records --cases ./cases --out review.html
navifield review --reuse review.json --csv next.csv --project second --cases ./new-cases --out next.html
```

`navifield-preflight` 与 `navifield preflight` 共用同一实现。只检查本地真实目录，拒绝网络目录、链接和联接点。`read_only` 是有效的受限结果。`plannable` 只表示可生成计划。请保留自定义库、源项和边界。

`review` 复用[单表对照](compare-table.md)。省略 `--cases` 仅对照。以 `--note` 同步写入工程判断。输出独立 HTML 及同名 JSON，保留原表快照、行号和证据编号。退出 1 表示不完整配对，2 表示输入或检查错误。不同来源的表与算例应分别核对版本。

`--reuse` 只复用列、左右值、单位、配对键和过滤条件，命令行可覆盖，显式 `--where` 会整体替换旧筛选。数据、目录、预检、备注及结论不从旧项目继承。更换物理量、方法或边界后，应重新核对匹配条件和工程含义。
