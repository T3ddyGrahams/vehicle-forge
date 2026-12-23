param([string]$Python = "python", [switch]$Offline)
$ErrorActionPreference = 'Stop'
$oldRustFlags = $env:CARGO_ENCODED_RUSTFLAGS
$separator = [char]31
$flags = if ($oldRustFlags) { $oldRustFlags.Split($separator) } elseif ($env:RUSTFLAGS) { $env:RUSTFLAGS.Split(' ') } else { @() }
$basePaths = @($env:USERPROFILE,$env:CARGO_HOME,$env:RUSTUP_HOME,(Split-Path $PSScriptRoot))
foreach ($base in $basePaths) {
    if ($base) {
        $full = [IO.Path]::GetFullPath($base)
        $flags = @($flags) + @("--remap-path-prefix=$full=/build", "--remap-path-prefix=$($full.Replace('\','/'))=/build")
    }
}
$env:CARGO_ENCODED_RUSTFLAGS = $flags -join $separator
Push-Location (Split-Path $PSScriptRoot)
try {
    & $Python tools/build_preflight.py encoder
    if ($LASTEXITCODE) { throw 'Native encoder prerequisites failed. See docs/BUILD.md.' }
    $cargoArgs = @('build','--locked','--release','--manifest-path','compiler/texture_dictionary/Cargo.toml','--target-dir','build/cargo','--bin','vehicle-texture-dictionary')
    if ($Offline) { $cargoArgs += '--offline' }
    & cargo @cargoArgs
    if ($LASTEXITCODE) {throw 'Texture encoder build failed'}
    Copy-Item build/cargo/release/vehicle-texture-dictionary.exe tools
    & $Python tools/check_paths.py tools/vehicle-texture-dictionary.exe
    if ($LASTEXITCODE) {throw 'Encoder contains a local path'}
    # Resolve Python before removing unrelated application DLL directories.
    $Python = (Get-Command $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $buildPath = $env:PATH
    try {
        $env:PATH = "$(Split-Path $Python);$env:SystemRoot\System32;$env:SystemRoot"
        & $Python -m PyInstaller --clean -y --windowed --onedir --version-file tools/windows_version.txt --name VehicleForge --icon assets/branding/app.ico --collect-all zopfli --add-binary "tools/vehicle-texture-dictionary.exe;tools" --add-data "vehicle_runtime/runner-revisions.json;vehicle_runtime" --add-data "vehicle_runtime/runner-dependencies.json;vehicle_runtime" --add-data "compiler/streams.json;." --add-data "compiler/catalog-prefix.json;." --add-data "assets/branding/app.ico;assets/branding" --add-data "examples/kiri86/kiri86.glb;examples/kiri86" --add-data "examples/kiri86/kiri86.vehicle;examples/kiri86" --add-data "examples/kiri86/README.md;examples/kiri86" --add-data "examples/kestrel/kestrel.glb;examples/kestrel" --add-data "examples/kestrel/kestrel.vehicle;examples/kestrel" --paths compiler --paths research --paths studio --paths . --hidden-import OpenGL.platform.win32 --collect-submodules OpenGL.arrays --exclude-module tkinter --exclude-module scipy --exclude-module matplotlib studio/main.py
        if ($LASTEXITCODE) {throw 'Application build failed'}
    } finally { $env:PATH = $buildPath }
    & $Python tools/check_bundle.py
    if ($LASTEXITCODE) {throw 'Unapproved binary provenance'}
    & $Python tools/check_paths.py dist/VehicleForge
    if ($LASTEXITCODE) {throw 'Distribution contains a local path'}
} finally {
    Pop-Location
    $env:CARGO_ENCODED_RUSTFLAGS = $oldRustFlags
}
