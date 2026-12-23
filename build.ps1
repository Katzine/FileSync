$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$appVersion = (Get-Content -LiteralPath "$projectRoot\VERSION" -Raw).Trim()
if ($appVersion -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'VERSION must contain major.minor.patch' }
& "$projectRoot\vendor-source\build-mediadevices.ps1"
$compilerPath = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compilerPath /nologo /target:exe /reference:System.Web.Extensions.dll /reference:Microsoft.CSharp.dll "/out:$projectRoot\vendor\Reveal.exe" "$projectRoot\src\Reveal.cs"
if ($LASTEXITCODE -ne 0) { throw 'Explorer helper compilation failed' }
& $compilerPath /nologo /target:exe /reference:System.Web.Extensions.dll "/reference:$projectRoot\vendor\MediaDevices.dll" "/out:$projectRoot\vendor\DeviceBridge-v6.exe" "$projectRoot\src\DeviceBridge.cs"
if ($LASTEXITCODE -ne 0) { throw 'Device bridge compilation failed' }
$versionSource = Join-Path ([IO.Path]::GetTempPath()) "FileSync.$([guid]::NewGuid()).cs"
try {
    @"
using System.Reflection;
[assembly: AssemblyVersion("$appVersion.0")]
[assembly: AssemblyFileVersion("$appVersion.0")]
[assembly: AssemblyInformationalVersion("$appVersion")]
"@ | Set-Content -LiteralPath $versionSource -Encoding ASCII
    & $compilerPath /nologo /target:winexe /reference:System.Windows.Forms.dll "/win32icon:$projectRoot\assets\FileSync.ico" "/out:$projectRoot\FileSync.exe" "$projectRoot\src\Launcher.cs" $versionSource
    if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
} finally {
    if (Test-Path -LiteralPath $versionSource) { Remove-Item -LiteralPath $versionSource }
}
$metadata = [Diagnostics.FileVersionInfo]::GetVersionInfo("$projectRoot\FileSync.exe")
if ($metadata.ProductName -ne 'FileSync' -or $metadata.ProductVersion -ne $appVersion -or $metadata.FileVersion -ne "$appVersion.0") {
    throw 'Launcher properties do not match VERSION'
}
python -m unittest discover -s "$projectRoot\tests" -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
