param([string]$IP, [int]$Puerto = 8090)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$python=Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (!(Test-Path $python)) { throw 'Instale las dependencias de requirements.txt en .venv.' }
if (!$IP) {
    $IPs=@([Net.Dns]::GetHostAddresses([Net.Dns]::GetHostName()) | Where-Object {
        $_.AddressFamily -eq 'InterNetwork' -and $_.IPAddressToString -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)'
    })
    if ($IPs.Count -ne 1) {throw 'Indique la IPv4 de la PC en Wi-Fi usando -IP (consulte ipconfig).'}
    $IP=$IPs[0].IPAddressToString
}
$ocupados=@([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Where-Object { $_.Port -in @($Puerto,8091,8443) })
if ($ocupados.Count) { throw "Puerto ocupado ($($ocupados.Port -join ', ')). Compruebe si la demo ya esta abierta antes de iniciar otra instancia." }
$env:DJANGO_SETTINGS_MODULE='config.demo'
$env:PUBLIC_BASE_URL="http://${IP}:8091"
& $python manage.py migrate --noinput
if ($LASTEXITCODE -ne 0) {throw 'Falló la migración académica.'}
& $python manage.py shell -c "from prestamos.models import Usuario; import sys; sys.exit(0 if Usuario.objects.exists() else 8)"
if ($LASTEXITCODE -eq 8) {
    & $python manage.py inicializar_sistema --demo
    if ($LASTEXITCODE -ne 0) {throw 'Falló la inicialización de la demo.'}
} elseif ($LASTEXITCODE -ne 0) {throw 'No se pudo comprobar la cartera.'}
& $python manage.py puente_yape --ip $IP --preparar
if ($LASTEXITCODE -ne 0) {throw 'No se pudo preparar la vinculación.'}
$servicios=@()
try {
    foreach ($servicio in 'puente_yape','recibos_lan') {
        $servicios+=Start-Process -FilePath $python -ArgumentList @('manage.py',$servicio,'--ip',$IP) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    }
    Start-Sleep -Seconds 2
    foreach ($proceso in $servicios) {if ($proceso.HasExited){throw 'El puerto 8443 u 8091 está ocupado o no se pudo abrir.'}}
    Write-Output "Caja en http://127.0.0.1:$Puerto · Recibos del teléfono en $env:PUBLIC_BASE_URL"
    & $python manage.py runserver "127.0.0.1:$Puerto" --noreload
} finally {
    foreach ($proceso in $servicios) { if (!$proceso.HasExited) {Stop-Process -Id $proceso.Id} }
}
