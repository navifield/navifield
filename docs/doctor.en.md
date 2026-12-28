# Check a local NaviField Open installation

Start with “Use this project's Python and the guide shipped with it to check my environment. Tell me which step I can take and what is missing.”

In PowerShell select the actual interpreter. The absolute path keeps the check independent of other CLI launchers on PATH. With the intended environment active, you can also use `navifield doctor`.

```powershell
$py = 'C:\My Project\.venv\Scripts\python.exe'
& $py -I -B -m navifield.local_cli doctor
& $py -I -B -m navifield.local_cli doctor --task evidence --json
& $py -I -B -m navifield.local_cli doctor --task solve --tool ccx --json
```

Selection is the default. Choose evidence to check support for comparing existing tables. Both work without an external solver. Solve requires the program name. For an unlisted program, a missing PATH entry or ambiguous matches, use for example `--tool mysolver --executable 'D:\Local tools\solver bin\mysolver.exe'`. Use the matching file name.

Exit 0 means the checks required for this task are satisfied. Exit 1 includes machine-readable blockers. Exit 2 indicates a command syntax error. The tool status is found, missing, ambiguous or invalid_configuration. An explicit path takes priority. Otherwise the check uses the existing program-specific configuration for ccx, mpiexec and OpenFOAM tools, then the local absolute PATH directories when no such configuration is set. Remote paths, links and reparse points are skipped. Runtime is always not_tested. The program file remains unopened. Available memory, logical CPUs and working-volume disk space describe the current machine. Runtime libraries, case feasibility and elapsed time need independent verification.

The command list comes from the active interpreter's parser. Guides include their local paths. The first PATH launcher may belong to a different installation. With other, missing or unverified, keep using the full interpreter path followed by `-I -B -m navifield.local_cli`. Compare the installer-recorded archive SHA-256 with the supplier's digest. A missing digest or unknown origin is reported explicitly.

If an older CLI lacks doctor, run `-I -m navifield.local_cli --help` with the same interpreter. To install a supplied wheel in a new local environment use `& $py -I -m pip install --no-index --find-links 'D:\wheelhouse' 'D:\packages\exact-filename.whl'`. You can do this offline without a GitHub account. The dependency checks inspect distribution versions and module locations. To diagnose a missing dependency, run `-I -m pip check` and use the matching offline wheelhouse. Imports and DLL loading need separate verification.

If Python itself fails to start, inspect `Test-Path -LiteralPath $py` and `Get-Command python -All` in PowerShell. If available, use `py -0p` for the installed interpreter list. Test the absolute executable alone with `& $py -I -S -V`. For a missing DLL or architecture error, record the Windows message and repair the affected Python runtime using your trusted installer before retrying.
