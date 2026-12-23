$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
& "$projectRoot\vendor-source\build-mediadevices.ps1"
$compilerPath = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $compilerPath /nologo /target:exe /reference:System.Web.Extensions.dll /reference:Microsoft.CSharp.dll "/out:$projectRoot\vendor\Reveal.exe" "$projectRoot\src\Reveal.cs"
if ($LASTEXITCODE -ne 0) { throw 'Explorer helper compilation failed' }
& $compilerPath /nologo /target:exe /reference:System.Web.Extensions.dll "/reference:$projectRoot\vendor\MediaDevices.dll" "/out:$projectRoot\vendor\DeviceBridge-v6.exe" "$projectRoot\src\DeviceBridge.cs"
if ($LASTEXITCODE -ne 0) { throw 'Device bridge compilation failed' }
& $compilerPath /nologo /target:winexe /reference:System.Windows.Forms.dll "/win32icon:$projectRoot\assets\FileSync.ico" "/out:$projectRoot\FileSync.exe" "$projectRoot\src\Launcher.cs"
if ($LASTEXITCODE -ne 0) { throw 'Launcher compilation failed' }
python -m unittest discover -s "$projectRoot\tests" -v
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
