$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /r:System.IO.Compression.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /resource:setup\components.tsv,components.tsv /out:LiveWatch.exe setup\Installer.cs setup\Bootstrap.cs scripts\LiveWatch.cs
    if ($LASTEXITCODE -ne 0) { throw "Launcher build failed" }
} finally { Pop-Location }
