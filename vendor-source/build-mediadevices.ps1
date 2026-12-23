$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$sourceRoot = Join-Path $PSScriptRoot 'MediaDevices'
$sharedRoot = Join-Path $sourceRoot 'MediaDevicesShare'
[xml]$items = Get-Content (Join-Path $sharedRoot 'MediaDevicesShare.projitems')
$sources = @($items.Project.ItemGroup.Compile | Where-Object { $_.Include } | ForEach-Object { Join-Path $sharedRoot ($_.Include.Replace('$(MSBuildThisFileDirectory)', '')) })
$sources += Join-Path $sourceRoot 'AssemblyInfo.cs'
$compilerPath = Join-Path $projectRoot 'tools\roslyn\csc.exe'
& $compilerPath /nologo /target:library /optimize+ /define:NETFRAMEWORK "/out:$projectRoot\vendor\MediaDevices.dll" @sources
if ($LASTEXITCODE -ne 0) { throw 'Patched MediaDevices compilation failed' }
