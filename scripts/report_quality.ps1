[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$python = if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    $venvPython
} else {
    "python"
}

$env:PYTHONUTF8 = "1"
$env:QT_QPA_PLATFORM = "offscreen"
$env:PYTHONUNBUFFERED = "1"
& $python (Join-Path $PSScriptRoot "python_version.py")
if ($LASTEXITCODE -ne 0) { throw "Select the supported Python environment before reporting quality." }
$qualityRoot = Join-Path $projectRoot "build\quality"
$coverageFile = Join-Path $qualityRoot ".coverage"
$coverageXml = Join-Path $qualityRoot "coverage.xml"
$auditCache = Join-Path $qualityRoot "pip-audit-cache"
New-Item -ItemType Directory -Force -Path $qualityRoot | Out-Null
New-Item -ItemType Directory -Force -Path $auditCache | Out-Null
$previousCoverageFile = $env:COVERAGE_FILE
# One reviewed exception (2026-12-22): Pillow <= 13.0.0 can crash in ImageMath
# integer division, which this project never uses, and no fixed release exists.
# Remove it when Pillow ships a fix (docs/development.md).
$auditExceptions = @("--ignore-vuln", "GHSA-rr9w-vmjp-9cg9")

function Invoke-QualityCheck {
    param([scriptblock]$Command)
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "Quality gate failed (exit $LASTEXITCODE)." }
}

Push-Location $projectRoot
try {
    $env:COVERAGE_FILE = $coverageFile
    Invoke-QualityCheck { & $python -m coverage erase }
    Invoke-QualityCheck { & $python -m coverage run -m unittest discover -s tests -t . -v }
    Invoke-QualityCheck { & $python -m coverage report }
    Invoke-QualityCheck { & $python -m coverage xml -o $coverageXml }
    $coverageJson = Join-Path $qualityRoot "coverage.json"
    Invoke-QualityCheck { & $python -m coverage json -o $coverageJson }
    Invoke-QualityCheck { & $python -m scripts.coverage_gate $coverageJson }
    # Resolve transitive dependencies too; no --no-deps bypass.
    Invoke-QualityCheck { & $python -m pip_audit --cache-dir $auditCache @auditExceptions -r requirements.txt }
    # Build and test tools run on the developer's machine and in CI.
    Invoke-QualityCheck { & $python -m pip_audit --cache-dir $auditCache @auditExceptions -r requirements-build.txt -r requirements-dev.txt }
    # All settings window packages: the shipped Electron is a devDependency,
    # and the renderer build tools run here and in CI.
    Invoke-QualityCheck { & pnpm.cmd --dir settings-ui audit }
} finally {
    $env:COVERAGE_FILE = $previousCoverageFile
    Pop-Location
}
