"""One offline valve report from retained run sources."""
import json
import math
from pathlib import Path

from . import project
from .cli_native_field import generate as velocity_report
from .cli_plots import export_stage_history, stage_history, write_charts
from .postprocess import EngineeringReport, ReportFigure, ReportParagraph, ReportSection, ReportTable, _html
from .run_sources import stage_sources, valve_archive, velocity_archive


_COMPONENTS = (
    ('Magnetic', 'magnetic_N'),
    ('Pressure', 'pressure_N'),
    ('Viscous', 'viscous_N'),
    ('Spring', 'spring_signed_N'),
    ('Net weight', 'weight_signed_N'),
)


def _field(root, rid, result):
    candidate = result['candidate']
    if result.get('field_id') != candidate:
        raise ValueError('Retained field does not match the selected candidate.')
    time = result.get('field_time')
    if not isinstance(time, str):
        raise ValueError('No recorded velocity write iteration for the selected candidate.')
    meta = velocity_archive(root, rid, time, candidate)
    if (not meta or meta['opening_mm'] != result['x_mm'] or meta['u_sha256'] != result['u_sha256']
            or float(time) != result['iteration']):
        raise ValueError('Retained field does not match the selected opening, write iteration or U hash.')
    figure = velocity_report(root, rid, time, candidate=candidate)
    details = json.loads(project.resolve_path(root, figure['details']).read_text(encoding='utf-8'))
    caption = (f"{candidate}, opening {result['x_mm']:.9g} mm, U magnitude (m/s), "
               f"write iteration {time}, slice {details['section_axis']}="
               f"{details['section_position_mesh_units']:.9g} m.")
    return ReportFigure(relative_path=figure['figure'], sha256=details['figure_sha256'],
                        caption=caption, alt_text=caption), details


def _quantities(result, issues):
    components = tuple(result[key] for _, key in _COMPONENTS)
    if not all(math.isfinite(value) for value in components):
        raise ValueError('Retained force components must be finite.')
    net = sum(components)
    ratio = abs(net) / max(abs(value) for value in components)
    limit = result['force_residual_limit']
    if not math.isclose(net, result['net_force_N'], abs_tol=1e-12) or ratio > limit:
        issues.append('Selected opening does not pass the saved signed force balance.')
    rows = tuple((label, f'{value:.12g}', 'N') for (label, _), value in zip(_COMPONENTS, components))
    rows += (('Net force', f'{net:.12g}', 'N'), ('Force balance ratio', f'{ratio:.12g}', '1'),
             ('Balance tolerance', f'{limit:.12g}', '1'),
             ('Current', f"{result['current_A']:.12g}", 'A'),
             ('Final opening', f"{result['x_mm']:.12g}", 'mm'),
             ('Outlet volume flow', f"{result['flow_m3_s']:.12g}", 'm³/s'),
             ('Native sample at iteration', str(result['iteration']), '1'))
    return rows, {'net_force_N': net, 'fraction': ratio, 'limit': limit}


def _check_sources(root, rid, archive, result):
    def source(category, basename):
        names = [name for name, item in archive['files'].items()
                 if name.startswith(f'native/{category}/') and Path(item['origin']).name == basename]
        if len(names) != 1:
            raise ValueError(f'Missing or ambiguous source for {basename}.')
        path = project.resolve_path(root, f'result/{rid}/valve/{names[0]}')
        return json.loads(path.read_text(encoding='utf-8-sig'))

    inputs = source('input', 'valve-input.json')
    facts = source('observations', 'facts.json')
    observations = source('observations', 'observations.json')['samples'][-1]
    magnetic = source('magnetic_force', 'force.json')['axial_force_N']
    balance = source('direct_balance', 'balance-check.json')
    current = inputs['current_A']
    expected = {
        'current_A': current, 'x_mm': facts['opening_mm'], 'iteration': observations['time'],
        'magnetic_N': magnetic * current ** 2,
        'pressure_N': sum(item['pressure_N'] for item in observations['parts'].values()),
        'viscous_N': sum(item['viscous_N'] for item in observations['parts'].values()),
        'spring_signed_N': -(inputs['spring_preload_N'] + inputs['spring_stiffness_N_per_mm'] * result['x_mm']),
        'weight_signed_N': facts['weight_signed_N'], 'flow_m3_s': observations['outlet_signed_m3_s'],
        'force_residual_limit': inputs['force_residual_fraction'],
        'force_residual_fraction': balance['relative_residual'],
    }
    mismatches = [key for key, value in expected.items()
                  if not math.isclose(result[key], value, rel_tol=1e-12, abs_tol=1e-15)]
    if not balance['within_tolerance'] or list(balance['components_N']) != [result[k] for _, k in _COMPONENTS]:
        mismatches.append('signed balance inputs')
    if mismatches:
        raise ValueError('Retained quantitative sources do not match: ' + ', '.join(mismatches))


