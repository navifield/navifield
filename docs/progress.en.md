# Development update · Build a training set on a CPU

**English** · [简体中文](progress.md) · [Home](../README.md)

Try selecting simulation cases under a fixed budget, solving for temperature and training a surrogate. This branch includes a self-contained example that runs with the base Open dependencies and NumPy. It needs no GPU, PyTorch or external case files. Published packages may differ from this checkout.

## Run the plate example

From the source root, use a Python environment with the dependencies above. Choose an output directory that does not exist yet.

~~~sh
python -m examples.surrogates.plate_study plate-run
~~~

Open `plate-run/study/report.json` for errors by test case. The batch history and validation results are in `study/freeze.json`. Use `archive/pins.json` to find the sample table and its digest.

[The example](../examples/surrogates/plate_study.py) varies conductivity and heat source position on an 11×8 grid. It solves the steady heat equation for selected cases from a pool of four corners and 32 Latin hypercube candidates. After 12 initial cases, it adds two batches of four using distance, model uncertainty and equation residuals. Five validation cases track progress. The program reloads the model and saves predictions before solving the six test cases.

| Local CPU run | Result |
|---|---:|
| Direct solves | 20 training + 5 validation + 6 test |
| Worst validation field RMSE after 12, 16 and 20 training cases | 0.809, 0.502, 0.142 K |
| Mean of the six test field RMSEs | 0.106 K |
| Largest test field RMSE | 0.198 K |

This is a synthetic numerical problem. Errors are relative to the same discretized solver. There are no physical measurements. The example does not establish a fixed saving in solve count at equal accuracy.

## Connect a research problem

1. [Assess the question](assessment.md) and [check the quantities](quantity-interface.md), including units and operating conditions. Supply the problem-specific equations, geometry, boundaries and quality checks in the project.
2. [Monitor jobs](live-workflows.md), [reopen evidence by run ID](execution-evidence.md) and [export samples](sample-bundle.md) with units, provenance and groups.
3. Connect a solver or archive reader to the [CPU experiment API](cpu-experiments.md). Choose random, Latin hypercube, full factorial or optional Sobol designs. Compare farthest-point selection with active sampling. Proper orthogonal decomposition (POD) compresses training fields. Gaussian processes (GPs) predict the mode coefficients from case parameters. Budget validation and test cases separately.
4. With PyTorch, try the [field surrogate example](field-surrogates.md) to compare PINN, FNO, PINO with explicit physics residuals, and interpolation.

~~~sh
python -m examples.surrogates.manufactured neural-run --steps 150
~~~

The manufactured membrane and transient heat solutions vary linearly with load. Interpolating between two training endpoints beat all three neural models in both examples. Check a simple baseline before increasing model complexity.

The sampling workflow supports scalar conditions and fixed uniform 2D grids. One axis may represent time. Each physical group has one row. Combine frames or select one mesh version upstream. Open provides reusable interfaces. Pro handles enterprise solvers and application-specific models.
