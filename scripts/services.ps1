# Shared service table for the PowerShell scripts. Dot-source it: . "$PSScriptRoot\services.ps1"
$Script:RepoRoot = Split-Path -Parent $PSScriptRoot
$Script:Services = @(
    @{ Name = 'api-gateway';          Package = 'api_gateway';          Port = 8000 },
    @{ Name = 'auth-service';         Package = 'auth_service';         Port = 8001 },
    @{ Name = 'customer-service';     Package = 'customer_service';     Port = 8002 },
    @{ Name = 'product-service';      Package = 'product_service';      Port = 8003 },
    @{ Name = 'quotation-service';    Package = 'quotation_service';    Port = 8004 },
    @{ Name = 'policy-service';       Package = 'policy_service';       Port = 8005 },
    @{ Name = 'payment-service';      Package = 'payment_service';      Port = 8006 },
    @{ Name = 'claims-service';       Package = 'claims_service';       Port = 8007 },
    @{ Name = 'document-service';     Package = 'document_service';     Port = 8008 },
    @{ Name = 'notification-service'; Package = 'notification_service'; Port = 8009 },
    @{ Name = 'audit-service';        Package = 'audit_service';        Port = 8010 },
    @{ Name = 'assistant-service';    Package = 'assistant_service';    Port = 8011 },
    @{ Name = 'agent-service';        Package = 'agent_service';        Port = 8012 }
)
$Script:VenvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'

function Assert-Venv {
    if (-not (Test-Path $Script:VenvPython)) {
        Write-Host "Python virtual environment not found. Run .\scripts\setup.ps1 first." -ForegroundColor Red
        exit 1
    }
}
