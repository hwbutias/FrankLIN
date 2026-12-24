# Sets up FrankLIN on first use and starts it.
Set-Location $PSScriptRoot

function Fail($message) { Write-Host $message -ForegroundColor Red; exit 1 }
function Works($command, $arguments) { & $command @arguments *> $null; return $LASTEXITCODE -eq 0 }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "Install Docker Desktop first: https://www.docker.com/products/docker-desktop/" }
if (-not (Works docker @("info"))) { Fail "Docker is installed but not running. Start Docker Desktop and try again." }
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { Fail "Install Ollama first: https://ollama.com/download" }
if (-not (Works ollama @("list"))) { Fail "Ollama is installed but not running. Start it and try again." }

$envFile = Join-Path $PSScriptRoot ".env"
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $PSScriptRoot ".env.example") $envFile }
$lines = [IO.File]::ReadAllLines($envFile)
if (-not ($lines -match '^FRANKLIN_API_TOKEN=.')) {
    $bytes = New-Object byte[] 32
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $random.GetBytes($bytes)
    $token = [BitConverter]::ToString($bytes).Replace("-", "").ToLower()
    $lines = $lines -replace '^FRANKLIN_API_TOKEN=.*', "FRANKLIN_API_TOKEN=$token"
}
if (-not ($lines -match '^FRANKLIN_PASSWORD=.')) {
    $alphabet = "abcdefghjkmnpqrstuvwxyz23456789"  # 31 characters, none easily confused
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $one = New-Object byte[] 1
    $letters = ""
    while ($letters.Length -lt 16) {
        $random.GetBytes($one)
        if ($one[0] -lt 248) { $letters += $alphabet[$one[0] % 31] }  # 248 = 8 x 31, so every character is equally likely
    }
    $lines = $lines -replace '^FRANKLIN_PASSWORD=.*', ("FRANKLIN_PASSWORD=" + ($letters -replace '(.{4})(?=.)', '$1-'))
}
[IO.File]::WriteAllLines($envFile, $lines)  # UTF-8 without a byte order mark, which Docker needs
$password = @($lines -match '^FRANKLIN_PASSWORD=.')[0] -replace '^FRANKLIN_PASSWORD=', ''
if (-not $password) { Fail "Add a line to .env: FRANKLIN_PASSWORD=your password" }

$model = @($lines -match '^FRANKLIN_LOCAL_MODEL=.')[0] -replace '^FRANKLIN_LOCAL_MODEL=', ''
if (-not $model) { $model = "qwen3:4b-instruct" }
foreach ($name in @($model, "nomic-embed-text")) {
    if (-not (Works ollama @("show", $name))) {
        ollama pull $name
        if ($LASTEXITCODE -ne 0) { Fail "Could not download $name. Check your internet connection and try again." }
    }
}

docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Fail "Docker could not start FrankLIN. The messages above say why." }
Write-Host "FrankLIN is ready: http://localhost:3000" -ForegroundColor Green
Write-Host "Password: $password"
