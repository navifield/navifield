"""Optional CPU field surrogates. See docs/field-surrogates.md."""
from .data import Dataset, Problem, Sample, from_bundle

__all__ = ['Dataset', 'Problem', 'Sample', 'from_bundle', 'Config', 'Context',
           'Physics', 'Model', 'load_model', 'train']


def __getattr__(name):
    # Archive and NumPy experiments remain usable without the neural extra.
    if name in ('Context', 'Physics'):
        from . import physics
        return getattr(physics, name)
    if name == 'Config':
        from .runtime import Config
        return Config
    if name in ('Model', 'load_model', 'train'):
        from . import workflow
        return getattr(workflow, name)
    raise AttributeError(name)
