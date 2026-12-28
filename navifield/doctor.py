"""Inspect the active Open installation without running a discovered program."""
import argparse
import base64
import ctypes
import hashlib
from importlib import metadata, util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import sysconfig

from . import __version__
from .doctor_tools import check_tool, local_path, path_matches


COMMANDS = ('assess alternative', 'evidence compare', 'compare-table', 'preflight', 'review', 'wait', 'watch',
            'mesh-loop', 'decision-digest', 'continue show', 'capabilities list', 'run')
GUIDES = ('AGENT.md', 'docs/doctor.md', 'docs/doctor.en.md')


def register(subcommands):
    parser = subcommands.add_parser('doctor', help='Inspect this installation and the requested local workflow')
    parser.add_argument('--task', choices=('selection', 'evidence', 'solve'), default='selection')
    parser.add_argument('--tool', metavar='NAME', help='Inspect one named executable without running it')
    parser.add_argument('--executable', metavar='PATH', help='Check this absolute executable path for --tool')
    parser.add_argument('--json', action='store_true')


def _registered(subcommands, name):
    choices = subcommands.choices
    for word in name.split():
        if word not in choices:
            return False
        choices = next((action.choices for action in choices[word]._actions
                        if isinstance(action, argparse._SubParsersAction)), {})
    return True


def _distribution():
    try:
        dist = metadata.distribution('navifield')
    except metadata.PackageNotFoundError:
        return None
    origin = Path(dist.locate_file('navifield/__init__.py'))
    if origin.resolve() == Path(__file__).with_name('__init__.py').resolve() and dist.version == __version__:
        return dist
    return None


def _source(dist):
    result = {'kind': 'unknown', 'archive_sha256': None}
    if dist is None:
        return result
    try:
        direct = json.loads(dist.read_text('direct_url.json') or '{}')
        archive = direct.get('archive_info')
        if isinstance(archive, dict):
            result['kind'] = 'archive'
            digest = archive.get('hashes', {}).get('sha256')
            if not digest and isinstance(archive.get('hash'), str) and archive['hash'].startswith('sha256='):
                digest = archive['hash'].removeprefix('sha256=')
            if isinstance(digest, str) and re.fullmatch('[0-9a-fA-F]{64}', digest):
                result['archive_sha256'] = digest.lower()
        elif 'vcs_info' in direct:
            result['kind'] = 'vcs'
        elif 'dir_info' in direct:
            result['kind'] = 'directory'
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return result


def _record_matches(data, record):
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
    return record.hash and record.hash.mode == 'sha256' and record.hash.value == digest


def _path_cli(dist):
    matches = path_matches('navifield')
    if not matches:
        return {'first': None, 'status': 'missing'}
    first = matches[0]
    launcher = Path(sysconfig.get_path('scripts')) / ('navifield.exe' if os.name == 'nt' else 'navifield')
    status = 'other'
    if dist and first == launcher:
        entry = next((f for f in (dist.files or ()) if f.name == launcher.name and
                      Path(os.path.abspath(dist.locate_file(f))) == launcher), None)
        try:
            status = 'current_scripts' if entry and _record_matches(launcher.read_bytes(), entry) else 'unverified'
        except OSError:
            status = 'unverified'
    return {'first': str(first), 'status': status}


def _guides(dist):
    tree = Path(__file__).resolve().parents[1]
    records = {f.as_posix().split('share/navifield/', 1)[-1]: f for f in (dist.files or ())
               if 'share/navifield/' in f.as_posix()} if dist else {}
    guides = {}
    for name in GUIDES:
        record = records.get(name)
        path = Path(os.path.abspath(dist.locate_file(record))) if record else tree / name
        status = 'missing'
        if (record or not dist) and local_path(path):
            try:
                data = path.read_bytes()
                if data.decode('utf-8-sig').strip():
                    status = 'readable'
                    if record and record.hash and not _record_matches(data, record):
                        status = 'changed'
            except (OSError, UnicodeError):
                pass
        guides[name] = {'status': status, 'path': str(path) if status != 'missing' else None}
    return guides


def _dependencies():
    result = {}
    for name, minimum in [('psutil', (5, 9)), ('pydantic', (2, 5))]:
        try:
            version = metadata.version(name)
        except metadata.PackageNotFoundError:
            version = None
        match = re.match(r'^(\d+)(?:\.(\d+))?', version or '')
        minimum_met = False
        if match:
            release = (int(match[1]), int(match[2] or 0))
            minimum_met = release >= minimum
            if release == minimum and re.search(r'(?:a|b|rc|dev)\d', version, re.I):
                patch = re.match(r'^\d+\.\d+\.(\d+)', version)
                minimum_met = bool(patch and int(patch[1]) > 0)
        present = util.find_spec(name) is not None
        result[name] = {'version': version, 'required': '>=' + '.'.join(map(str, minimum)),
                        'status': 'missing' if not present or not version else
                                  'present' if minimum_met else 'incompatible'}
    return result


