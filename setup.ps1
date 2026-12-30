param([string]$PythonExe, [string]$RunWB2)
$ErrorActionPreference = 'Stop'
if ($RunWB2) { $env:DM_MCP_RUNWB2 = (Resolve-Path -LiteralPath $RunWB2).Path }
$venv = Join-Path $PSScriptRoot '.venv'
$exe = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $exe)) {
    if (-not $PythonExe) {
        $candidates = @(
            Get-Command python.exe -All -ErrorAction SilentlyContinue |
                Where-Object { $_.Source -notmatch '\\WindowsApps\\' } |
                Select-Object -ExpandProperty Source
            Get-ChildItem Env: | Where-Object { $_.Name -match '^AWP_ROOT\d+$' } |
                Sort-Object Name -Descending | ForEach-Object {
                    Get-ChildItem -Path (Join-Path $_.Value 'commonfiles\CPython\*\winx64\Release\python\python.exe') -ErrorAction SilentlyContinue |
                        Select-Object -ExpandProperty FullName
                }
        )
        foreach ($item in $candidates) {
            & $item -c 'import sys,venv; sys.exit(sys.version_info < (3,10))'
            if ($LASTEXITCODE -eq 0) { $PythonExe = $item; break }
        }
    }
    if (-not $PythonExe) { throw 'Provide Python 3.10+ with -PythonExe C:\path\to\python.exe' }
    & $PythonExe -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create virtual environment' }
}
& $exe -m pip install --disable-pip-version-check -q -r (Join-Path $PSScriptRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& $exe -X utf8 (Join-Path $PSScriptRoot 'configure.py')
if ($LASTEXITCODE -ne 0) { throw 'Configuration failed' }
