$ErrorActionPreference = 'Stop'
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$javaDir = if ($env:JAVA_HOME) { $env:JAVA_HOME } else { Join-Path $env:ProgramFiles 'Android\Android Studio\jbr' }
$env:JAVA_HOME = $javaDir
$env:PATH = "$javaDir\bin;$env:PATH"
$bt = Join-Path $sdk 'build-tools\36.0.0'
$platform = Join-Path $sdk 'platforms\android-36\android.jar'
$out = Join-Path $PSScriptRoot 'build'
$work = Join-Path $out ([guid]::NewGuid().ToString())
$classes = Join-Path $work 'classes'
$dex = Join-Path $work 'dex'
New-Item -ItemType Directory -Force -Path $classes,$dex | Out-Null
function Checked([string]$exe, [string[]]$params) {
    & $exe @params
    if ($LASTEXITCODE -ne 0) {throw "Error $LASTEXITCODE en $exe"}
}
$platformLocal = Join-Path $work 'android-sdk.jar'
Copy-Item -LiteralPath $platform -Destination $platformLocal
$src = @(Get-ChildItem -Path (Join-Path $PSScriptRoot 'src/main/java') -Recurse -Filter '*.java' | ForEach-Object FullName)
Checked "$javaDir/bin/javac.exe" (@('-encoding','UTF-8','--release','8','-classpath',$platformLocal,'-sourcepath',$classes,'-d',$classes) + $src)
$jar = Join-Path $work 'codigo.jar'
Checked "$javaDir/bin/jar.exe" @('cf',$jar,'-C',$classes,'.')
Checked "$bt/d8.bat" @('--min-api','26','--lib',$platform,'--output',$dex,$jar)
$apk = Join-Path $work 'app.apk'
Checked "$bt/aapt2.exe" @('link','--manifest',(Join-Path $PSScriptRoot 'src/main/AndroidManifest.xml'),'-I',$platform,'--min-sdk-version','26','--target-sdk-version','35','--version-code','3','--version-name','1.2','-o',$apk)
Push-Location $dex
try { Checked "$bt/aapt.exe" @('add',$apk,'classes.dex') } finally {Pop-Location}
$aligned = Join-Path $work 'alineado.apk'
Checked "$bt/zipalign.exe" @('-f','4',$apk,$aligned)
$keydir = Join-Path (Split-Path $PSScriptRoot) '.demo-local'
New-Item -ItemType Directory -Force -Path $keydir | Out-Null
$key = Join-Path $keydir 'android-demo.p12'
if (!(Test-Path $key)) {
    Checked "$javaDir/bin/keytool.exe" @('-genkeypair','-alias','demo','-keyalg','RSA','-keystore',$key,'-storepass','android','-keypass','android','-dname','CN=Prestamos Castillo Demo','-validity','3650')
}
$final = Join-Path $out 'AvisosPrestamosCastillo.apk'
Checked "$bt/apksigner.bat" @('sign','--ks',$key,'--ks-pass','pass:android','--out',$final,$aligned)
Checked "$bt/apksigner.bat" @('verify','--verbose',$final)
Write-Output $final
