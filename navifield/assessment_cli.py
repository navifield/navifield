"""Expose the read-only assessment tools through the public CLI."""
import json
import os
from pathlib import Path
import tempfile


def register(subcommands):
    assess = subcommands.add_parser('assess', help='Record requirements, compare evidence or check an interface')
    actions = assess.add_subparsers(dest='assessment', required=True)
    for name, description in (
        ('requirements', 'Validate or update a client-supplied requirement record'),
        ('selection', 'Review the software selection answer for each requirement target'),
        ('alternative', 'Build a one-page alternative assessment with target-bound evidence'),
        ('benchmark', 'Trace a target to catalogued operations, native fields and evidence'),
        ('interface', 'Check a proposed physical quantity transfer'),
    ):
        action = actions.add_parser(name, help=description)
        if name == 'alternative':
            action.add_argument('request', nargs='?', type=Path, help='Requirement JSON or saved requirements')
            action.add_argument('--text', help='Start with the original question or paper figure')
            action.add_argument('--markdown', type=Path, help='Save the concise reader report')
            action.add_argument('--search', action='append', default=[], metavar='KIND=TERM',
                                help='Repeat with quantity, process, method, model or case')
            action.add_argument('--proposals', type=Path, help='Target-bound benchmarks and optional handoffs')
        else:
            action.add_argument('request', type=Path, help='UTF-8 JSON input file')
        action.add_argument('--output', type=Path, help='Also atomically save the JSON result at this path')
        if name == 'requirements':
            action.add_argument('--existing', type=Path, help='Previously generated requirement record to update')
        if name == 'benchmark':
            action.add_argument('--project', type=Path, help='Also query explicitly imported project extensions')
        if name == 'selection':
            action.add_argument('--proposals', type=Path, help='Target-ID map of bound benchmark requests and roles')
            action.add_argument('--require-answer', action='store_true',
                                help='Return 1 if any selection answer is still missing')


def _load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _save(path, result):
    _write(path, json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8',
                                         suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def run(args):
    outputs = []
    try:
        if args.assessment == 'alternative':
            if (args.request is None) == (args.text is None):
                raise ValueError('Supply either the question with --text or one requirements file.')
        if args.assessment in ('alternative', 'selection'):
            markdown_path = getattr(args, 'markdown', None)
            paths = [p.resolve() for p in (args.request, args.proposals, args.output, markdown_path) if p]
            if len(paths) != len(set(paths)):
                raise ValueError('Use distinct input, JSON output and Markdown paths.')
            outputs = [p for p in (args.output, markdown_path) if p]
        request = _load(args.request) if args.request else {'original_request': args.text}
        if not isinstance(request, dict):
            raise ValueError('An assessment request must be a JSON object.')
        if args.assessment == 'requirements':
            from .requirement_record import record_requirements
            previous = _load(args.existing) if args.existing is not None else None
            result = record_requirements(request, previous)
        elif args.assessment == 'alternative':
            from .alternative_assessment import assess
            from .alternative_report import markdown
            proposals = _load(args.proposals) if args.proposals is not None else {}
            result = assess(request, proposals, args.search, args.request.parent if args.request else Path.cwd())
            if args.markdown:
                _write(args.markdown, markdown(result, args.request.parent if args.request else Path.cwd(),
                                               args.markdown.parent))
        elif args.assessment == 'selection':
            from .selection_review import review_selection
            proposals = _load(args.proposals) if args.proposals is not None else {}
            result = review_selection(request, proposals, base=args.request.parent)
        elif args.assessment == 'benchmark':
            from .capability_benchmark import benchmark
            result = benchmark(request)
            if args.project is not None:
                from .project_extensions import find_extensions
                result['project_extensions'] = find_extensions(args.project, result['target'])
        else:
            from .quantity_interface import check_interface
            result = check_interface(request)
        response = json.dumps(result, allow_nan=False)
        if args.output is not None:
            _save(args.output, result)
    except (ValueError, OSError, TypeError) as error:
        failure = {'status': 'invalid_input', 'message': str(error)}
        for path in outputs:
            try:
                if path == args.output:
                    _save(path, failure)
                else:
                    _write(path, '# Assessment failed\n\n' + str(error) + '\n')
            except OSError as write_error:
                failure.setdefault('output_errors', []).append(str(write_error))
        print(json.dumps(failure))
        return 2
    print(response)
    if args.assessment == 'selection' and args.require_answer and not result['all_targets_answered']:
        return 1
    return 0
