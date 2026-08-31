# voice-lab 화자 임베딩용 venv를 생성한다. 실행: powershell -File setup-venv.ps1
# 기본 위치는 이 스크립트와 같은 디렉터리의 .venv다.
# 위치는 VOICE_PIPELINE_VENV로 변경할 수 있다.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$venv = $env:VOICE_PIPELINE_VENV
if (-not $venv) { $venv = Join-Path $here ".venv" }

$python = $null
foreach ($ver in @("3.12", "3.11", "3.10")) {
  $probe = & py "-$ver" -c "import sys; print(sys.executable)" 2>$null
  if ($LASTEXITCODE -eq 0 -and $probe) { $python = $probe.Trim(); break }
}
if (-not $python) {
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $python = $cmd.Source }
}
if (-not $python) { throw "Python 3.10~3.12를 찾지 못했습니다. https://www.python.org/downloads/" }

Write-Host "Python: $python"
Write-Host "venv:   $venv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
  & $python -m venv $venv
}
$vpy = Join-Path $venv "Scripts\python.exe"
& $vpy -m pip install --upgrade pip
# CUDA 휠을 피하려고 CPU 인덱스로 torch를 먼저 설치한다
& $vpy -m pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
& $vpy -m pip install -r (Join-Path $here "requirements.txt")
& $vpy (Join-Path $here "speaker_embed.py") selftest
Write-Host "venv 준비 완료: $vpy"
