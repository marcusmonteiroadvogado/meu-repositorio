# Instala o Python oficial (python.org) so para este usuario, sem alterar outros Pythons.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
  [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
  $exe = Join-Path $env:TEMP 'python-3.13.17-amd64.exe'
  Write-Host 'Baixando o Python oficial (cerca de 30 MB)...'
  Invoke-WebRequest 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe' -OutFile $exe -UseBasicParsing
  $ass = Get-AuthenticodeSignature $exe
  if ($ass.Status -ne 'Valid' -or $ass.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
    throw 'A assinatura digital do instalador nao confere.'
  }
  Write-Host 'Instalando o Python. Aguarde de 1 a 3 minutos...'
  $destino = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313'
  $p = Start-Process $exe -Wait -PassThru -ArgumentList '/quiet', 'InstallAllUsers=0', "TargetDir=`"$destino`"", 'PrependPath=0', 'Include_launcher=0', 'Include_test=0', 'Shortcuts=0'
  if ($p.ExitCode) { throw "O instalador do Python terminou com o codigo $($p.ExitCode)." }
  Write-Host 'Python instalado.'
} catch {
  Write-Host "FALHA: $($_.Exception.Message)"
  exit 1
}
