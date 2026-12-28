"""Optional charts from the selected CLI run's retained log and numeric tables."""
import csv
from dataclasses import dataclass
from pathlib import Path

from . import project
from .live_monitor import LogFollower, TERMINAL, _follower, run_tables
from .postprocess import EngineeringReport, ReportFigure, ReportParagraph, ReportSection, _digest, _html
from .run_sources import stage_sources


@dataclass
class Chart:
    title: str
    curves: list
    logarithmic: bool
    axis: str = 'Step / time (as recorded)'
    quantity: str = 'Value (unit not inferred)'


def write_charts(root, rid, charts, *, prefix='plot'):
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
    except ImportError as error:
        raise RuntimeError('Plotting dependencies are unavailable; install navifield[plots]. ' + str(error)) from error
    output_dir = project.resolve_path(root, f'report/{rid}')
    output_dir.mkdir(parents=True, exist_ok=True)
    blocks = []
    for index, chart in enumerate(charts[:24], 1):
        figure = Figure(figsize=(8, 4.2), dpi=110)
        FigureCanvasAgg(figure)
        axes = figure.subplots()
        for label, points in chart.curves:
            axes.plot([p[0] for p in points], [p[1] for p in points], label=label,
                      marker='o' if len(points) < 4 else None)
        if chart.logarithmic and all(value > 0 for _, points in chart.curves for _, value in points):
            axes.set_yscale('log')
        axes.set_xlabel(chart.axis)
        axes.set_ylabel(chart.quantity)
        axes.set_title(chart.title)
        axes.grid(True, alpha=.3)
        axes.legend()
        figure.tight_layout()
        relative = f'report/{rid}/{prefix}-{index:02d}.png'
        path = project.resolve_path(root, relative)
        figure.savefig(path)
        blocks.append(ReportFigure(relative_path=relative, sha256=_digest(path), caption=chart.title, alt_text=chart.title))
    return blocks


def stage_history(root, rid):
    """Read each registered original log with the same metric parser as monitor."""
    run = project.read_run(root, rid)
    terminal = (run.get('execution_state') or {}).get('state') in TERMINAL
    sources = stage_sources(root, rid, terminal=terminal, verify=True)
    charts = []
    for source in sources:
        source['samples'] = {}
        if source.get('issue'):
            continue
        follower = LogFollower(project.resolve_path(root, source['path']), source['solver'])
        follower.poll()
        source['samples'] = follower.native
        if not follower.native:
            source['issue'] = 'The native log contains no supported residual lines'
            continue
        getdp = source['solver'] == 'getdp'
        solver = 'GetDP' if getdp else 'OpenFOAM'
        metric = 'KSP Residual norm' if getdp else 'Initial residual'
        axis = 'Native KSP iteration' if getdp else 'OpenFOAM outer time / step'
        title = f"{source['candidate']} | {source['opening_mm']:.6g} mm | {solver} {metric}"
        if source.get('norm'):
            title += f"\n{source['norm']}"
        curves = []
        for series, points in list(follower.native.items())[:8]:
            groups = {}
            for point in points:
                group = point.get('solve_index') if getdp else point.get('segment')
                groups.setdefault(group, []).append((point['axis'], point['value']))
            for group, rows in groups.items():
                label = series if len(groups) == 1 else f'{series} / {group}'
                curves.append((label, rows))
        charts.append(Chart(title, curves, True, axis, metric))
    return charts, sources


def export_stage_history(root, rid, sources):
    relative = f'report/{rid}/native-residuals.csv'
    output = project.resolve_path(root, relative)
    output.parent.mkdir(parents=True, exist_ok=True)
    fields = ('run_id', 'candidate', 'opening_mm', 'solver', 'phase', 'norm', 'series', 'metric',
              'axis', 'equation', 'system', 'segment', 'outer_iteration', 'solve_index', 'value', 'line', 'path')
    with output.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for source in sources:
            samples = sorted((point for points in source['samples'].values() for point in points),
                             key=lambda point: point['line'])
            for point in samples:
                writer.writerow({**source, **point})
    return relative


def generate(root, rid):
    root = Path(root).resolve()
    follower, run, _ = _follower(root, rid)
    follower.poll()
    tables, source = run_tables(root, run)
    charts, stages = stage_history(root, rid)
    if follower.order:
        curves = [(key, follower.series[key]) for key in follower.order[:8]]
        charts.append(Chart('Initial residuals (OpenFOAM-style log)', curves, True, quantity='Initial residual'))
    for table in tables:
        for column in table['columns']:
            charts.append(Chart(table['name'] + ' / ' + column['label'], [(column['label'], column['points'])], False))
    if not charts:
        raise ValueError('No residual or numeric postProcessing table is available for this run.')
    blocks = write_charts(root, rid, charts)
    descriptions = {
        'run': 'Numeric tables are the copies kept with this run.',
        'run_partial': 'The run table copy is incomplete; only available retained tables are shown, without filling gaps from the current case.',
        'run_unavailable': 'The run table copy is unavailable; current case tables are not substituted.',
        'case': 'This legacy run has no table copy; numeric tables are the current contents of its case directory and may have changed during later runs.',
        None: 'No numeric table source is available for this run.',
    }
    notes = [ReportParagraph(text=(
        f'{descriptions[source]} Shown {len(blocks)} of {len(charts)} available charts. '
        'Units and physical interpretation are not inferred. Residual thresholds do not establish engineering acceptance.'))]
    if stages:
        csv_path = export_stage_history(root, rid, stages)
        notes.append(ReportParagraph(text=f'Registered native residual samples, including original log lines: {csv_path}.'))
        for stage in stages:
            if stage.get('issue'):
                notes.append(ReportParagraph(text=f"{stage['candidate']} {stage['solver']}: {stage['issue']}."))
    report = EngineeringReport(summary=f'Run {rid}: selected run logs and numeric tables ({source or "unavailable"})', sections=(
        ReportSection(key='charts', title='Recorded histories', blocks=tuple(blocks)),
        ReportSection(key='scope', title='Scope', blocks=tuple(notes)),))
    output = project.resolve_path(root, f'report/{rid}/plots.html')
    output.write_text(_html(report, root, output, self_contained=True, title='Run histories'), encoding='utf-8')
    return output.relative_to(root).as_posix()
