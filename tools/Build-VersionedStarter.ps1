# Windows distribution only. The pinned source-ZIP starter remains unchanged.
# Use an x64 Visual Studio developer shell, as for Build-Starter.ps1.
param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$output = [IO.Path]::GetFullPath($Destination)
if (Test-Path -LiteralPath $output) { throw 'Choose a new build directory.' }
[IO.Directory]::CreateDirectory($output) | Out-Null
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $source = Get-Content -LiteralPath 'vehicle_runtime/app_release.py' -Raw
    if ($source -cnotmatch '(?m)^VERSION = "(v(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.+-]+)?)"') {
        throw 'Missing release version'
    }
    $version = $Matches[1]
    $tuple = "$($Matches[2]),$($Matches[3]),$($Matches[4]),0"
    $rc = (Get-Content 'tools/studio_entry.rc' -Raw) + @"

1 VERSIONINFO
FILEVERSION $tuple
PRODUCTVERSION $tuple
FILEOS 0x40004
FILETYPE 1
BEGIN
    BLOCK "StringFileInfo"
    BEGIN
        BLOCK "040904B0"
        BEGIN
            VALUE "FileDescription", "Vehicle Forge Studio\0"
            VALUE "ProductName", "Vehicle Forge Studio\0"
            VALUE "FileVersion", "$version\0"
            VALUE "ProductVersion", "$version\0"
            VALUE "OriginalFilename", "VehicleForge.exe\0"
        END
    END
    BLOCK "VarFileInfo"
    BEGIN
        VALUE "Translation", 0x0409, 1200
    END
END
"@
    Set-Content -LiteralPath "$output\starter.rc" -Encoding ASCII -Value $rc
    & rc.exe /nologo /fo "$output\starter.res" "$output\starter.rc"
    if ($LASTEXITCODE) { throw 'Resource compilation failed' }
    & cl.exe /nologo /W4 /WX /c /GS /O1 /Zl /Brepro "/Fo$output\starter.obj" tools\studio_entry.c
    if ($LASTEXITCODE) { throw 'Starter compilation failed' }
    & link.exe /nologo /NODEFAULTLIB /ENTRY:start /SUBSYSTEM:WINDOWS /MACHINE:X64 /DYNAMICBASE /NXCOMPAT /HIGHENTROPYVA /CETCOMPAT /Brepro /INCREMENTAL:NO "/OUT:$output\VehicleForge.exe" "$output\starter.obj" "$output\starter.res" kernel32.lib shell32.lib user32.lib
    if ($LASTEXITCODE) { throw 'Starter link failed' }
    if ((Get-Item "$output\VehicleForge.exe").VersionInfo.ProductVersion -ne $version) { throw 'Version verification failed' }
    Get-FileHash -Algorithm SHA256 -LiteralPath "$output\VehicleForge.exe"
} finally { Pop-Location }
