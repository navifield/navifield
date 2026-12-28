"""Public command line for research evidence associated with an existing run."""

import json
from pathlib import Path


def register(sub):
    parser = sub.add_parser('evidence', help='Trace a research target, retained data and comparison by run ID')
    actions = parser.add_subparsers(dest='evidence_action', required=True)
    for name, description in (
        ('compare', 'Pair two CSV tables by exact point ID and export the offline evidence report'),
        ('capture', 'Register supplied native files without executing a solver'),
        ('show', 'Reopen retained sources, comparisons and retry history'),
        ('record', 'Record a readback and optionally compare an independent reference'),
        ('report', 'Generate an offline HTML report from the recorded evidence'),
    ):
        action = actions.add_parser(name, help=description)
        action.add_argument('--project', type=Path, required=True)
        if name != 'capture':
            action.add_argument('--rid', required=name != 'compare')
        if name in ('capture', 'record', 'compare'):
            action.add_argument('--manifest' if name == 'capture' else '--request', type=Path, required=True)


def _report(root, view):
    from .postprocess import EngineeringReport, ReportParagraph, ReportSection, ReportTable, _html
    from .evidence_bindings import describe
    from .run_evidence_sources import checked_path

    rid = view['run_id']
    output = checked_path(root, f'report/{rid}/execution-evidence.html')
    output.parent.mkdir(parents=True, exist_ok=True)
    execution = view['run']['execution']
    sections = [ReportSection(key='run', title='Run identity', blocks=(
        ReportTable(columns=('Field', 'Recorded value'), rows=(
            ('Project', view['project_id']), ('Run', rid), ('Source kind', view['source_kind']),
            ('Run status', str(execution.get('state'))), ('Report status', view['status']),
            ('Original command or producer', json.dumps(view['run']['request'] or view['run']['producer'],
                                                       ensure_ascii=False)),
        )),
        ReportParagraph(text='Comparisons apply to the recorded quantity and supplied reference. '
                             'The report checks the integrity of retained sources.'),
    ))]
    for index, item in enumerate(view['objectives'], 1):
        target, plan = item['target'], item['plan']
        readback, reference = item['readback'] or {}, item['reference'] or {}
        comparison = item['comparison'] or {}
        trusted = item['integrity']['status'] == 'verified'
        rows = [
            ('Quantity', target['definition']), ('Unit and region', f"{target['unit']}, {target['region']}"),
            ('Candidate and write time', f"{target.get('candidate', '')} {target.get('write_time', '')}".strip()),
            ('Plan', plan['summary']), ('Authorization record', plan['authorization']['reference']),
            ('Plan claim binding', item['binding']['status']),
            ('Readback', f"{readback.get('method', '')} {readback.get('location', '')}".strip()),
            ('Value', str(readback.get('value', '')) if trusted else 'Unavailable: source mismatch'),
            ('Reference', f"{reference.get('source', '')} {reference.get('method', '')}".strip()),
            ('Reference value', str(reference.get('value', ''))),
            ('Absolute error and limit', f"{comparison['absolute_error']} / {comparison['abs_tolerance']}"
             if comparison and trusted else ''),
            ('Status', item['status'] if trusted or item['status'] == 'claim_conflict' else 'integrity_error'),
            ('Integrity findings', ' '.join(item['integrity']['issues'])[:2000]),
            ('Next action', item['next_action'] or ''),
        ]
        sections.append(ReportSection(key=f'objective-{index}', title=target['id'], blocks=(
            ReportTable(columns=('Field', 'Recorded value'), rows=tuple(rows)),
            ReportTable(columns=('Plan claim', 'Binding status', 'Declared and retained evidence'), rows=tuple(
                (check['field'], check['status'], describe(check)[:2000]) for check in item['binding']['checks'])),
            ReportTable(columns=('Original artifact', 'SHA-256'), rows=tuple(
                (source['path'], source['sha256']) for source in item['sources'])),
        )))
    sections.append(ReportSection(key='sources', title='Retained run artifacts', blocks=(
        ReportTable(columns=('Path', 'Role', 'SHA-256'), rows=tuple(
            (item['path'], item['role'], item['sha256']) for item in view['sources'])),
        ReportParagraph(text=' '.join(view['issues']) or 'No source integrity issues found.'),
    )))
    sections.append(ReportSection(key='attempts', title='Attempt history', blocks=(
        ReportTable(columns=('Time', 'Target', 'Attempt', 'Status', 'Recorded status', 'Integrity', 'Reason', 'Retry of'),
                    rows=tuple(
            (item['created_at'], item['target']['id'], item['id'], item['status'],
             item.get('recorded_status', item['status']), item['integrity']['status'],
             (' '.join(item['integrity']['issues']) or item['reason'] or '')[:2000],
             item['retry_of'] or '') for item in view['attempts'])),
    )))
    document = EngineeringReport(summary='Research execution evidence', sections=tuple(sections))
    from .evidence_comparison_report import section, write_text
    html = _html(document, root, output, self_contained=True, title='NaviField execution evidence')
    extra = ''.join(section(root, output, item) for item in view['comparisons'])
    write_text(output, html.removesuffix('</body></html>') + extra + '</body></html>')
    return output.relative_to(root).as_posix()


def compare_and_report(root, rid, request):
    """Use one capture, verification and offline report path for both CSV entry points."""
    from .evidence_comparison import compare
    from .run_evidence import reopen

    def finalize(project_root, rid, cid):
        view = reopen(project_root, rid)
        row = next(item for item in view['comparisons'] if item['id'] == cid)
        if row['status'] in ('integrity_error', 'invalid_reference', 'source_changed'):
            raise ValueError(f'New comparison {cid} could not be verified: {row["status"]}')
        return {'report': _report(project_root, view)}

    return compare(root, rid, request, finalize=finalize)


def run(args):
    from .execution_common import _case_writer
    from .run_evidence import record, reopen
    from .run_evidence_sources import capture, read_object

    root, action = args.project.resolve(), args.evidence_action
    exit_code = 0
    try:
        if action == 'capture':
            result = capture(root, read_object(args.manifest))
        elif action == 'compare':
            item = compare_and_report(root, args.rid, read_object(args.request))
            result = {**item, 'solver_started': False}
            exit_code = 1 if item['status'] in ('no_matches', 'outside_tolerance', 'conditions_unverified') else 0
        elif action == 'record':
            result = record(root, args.rid, read_object(args.request))
            exit_code = 0 if result['status'] == 'complete' else 1
        elif action == 'report':
            with _case_writer(root, root / 'report' / args.rid):
                view = reopen(root, args.rid)
                result = {'report': _report(root, view), 'status': view['status'], 'run_id': args.rid}
            exit_code = 0 if view['status'] == 'open' else 1
        else:
            result = reopen(root, args.rid)
            exit_code = 0 if result['status'] == 'open' else 1
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        result = {'status': 'invalid', 'message': str(error)}
        exit_code = 2
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return exit_code
