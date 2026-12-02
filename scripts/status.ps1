<# Shows the health of every service. #>
. "$PSScriptRoot\services.ps1"
foreach ($s in $Services) {
    $path = if ($s.Name -eq 'api-gateway') { '/health' } else { '/health/ready' }
    try {
        $r = Invoke-RestMethod -Uri "http://localhost:$($s.Port)$path" -TimeoutSec 3
        Write-Host ("[UP]   {0,-22} :{1}  {2}" -f $s.Name, $s.Port, $r.status) -ForegroundColor Green
    } catch {
        Write-Host ("[DOWN] {0,-22} :{1}  (see var\logs\{0}.err.log)" -f $s.Name, $s.Port) -ForegroundColor Red
    }
}
