"""Read-only lookup of explicitly requested native programs."""
import os
from pathlib import Path
import re

from .path_safety import assert_safe_components


def local_path(path):
    """Exclude remote volumes and links before any candidate file is inspected."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts or str(path).startswith(('\\\\', '//')):
        return False
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            return False
    try:
        assert_safe_components(path)
        return True
    except (OSError, ValueError):
        return False


def _suffixes():
    if os.name != 'nt':
        return ['']
    return [suffix.lower() for suffix in os.environ.get('PATHEXT', '.COM;.EXE;.BAT;.CMD').split(';')
            if re.fullmatch(r'\.[a-zA-Z0-9]+', suffix)]


def _names(name):
    suffixes = _suffixes()
    if Path(name).suffix.lower() in suffixes:
        return [name]
    return [name + suffix for suffix in suffixes]


def _executable(path):
    return (local_path(path) and path.is_file()
            and (path.suffix.lower() in _suffixes() if os.name == 'nt' else os.access(path, os.X_OK)))


def _matches(name, directories):
    matches = []
    for directory in directories:
        if not directory:
            continue
        base = Path(directory.strip('"'))
        if not local_path(base):
            continue
        for leaf in _names(name):
            candidate = base / leaf
            if candidate not in matches and _executable(candidate):
                matches.append(candidate)
    return matches


def path_matches(name):
    return _matches(name, os.get_exec_path())


def _configured_dir(stem):
    if stem == 'ccx':
        keys = ('NAVIFIELD_CCX_BIN',)
    elif stem == 'mpiexec':
        keys = ('NAVIFIELD_MPI_BIN',)
    elif stem.endswith('foam') or stem in {'blockmesh', 'checkmesh', 'snappyhexmesh',
                                          'reconstructpar', 'decomposepar', 'postprocess'}:
        keys = ('NAVIFIELD_PARALLEL_BIN', 'NAVIFIELD_FOAM_BIN', 'FOAM_APPBIN')
    else:
        return None, None
    for key in keys:
        if os.environ.get(key):
            return key, os.environ[key]
    if 'FOAM_APPBIN' in keys and os.environ.get('NAVIFIELD_FOAM_ROOT'):
        root = Path(os.environ['NAVIFIELD_FOAM_ROOT'])
        marker = root / 'etc' / 'controlDict'
        if not local_path(marker) or not marker.is_file():
            return 'NAVIFIELD_FOAM_ROOT', None
        return 'NAVIFIELD_FOAM_ROOT', str(root / 'platforms' / 'win64MingwDPInt32Opt' / 'bin')
    return None, None


def check_tool(name, executable):
    result = {'name': name, 'runtime': 'not_tested', 'matches': []}
    if not name or not re.fullmatch(r'[\w][\w.+ -]{0,120}', name) or Path(name).is_reserved():
        return dict(result, status='invalid_configuration', source='program_name')
    if executable is not None:
        candidate = Path(executable)
        names = _names(name)
        valid = any(os.path.normcase(candidate.name) == os.path.normcase(leaf) for leaf in names)
        matches = [candidate] if valid and _executable(candidate) else []
        source = 'explicit_executable'
    else:
        source, directory = _configured_dir(Path(name).stem.lower())
        matches = _matches(name, [directory]) if source else path_matches(name)
        source = source or 'PATH'
    status = ('found' if len(matches) == 1 else 'ambiguous' if matches else
              'missing' if source == 'PATH' else 'invalid_configuration')
    return dict(result, status=status, source=source, matches=[str(path) for path in matches])