def _selected_coverage(sources, result):
    selected = [row for row in sources if row['candidate'] == result['candidate']
                and row['opening_mm'] == result['x_mm'] and row['state'] == 'completed'
                and row['exit_code'] == 0 and row['samples']]
    foam = any(row['solver'] == 'openfoam' for row in selected)
    for row in selected:
        if row['solver'] != 'getdp':
            continue
        for points in row['samples'].values():
            iterations = {}
            for point in points:
                iterations.setdefault(point['solve_index'], set()).add(point['axis'])
            if any(len(steps) >= 2 for steps in iterations.values()):
                return foam
    return False


def generate(root, rid, *, output=None):
    root = Path(root).resolve()
    issues = []
    try:
        archive = valve_archive(root, rid)
    except (OSError, ValueError) as error:
        archive = None
        issues.append(str(error))
    issues.extend(archive['issues'] if archive else ['No confirmed valve result was retained.'])
    result = archive['document']['result'] if archive else None
    quantities, balance = _quantities(result, issues) if result else ((), {})
    if result and not archive['issues']:
        try:
            _check_sources(root, rid, archive, result)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            issues.append(str(error))
    charts, sources = stage_history(root, rid)
    residual_path = export_stage_history(root, rid, sources)
    for source in sources:
        if source.get('issue'):
            issues.append(f"{source['candidate']} / {source['phase']}: {source['issue']}.")
    field, field_meta = None, None
    plots = []
    if charts:
        try:
            plots = write_charts(root, rid, charts, prefix='native')
        except (RuntimeError, ValueError, OSError) as error:
            issues.append(str(error))
    if result:
        if not _selected_coverage(sources, result):
            issues.append('Selected opening has incomplete native residual coverage.')
        try:
            field, field_meta = _field(root, rid, result)
        except (RuntimeError, ValueError, OSError, ImportError) as error:
            issues.append(str(error))
    sections = [
        ReportSection(key='result', title='Selected direct valve result', blocks=(
            (ReportParagraph(text=f"{result['candidate']} | Positive force direction: {result['positive_direction']}"),
             ReportParagraph(text='GetDP solves the 1 A reference. Magnetic force scales by (current / 1 A)².'),
             ReportTable(columns=('Quantity', 'Value', 'Unit'), rows=quantities))
            if result else (ReportParagraph(text='The run has no selected direct result.'),))),
        ReportSection(key='residuals', title='Native solver residuals', blocks=(
            ReportParagraph(text=f'Numerical export with original log and line references: {residual_path}.'),
            *plots)),
        ReportSection(key='velocity', title='Velocity on the retained solver mesh', blocks=(
            (field,) if field else (ReportParagraph(text='No verified velocity section is available.'),))),
        ReportSection(key='checks', title='Availability and verification', blocks=(
            tuple(ReportParagraph(text=message) for message in issues) if issues
            else (ReportParagraph(text='Run sources were verified. The 1% check concerns discrete force balance.'),))),
    ]
    relative = output or f'report/{rid}/index.html'
    path = project.resolve_path(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = EngineeringReport(summary=f'Electromagnetic water valve | {rid}', sections=tuple(sections))
    path.write_text(_html(summary, root, path, self_contained=True, title='Valve result'), encoding='utf-8')
    details = f'report/{rid}/valve-details.json'
    detail = {
        'status': 'partial' if issues else 'complete',
        'report': relative, 'run_id': rid, 'result': result, 'balance': balance,
        'native_sources': archive['files'] if archive else {}, 'field': field_meta,
        'residual_csv': residual_path, 'logs': [{key: value for key, value in row.items() if key != 'samples'}
                                                for row in sources],
        'issues': issues,
    }
    project.resolve_path(root, details).write_text(
        json.dumps(detail, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    return {'report': relative, 'details': details, 'status': detail['status']}


def is_valve_run(root, rid):
    if project.resolve_path(root, f'result/{rid}/valve/source.json').is_file():
        return True
    return any(src['solver'] == 'getdp' for src in stage_sources(root, rid))
