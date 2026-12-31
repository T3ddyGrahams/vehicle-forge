# Windows maintainer utility. Only the public key belongs in the source tree.
param([Parameter(Mandatory=$true)][string]$KeyPath,
      [Parameter(Mandatory=$true)][string]$File, [switch]$Initialize)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$rsa = [Security.Cryptography.RSACryptoServiceProvider]::new(3072)
$rsa.PersistKeyInCsp = $false
function Write-Exclusive([string]$Path,[byte[]]$Data) {
    $stream=[IO.File]::Open($Path,'CreateNew','Write','None')
    try { $stream.Write($Data,0,$Data.Length); $stream.Flush($true) }
    finally { $stream.Dispose() }
}
try {
    if ($Initialize) {
        $encrypted = [Security.Cryptography.ProtectedData]::Protect($rsa.ExportCspBlob($true),$null,$scope)
        Write-Exclusive $KeyPath $encrypted
        Write-Exclusive $File ([Text.Encoding]::ASCII.GetBytes([Convert]::ToBase64String($rsa.ExportCspBlob($false))))
    } else {
        $rsa.ImportCspBlob([Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($KeyPath),$null,$scope))
        $sum = [Security.Cryptography.SHA256]::Create().ComputeHash([IO.File]::ReadAllBytes($File))
        $signature = $rsa.SignHash($sum,'SHA256')
        Write-Exclusive ($File+'.sig') $signature
    }
} finally { $rsa.Dispose() }
