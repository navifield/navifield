# 维护求解器知识库

[English](capability-database.en.md)

离线知识库分两层。

- **能力记录**说明某个版本的求解器能算什么、需要哪些输入和条件、证据在哪里。目前有 9 个软件。
- **软件目录**为每个开源软件提供一条简短信息：领域、许可证、最近核对的版本、使用前先检查什么，以及来源。`catalogue_only` 表示该软件还没有能力记录。

`navifield/capability_data` 中的 JSON 文件是源数据，`capabilities.sqlite3` 由它们生成。

## 添加软件

1. 把 `navifield/capability_data/software/su2.json` 复制为 `<id>.json`，替换所有字段。文件名须与 `id` 一致，可用领域见 `navifield/software_catalog.py`。
2. 逐个打开所引用的来源。许可证以项目自己的许可证文件为准，版本以发布页为准；找不到发布日期时填 `null`。
3. 在 `evidence` 中写明每个来源证实了什么，`checked_on` 填阅读当天的日期。
4. `summary` 和 `check_first` 用中英文各写一份。`check_first` 是工程建议，只写新手容易忽略的要点。

目录中的许可证编号是简写，是否允许使用后续版本大多未核对。再分发前请阅读所链接的许可证原文。

## 添加能力记录

写入 `navifield/capability_data/<solver>.json`，并把编号加入对应的 `manual_modules` 条目。引用同一版本的官方文档。没有实际运行过的计算，`integration`、`workstation` 和 `reference` 留空。每个证据来源须为公开链接、本仓库中的文件，或 `[internal evidence path withheld]`。

## 增加搜索词

编辑 `navifield/capability_data/search/terms.json`。`groups` 中同一行的词含义相同。`related` 是单向的：问题中出现 `asked` 里的词时，也查找 `look_for` 里的词。把没搜到的问题加入 `tests/data/search_questions.json`。

## 重新生成并测试

在仓库根目录运行，并先用 `python -m pip install -e ".[test]"` 安装本仓库。生成程序不会覆盖已有文件，请先删除 `navifield/capability_data/capabilities.sqlite3`。

```
python -c "from navifield import capability_kb; capability_kb.build()"
python -m pytest tests/test_capability_database.py
```

JSON 文件和重新生成的索引须一起提交。发布前运行 `python tools/check_catalogue.py`，它会报告失效链接和更新的版本，不修改任何文件。
