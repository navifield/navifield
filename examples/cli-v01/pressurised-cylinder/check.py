"""Compare a pressurised-cylinder result with the exact Lamé solution. Needs only Python.

    python check.py work/cylinder

It prints one line per check and returns 1 if any of them fails.
"""

import json
from math import hypot, log2, sqrt
from pathlib import Path
import sys

# The problem, written out again on purpose: a wrong input in solve.py must not pass.
INNER_RADIUS, OUTER_RADIUS = 0.05, 0.10  # m
PRESSURE = 100e6  # Pa
YOUNG_MODULUS, POISSON_RATIO = 200e9, 0.3

# Limits for the finest mesh. An independent NumPy solution on the same cells gave 2.0e-7,
# 6.4e-4, 8.6e-4 and 3.4e-8 for the four errors, and orders 4.0 and 2.0.
MAX_DISPLACEMENT_ERROR = 1e-6
MAX_STRESS_ERROR = 2e-3
MAX_FORCE_ERROR = 1e-6
MIN_DISPLACEMENT_ORDER = 3.5
MIN_STRESS_ORDER = 1.7

# Lamé: radial stress = MEAN - SPREAD / r^2, hoop stress = MEAN + SPREAD / r^2.
MEAN = PRESSURE * INNER_RADIUS**2 / (OUTER_RADIUS**2 - INNER_RADIUS**2)
SPREAD = MEAN * OUTER_RADIUS**2


def exact_radial_displacement(r):
    nu = POISSON_RATIO
    return (1 + nu) / YOUNG_MODULUS * ((1 - 2 * nu) * MEAN * r + SPREAD / r)


def exact_von_mises(r):
    radial, hoop = MEAN - SPREAD / r**2, MEAN + SPREAD / r**2
    axial = 2 * POISSON_RATIO * MEAN  # plane strain
    return sqrt(((radial - hoop) ** 2 + (hoop - axial) ** 2 + (axial - radial) ** 2) / 2)


def level_errors(level):
    """Root-mean-square errors over all nodes, relative to the size of the exact values."""
    error = size = 0.0
    for x, y, ux, uy in level["displacement"]:
        r = hypot(x, y)
        exact = exact_radial_displacement(r)
        error += (ux - exact * x / r) ** 2 + (uy - exact * y / r) ** 2
        size += exact**2
    displacement = sqrt(error / size)
    error = size = 0.0
    for x, y, value in level["von_mises"]:
        exact = exact_von_mises(hypot(x, y))
        error += (value - exact) ** 2
        size += exact**2
    return displacement, sqrt(error / size)


def check(results):
    """Return a list of (name, value, limit, passed)."""
    levels = results["levels"]
    errors = [level_errors(level) for level in levels]
    finest = levels[-1]
    # Hoop stress over the cut wall has to hold back the pressure on the opening.
    force = finest["cut_force"] / (PRESSURE * INNER_RADIUS) - 1
    peak = max(value for _, _, value in finest["von_mises"]) / exact_von_mises(INNER_RADIUS) - 1
    rows = [
        ("displacement error", errors[-1][0], MAX_DISPLACEMENT_ERROR),
        ("von Mises error", errors[-1][1], MAX_STRESS_ERROR),
        ("peak von Mises error", abs(peak), MAX_STRESS_ERROR),
        ("force balance error", abs(force), MAX_FORCE_ERROR),
    ]
    rows = [(name, value, f"<= {limit:g}", value <= limit) for name, value, limit in rows]
    for index, name, least in (
        (0, "displacement order", MIN_DISPLACEMENT_ORDER),
        (1, "von Mises order", MIN_STRESS_ORDER),
    ):
        ratio = errors[-2][index] / errors[-1][index] if errors[-1][index] else float("inf")
        rows.append((name, log2(ratio), f">= {least:g}", log2(ratio) >= least))
    return rows


def main(folder):
    results = json.loads((Path(folder) / "results.json").read_text(encoding="utf-8"))
    rows = check(results)
    print(
        f"DOLFINx {results['dolfinx_version']}, {results['solver']}, "
        f"{results['processes']} process(es)"
    )
    for name, value, limit, passed in rows:
        print(f"{'PASS' if passed else 'FAIL'}  {name:<22} {value:.3g}  ({limit})")
    return 0 if all(row[-1] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
