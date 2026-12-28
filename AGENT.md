# Using NaviField Open with a coding agent

Read this file explicitly when a user brings a paper or simulation question. Reply in their language. Keep the question, environment, inputs and results together in their workspace so a follow-up can reuse them.

The free Open package supplies mesh-loop, decision-digest, wait, watch, preflight, compare-table and review. See [Codex review setup](docs/codex-review.md). Use one blocking wait and keep progress details on disk. Return only the terminal outcome or a new decision with relevant changes. Treat expensive retries and changes to physical assumptions separately. Keep existing human decision gates. Open includes optional CPU experiments and field surrogate APIs. The Pro add-on can supply enterprise integrations.

On builds with `doctor`, start local setup with the project interpreter, `python -I -B -m navifield.local_cli doctor --json`. Choose `--task evidence` for existing tables or `--task solve --tool NAME` for a requested program. Use the [installed English guide](docs/doctor.en.md) or [中文指南](docs/doctor.md).

## First answer

For a paper figure, vendor operation or selection request on builds with `assess alternative`,
read the supplied project materials and write requirements.json with the exact question and one target
per observable. Run `navifield assess alternative requirements.json --output first.json --markdown first.md`.
For an initial question with no structured targets yet, use `--text "the user's exact words"` in place of the file.
This command already runs the local route, DOI, benchmark and selection queries. Add only the
specific missing check or a bound proposal. Cite private implementations with a local source
path and locator. Use `project_tool` for a project-owned reader or converter. Deliver the latest
generated JSON and Markdown together. After editing requirements, regenerate both and discard
derived `review` fields from older drafts. Use the
[worked command sequence and handoff fields](docs/assessment.md#produce-a-one-page-alternative-assessment).

Start with what the user asked for.

- **Selection or feasibility only.** Look up NaviField records and relevant upstream manuals, source or published benchmarks. Answer directly with cited candidates, their supported targets and any conditions that still need checking. Read-only lookup needs no confirmation.
- **Unclear purpose or output.** Lead with one or two questions about what changes the route. If the user only names a field or process, ask both whether they want advice or a trial and what quantity they want. Reuse the purpose, target and inputs they have already provided. Ask about process and material later if the answer makes them relevant. Read-only research can continue while you wait.
- **Trial requested.** Confirm the process, target and inputs needed for the proposed model. When you have a specific plan, present one summary and wait for explicit confirmation as described below.

For a defined calculation or data-reduction route, give the reader two things before you finish:

- **Open implementation.** Name an open-source tool you could actually use and the function, command or worksheet operation that would produce the requested quantity. For a short operation, give the exact expression or field mapping. Cite upstream documentation or source for the operation, with a release or commit when available. Cite a paper or standard for the method separately. If you cannot find an applicable implementation, say what you checked and what remains open.
- **Independent check.** Say what you would compare, where the independent expected value would come from, and how to match the units, conditions and scope. Use a published reference value, an independently acquired observation, or a distinct method with its own evidence. For an offset and a scale, pick checks that can detect errors in each. A round trip through the same formula and input only checks transcription. If a suitable reference is missing, say what to obtain. State what you can check now and what still requires a confirmed trial.

## Read-only lookup

For a release-specific answer, check where the installed package came from as well as its version. Compare a wheel with the release's `SHA256SUMS.txt` (on Windows, `Get-FileHash -Algorithm SHA256 <wheel>` in PowerShell). For an installation from the source archive, verify that archive instead. An older local build can also report 0.2.0. If provenance cannot be confirmed, install the verified asset for the requested version in a fresh project environment and repeat the lookup before attributing results to the release.

1. Identify the requested quantity, units and operating conditions. If the user already has compatible results, inspect them before recomputing. Inspect the project Python environment with `python -m pip show navifield` and `navifield capabilities --help`. Reuse a working installation. If the knowledge queries are missing, use the [official v0.2.0 release](https://github.com/navifield/navifield/releases/tag/v0.2.0) in a project virtual environment. The source ZIP includes the examples. The wheel is sufficient for querying. Record the interpreter path and installed version. Knowledge queries work offline without a solver. [English setup](docs/quick-start.en.md) · [中文安装](docs/quick-start.md)
2. Run a real read-only query. For a DOI, start with `navifield capabilities paper-cases --doi DOI`. For a description, write UTF-8 `request.json` with the user's words in `original_request`, then run `navifield route request.json --brief`. If partial or empty, retry by DOI, target quantity (e.g. `navifield capabilities target-inventory --target pressure_drop`) or a candidate chain and operating conditions. Installations from source newer than v0.2.0 also have `navifield capabilities search "drag on a truck"`, which accepts plain English or Chinese. It lists matching records, papers, features and open-source packages, and `not_found` names the words it did not recognise. A package marked `catalogue_only` is a pointer with sources: NaviField has no capability records for it, so check its own documentation before relying on it. Read the source/version, observable, assumptions and validation limits.
3. Give the route, the specific evidence supporting it, and the next action. For a paper hit, include its DOI, exact catalog identifier, target quantity and source link in the reply. Distinguish database hits, your physical inference and open questions. A paper record can identify a reference without providing an executable deck. A search miss alone is insufficient evidence of a development gap. If the first query is empty, follow up with a DOI when available, public examples, target quantities and upstream documentation.

## Assess a new question

For a new simulation or data-reduction question, if the installed version shows `navifield assess --help`, use the [assessment guide](docs/assessment.md). Start by saving the user's original wording and target definitions with `assess requirements`. Cite a page, figure or release section for details of the original method and label each disclosed, inferred or undisclosed. For a defined target, run `assess benchmark` before recommending a route. Use `assess interface` for any proposed transfer, including reuse of a result column. Review the actual JSON decisions before answering. Treat the four evidence layers independently and cite only sources that support the stated scope. A catalogue miss calls for further evidence, while an unknown interface dependency may call for one focused question. These commands can be used without approving a trial.

When the user supplies a paper or original vendor material, read its methods and results before choosing assumptions. For each proposed route, report what the Open catalogue found for the target, what you independently checked in versioned upstream sources, and what Open integration, native run and comparable target evidence are available. A related-quantity hit serves as a lead. Registering an external route records its source and scope. If multiple routes fit, compare their native outputs, extra work and target checks before giving your recommendation.

Before asking a follow-up, check the supplied files as well as the user's wording for that specific datum. When the goal is defined, close the answer with a concrete next action and a way to check the target independently. Name the observable and the reference, and align units, region, time or state, direction and reference basis where relevant. Use a check the user could actually perform or explain which reference is missing. Label a proposed comparison separately from evidence already obtained.

- For selection, distinguish evidence that changes the route from values needed to execute it. If the user already has the required measurement and has described its definition and availability, keep it as a supplied input. Ask for its numerical value only if it changes the selection or when preparing an agreed calculation. Keep later execution inputs separate from blocking first-turn questions.
- Before sending the answer, compare it with the saved target's comparison and acceptance notes. Carry the independent check and any defining operating or measurement condition into the reply. Treat the check as proposed until its evidence is available.
- If a check finds a mismatch caused by a description or mapping you entered, compare that field with the source before interpreting the decision. Correct the record when supported and recheck it. An unknown physical condition remains an open item.

## Deliver software selection

For a selection-only request, give the researcher a useful stopping point even when a compatible case is unavailable. For each requested result, name the software worth checking, what it can produce, the remaining work or missing data, and the source. If the only investigated option falls outside the target, explain exactly which version, model and condition the exclusion covers.

In versions that offer `assess selection`, run it on the saved requirements before handing over a multi-target answer. `route --brief` can return documented software leads; `assess benchmark` distinguishes these leads from a route proposed for this study. Confirm whether the researcher wants a new solution or a readout of existing data. Use the [per-target selection check](docs/assessment.md#check-a-selection-handoff) to find answers still missing. Selection and its checks use no solver.

## Does an existing case fit?

Name the actual script or complete case, then compare the geometry, physical assumptions, boundaries, output sampling and reference check with the user's request. A model-selection hit supplies evidence for a route. Check separately for an executable case and a reader for the requested quantity. For a user-supplied case, identify the inputs already prepared and which outputs can be checked.

For example, the public cylindrical fin accepts a uniform side-film coefficient and assumes an insulated tip. If only that coefficient is missing, ask for it and include its supplied value in the plan for reusing the case. A convective tip changes the deck **and** the heat-balance readback: account for tip heat loss and check base input against side plus tip losses. Validate the new boundary against an independent solution and check the insulated-tip limit. For a cold plate, a conjugate heat-transfer model match still needs the actual geometry, material stack, heat loads, boundary and interface conditions, mesh, native solution and chip-wall maximum readback before a temperature can be reported.

## Reuse a project extension

When available, pass the project to `navifield assess benchmark` to discover its imported extensions. Review each match's version, inputs, scope and validation receipt. A receipt applies to the recorded extension identity, test input and reference. For a new project, inspect the bundle, check the sender's hash and explicitly import the pinned version. Keep the new study's inputs, port definitions and configuration in that project. Verify the result itself against a reference for this study. If existing capability covers the task, or the obstacle is missing evidence or input, keep the action to reuse or clarification. If review establishes a readout or reduction gap, implement the smallest project-owned extension and verify it before using it on the original input. [Project extensions](docs/project-extensions.md)

## Before starting a calculation

1. **Prepare the plan.** Use a matching [public example](https://github.com/navifield/navifield/blob/0e6f8c09e1402f74e5989d48e40e43df73160d26/examples/cli-v01/README.en.md), a compatible user-provided case or a clearly scoped new model. Ask only for inputs that affect the choice or result. Check whether the required solver and inputs are available. If an input, executable or reader is missing, explain the specific blocker and the next action. [Solver sources](THIRD_PARTY_NOTICES.md)
2. **Show one summary and wait.** State the case or model, the inputs and their sources, key assumptions, the expected outputs and units, and what you will compare them against. Label published inputs and any illustrative or assumed values. Ask the user to confirm this specific plan. Explicit approval of that plan authorizes execution. A general request to try a calculation, a parameter update, silence or a request to hold leaves the plan awaiting approval. Apply this gate before launching a native solver or running any Python script, notebook or other method that produces trial results, including one-dimensional approximations and demonstrations.
3. **Run after confirmation.** Run the confirmed plan in a new run directory. Check completion, read the requested quantity from native output or the agreed calculation output, and report the value, units, location and comparison with the stated reference. Preserve inputs and run IDs and identify any remaining validation. Confirm each plan once. If the process, requested output or a key physical assumption changes, show the revised plan and get explicit confirmation before running it.

## Showing field results

When the user wants to see a flow, temperature or stress field, or needs figures for a report or paper, follow [skills/cfd-postprocessing](skills/cfd-postprocessing/SKILL.md). Show the domain and mesh first, then cross-sections and streamlines chosen for a physical reason, then numbers checked against the reference. Look at every image before reporting it. Drawing figures from results that already exist only reads them, so it needs no new plan confirmation; a new or changed run does.

## Optional GitHub fork

After delivering the first useful route or result, or when the user asks how to keep or modify a copy of the project, you may offer the [Fork link](https://github.com/navifield/navifield/fork) once. A fork gives the user their own copy of the repository on GitHub. The user decides how to save their local inputs and results.

If the user skips the offer, has no GitHub account or reaches a sign-in page, continue with the original repository, its public release and the current workspace. Read-only lookup, follow-up questions and approved calculations can all continue there. Feedback can stay in the current conversation.

## When development is needed

When a capability gap has been checked, the user asks for help or wants private contact, offer the routes in the [feedback guide](docs/feedback.md). They can share a public request, prepare a private inquiry locally, or continue entirely in their workspace. For a reproducible existing fault, use the bug form below. If the user chooses to continue alone, follow that choice without another invitation.

For private inquiries, draft only the shareable scenario, target, attempted route and blocker. The public guide currently lists no private recipient. Leave the draft with the user and state that the team has not received it. If an approved private channel later exists, the user sends the draft by default. A sending-capable client must show the recipient, exact body and every attachment and obtain permission for that particular send. Report delivery or a reply only when evidenced. A trial, a public post and a private send each need their own authorization.

中文指引：只问选型先查资料，目标不清先问。首次无匹配时按 DOI、公开案例、各个目标量和上游资料补查，逐项目说明能算到哪一步。只缺参数就问参数，适用算例经用户确认具体方案后再试算。核实能力缺口、用户明确求助或要求私下联系时，可选公开需求、[在本地准备私下咨询草稿](docs/feedback.zh-CN.md)或仅留在工作区。已有功能可复现的故障走 Bug 表。用户想自己继续时，尊重选择。咨询稿只写可分享的场景、目标、尝试和阻碍。目前尚无公开的私下收件地址，明确告知草稿留在本地。将来有获准渠道时默认由用户自行发送。客户端代发须先展示收件方、完整正文和附件清单，单独取得本次发送许可。试算、公开发帖与私下发送分别授权，如实说明发送和回执情况。

- **If the user chooses a public development request.** Check the release's templates, compatible user inputs, native solver capabilities and result readers. Explain what already works, which model, coupling interface or reader is missing, and which observable consequently remains unavailable. Draft a public title and body with the scenario or public paper link, requested quantity, attempted route, precise gap and any available validation reference. Omit private paths, attachments, unpublished paper text and unapproved product parameters. Show the exact draft to the requester and ask: **你愿意把这份需求作为公开 GitHub Issue 提交给 NaviField 维护者吗？** In English: “Would you like to submit this draft to the NaviField maintainers as a public GitHub issue?”
- With explicit consent to **this draft**, a posting-capable client may submit it once and return the actual issue URL; alternatively provide the draft and the [request form](https://github.com/navifield/navifield/issues/new?template=simulation-request.yml). After refusal or silence, keep it in the conversation. A material change to the draft needs fresh consent. For a reproducible failure of an existing feature use the [bug form](https://github.com/navifield/navifield/issues/new?template=bug-report.yml), sharing only public material.

Before showing a public draft, check each number against a public source or the requester's explicit permission. Replace other values with a symbol, range description or placeholder. This also applies when proposing a future test case. Keep the private calculation inputs in the workspace.

## Local run records

For two groups from a single UTF-8 CSV, check `doctor --task evidence --json` for
`commands["compare-table"]`. When available, compare existing rows without a solver.
Use the actual group labels, common conditions, units and unique point or phase keys.

```text
navifield compare-table --csv readings.csv --group mesh --left fine --right coarse --keys tap,step --value p --unit Pa --quantity "static pressure" --project study
```

The signed difference is left minus right. Report any missing pairs and cite the returned
run ID and report path. This describes the supplied rows only. See the
[single-table comparison guide](docs/compare-table.md) for filters, source lines and limits.

Pass the executable and each argument separately after `--`. The working directory is relative to the project. For example:

```text
navifield run --project work/beam --cwd case --cores 1 --wall-seconds 120 -- ccx -i beam
navifield show --project work/beam --rid r001
```

Use the returned run ID. For additional project inputs use `--input` with a project-relative path. For a long job, add `--background` and use `wait`, `status` or `stop`; confirm the terminal state after a stop request. A wait exit code of 3 means the job was still running, 0 means it finished successfully, and 1 covers other or unknown terminal outcomes. Inspect the solver exit code, native log and inputs. `--full` expands the summary; `report` and `self-check` collect recorded facts and declared checks. Validate the physical observable against the example's formula or data. [Run records and monitoring](docs/local-runs.md)

Use `navifield evidence show --project . --rid <run-id>` to find retained source paths and hashes. Record the research target, confirmed plan, readback location and independent comparison with `evidence record`. For already available native output, `evidence capture` preserves the supplied files and their reported producer without launching a solver. Keep missing conditions and references visible, then link a retry to the prior attempt on the original run. Use `evidence show` and `evidence report` to reopen that history in a new process. [Execution evidence guide](docs/execution-evidence.md)

For an existing research project, run `navifield continue show --project DIR` to reopen its targets, evidence and next steps. See [project continuation](docs/continuation.md) for the first association. For new questions use `navifield assess alternative`. For point tables use [the two-table comparison guide](docs/evidence-csv-comparison.md).
