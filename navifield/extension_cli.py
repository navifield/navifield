"""Project-local extensions at the public command line."""

import json
from pathlib import Path

def register(subcommands):
    command = subcommands.add_parser('extensions', help='Discover, verify and run project-local extensions')
    actions = command.add_subparsers(dest='extension_action', required=True)
    inspect = actions.add_parser('inspect', help='Read a bundle and its identity without executing it')
    inspect.add_argument('bundle', type=Path)
    attach = actions.add_parser('import', help='Install a pinned bundle into one project')
    attach.add_argument('--project', type=Path, required=True)
    attach.add_argument('--expect-sha256', required=True, help='Expected bundle SHA-256 from the sender')
    attach.add_argument('bundle', type=Path)

    for name, help_text in (
        ('show', 'Read an installed extension manifest and verification evidence'),
        ('verify', 'Compare an extension result against an independent reference'),
        ('run', 'Run an explicitly selected verified extension'),
        ('export', 'Export a verified extension bundle for explicit import into another project'),
    ):
        action = actions.add_parser(name, help=help_text)
        action.add_argument('--project', type=Path, required=True)
        action.add_argument('extension_id')
        action.add_argument('version')
        if name in {'verify', 'run'}:
            action.add_argument('--request', type=Path, required=True)
            action.add_argument('--allow-execution', action='store_true',
                                help='Confirm running the reviewed local Python entrypoint for this request')
        if name == 'verify':
            action.add_argument('--reference', type=Path, required=True)
        if name == 'export':
            action.add_argument('destination', type=Path)
    result = actions.add_parser('result', help='Read a recorded extension result by its local run ID')
    result.add_argument('--project', type=Path, required=True)
    result.add_argument('--rid', required=True)


def run(args):
    from . import project_extensions as store

    action = args.extension_action
    try:
        if action == 'inspect':
            result = store.inspect_bundle(args.bundle)
        elif action == 'import':
            result = store.import_bundle(args.project, args.bundle, args.expect_sha256)
        elif action == 'show':
            result = store.load_extension(args.project, args.extension_id, args.version)
            result = {name: value for name, value in result.items() if name != 'entrypoint_bytes'}
        elif action == 'export':
            result = store.export_bundle(args.project, args.extension_id, args.version, args.destination)
        elif action == 'result':
            from .extension_execution import read_result
            result = read_result(args.project, args.rid)
        elif not args.allow_execution:
            print(json.dumps({'status': 'authorization_required',
                              'message': 'Review the entrypoint and request, then explicitly confirm this invocation.'}))
            return 2
        else:
            from .extension_execution import invoke
            result = invoke(args.project, args.extension_id, args.version, args.request, getattr(args, 'reference', None))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except (ValueError, OSError, TypeError, RuntimeError) as error:
        print(json.dumps({'status': 'invalid_input', 'message': str(error)}, ensure_ascii=False))
        return 2
    return int(result.get('status') in {'failed', 'blocked', 'incompatible', 'insufficient_information'})