def _memory():
    if os.name == 'nt':
        class Memory(ctypes.Structure):
            _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in
                ('total', 'available', 'page_total', 'page_free', 'virtual_total', 'virtual_free', 'extended')]
        memory = Memory()
        memory.length = ctypes.sizeof(memory)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            return memory.total, memory.available
    elif hasattr(os, 'sysconf'):
        try:
            page = os.sysconf('SC_PAGE_SIZE')
            return tuple(os.sysconf(key) * page for key in ('SC_PHYS_PAGES', 'SC_AVPHYS_PAGES'))
        except (ValueError, OSError):
            pass
    return None, None


def _resources():
    total, available = _memory()
    disk = None
    try:
        if local_path(Path.cwd()):
            disk = shutil.disk_usage(Path.cwd()).free
    except OSError:
        pass
    return {'logical_cpus': os.cpu_count(), 'memory_total_bytes': total,
            'memory_available_bytes': available, 'cwd_disk_free_bytes': disk}


def _knowledge_base():
    try:
        import sqlite3
        from . import capability_kb
    except (ImportError, OSError):
        return 'unavailable'
    try:
        return 'readable' if capability_kb.inventory() else 'empty'
    except (OSError, sqlite3.Error):
        return 'unreadable'


def inspect(args, subcommands):
    dist = _distribution()
    path_cli = _path_cli(dist)
    commands = {name: _registered(subcommands, name) for name in COMMANDS}
    kb = _knowledge_base()
    tool = check_tool(args.tool, args.executable) if args.tool or args.executable else None
    guides = _guides(dist)
    dependencies = _dependencies()
    blockers = []
    required = {'selection': ('assess alternative', 'capabilities list'), 'evidence': ('evidence compare',),
                'solve': ('run',)}[args.task]
    if any(not commands[key] for key in required):
        blockers.append('missing_command')
    if args.task == 'selection' and kb != 'readable':
        blockers.append('knowledge_base_unavailable')
    if any(item['status'] != 'present' for item in dependencies.values()):
        blockers.append('python_dependency')
    if args.task == 'solve' and not tool:
        blockers.append('tool_name_required')
    if tool and tool['status'] != 'found':
        blockers.append('tool_' + tool['status'])
    steps = {'missing_command': 'Select the installation containing the requested command.',
             'knowledge_base_unavailable': 'Restore the packaged capability database from the matching wheel.',
             'python_dependency': 'Restore the listed missing or incompatible dependencies in this interpreter.',
             'tool_name_required': 'Repeat doctor --task solve --tool NAME with the requested program name.',
             'tool_missing': 'Provide the installed program location with --tool NAME --executable FULL_PATH.',
             'tool_invalid_configuration': 'Check the program name and the indicated executable configuration.',
             'tool_ambiguous': 'Select one listed path with --tool NAME --executable FULL_PATH.'}
    next_step = steps[blockers[0]] if blockers else None
    if not next_step and path_cli['status'] != 'current_scripts':
        next_step = 'Use this interpreter with -I -m navifield.local_cli for subsequent commands.'
    return {'task': args.task, 'status': 'blocked' if blockers else 'ready_for_inspection',
            'blockers': blockers, 'next_step': next_step, 'interpreter': sys.executable,
            'python_version': sys.version.split()[0], 'package_version': __version__,
            'install_source': _source(dist), 'path_cli': path_cli, 'guides': guides, 'commands': commands,
            'knowledge_base': kb, 'python_dependencies': dependencies, 'resources': _resources(),
            'tool': tool, 'solver_started': False}


def _gib(value):
    return 'unknown' if value is None else f'{value / (1024 ** 3):.1f} GiB'


def run(args, subcommands):
    report = inspect(args, subcommands)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        source, cli, res = (report[key] for key in ('install_source', 'path_cli', 'resources'))
        print(f"NaviField {report['package_version']} | {report['task']} | {report['status']}")
        print(f"Python {report['python_version']}  {report['interpreter']}")
        print('Install source:', source['kind'], source['archive_sha256'] or '(digest unknown)')
        print('PATH CLI:', cli['status'], cli['first'] or '')
        print('Knowledge base:', report['knowledge_base'], '| Guides:',
              ', '.join(f"{name} {g['status']}" for name, g in report['guides'].items()))
        print('Commands:', ', '.join(k + ('' if v else ' (missing)') for k, v in report['commands'].items()))
        print('Dependencies:', ', '.join(f"{k} {v['version'] or ''} {v['status']}"
                                         for k, v in report['python_dependencies'].items()))
        print(f"{res['logical_cpus']} logical CPUs | RAM available/total",
              _gib(res['memory_available_bytes']), '/', _gib(res['memory_total_bytes']),
              '| Disk free here', _gib(res['cwd_disk_free_bytes']))
        if report['tool']:
            tool = report['tool']
            print('Tool:', tool['name'], tool['status'], f"({tool['source']}, runtime not tested)")
            for match in tool['matches']:
                print(' ', match)
        if report['next_step']:
            print('Next:', report['next_step'])
    return 1 if report['blockers'] else 0
