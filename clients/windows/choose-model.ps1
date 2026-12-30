<#
Chooses the AI that plans what Freefall does: on this PC (Qwen, free and private) or in the
cloud (stronger, with a key). install-windows.ps1 runs it; any time later, use
Settings in Freefall. Nothing is saved until the choice works.

  choose-model.ps1                         asks
  choose-model.ps1 -Local -Model NAME      on this PC, no questions
  choose-model.ps1 -Cloud openai           no questions: the key is in FREEFALL_SETUP_KEY, or saved before
  choose-model.ps1 -List                   the local models and which one fits, as JSON
#>
param([switch]$Local, [string]$Model, [ValidateSet('openai', 'anthropic', 'openrouter')][string]$Cloud, [switch]$List, [switch]$FromFreefall, [string]$InstallDir = "$env:LOCALAPPDATA\Freefall")

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Ollama = 'http://127.0.0.1:11434'
$OllamaExe = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"

# Measured with clients\windows\scripts\model_check.py. Needs: graphics memory in GB, Windows' own share included.
$Qwen = @(
    @{ Name = 'qwen3.5:27b'; Needs = 23; Disk = 17; Note = 'best: 11 of 12 test tasks, needs a 24 GB graphics card' },
    @{ Name = 'qwen3.5:9b'; Needs = 9; Disk = 7; Note = 'lighter: 8 of 12, needs a 10 GB graphics card' },
    @{ Name = 'qwen3.5:4b'; Needs = 5.5; Disk = 4; Note = 'smallest: 8 of 12, needs a 6 GB graphics card, asks and errs more' }
)

function Read-Choice([string]$Question, [string[]]$Allowed) {
    do { $answer = (Read-Host $Question).Trim() } until ($Allowed -contains $answer)
    $answer
}
function Save-Model([string]$Spec) {
    New-Item -ItemType Directory -Force $InstallDir | Out-Null
    [IO.File]::WriteAllText((Join-Path $InstallDir 'model.txt'), $Spec)
    if ($FromFreefall) { return }
    Write-Host "`nFreefall now uses $Spec." -ForegroundColor Green
    Write-Host 'If Freefall is open, close it and start it again.'
}
function Get-GraphicsMemory {
    # The registry has the real size; Win32_VideoController stops at 4 GB.
    $class = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\0*'
    $sizes = Get-ItemProperty $class -Name 'HardwareInformation.qwMemorySize' -ErrorAction SilentlyContinue |
        ForEach-Object { $_.'HardwareInformation.qwMemorySize' / 1GB }
    [math]::Round([double]($sizes | Measure-Object -Maximum).Maximum, 1)
}
function Test-Ollama { try { [bool](Invoke-RestMethod "$Ollama/api/version" -TimeoutSec 3) } catch { $false } }
function Start-Ollama {
    if (Test-Ollama) { return }
    $exe = if (Test-Path $OllamaExe) { $OllamaExe } else { (Get-Command ollama -ErrorAction SilentlyContinue).Source }
    if (-not $exe) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw "Ollama, the program that runs Qwen, is missing, and so is winget. Install it from https://ollama.com/download and try again."
        }
        Write-Host 'Installing Ollama, the free program that runs Qwen on this PC...'
        winget install --id Ollama.Ollama --exact --source winget --accept-package-agreements --accept-source-agreements | Out-Host
        $exe = $OllamaExe
        if (-not (Test-Path $exe)) { throw 'Ollama was not installed. See the lines above.' }
    }
    if (-not (Test-Ollama)) { Start-Process $exe 'serve' -WindowStyle Hidden }
    for ($i = 0; $i -lt 60 -and -not (Test-Ollama); $i++) { Start-Sleep -Milliseconds 500 }
    if (-not (Test-Ollama)) { throw 'Ollama does not answer. Restart the PC and try again.' }
}

function Get-LocalModel([string]$Name) {
    # Ollama streams one JSON object per line. One line of ours for each whole percent.
    $request = [Net.HttpWebRequest]::Create("$Ollama/api/pull")
    $request.Method = 'POST'
    $request.ContentType = 'application/json'
    $request.Timeout = 60000
    $request.ReadWriteTimeout = 300000
    $bytes = [Text.Encoding]::UTF8.GetBytes((@{ model = $Name } | ConvertTo-Json))
    $request.GetRequestStream().Write($bytes, 0, $bytes.Length)
    $reader = New-Object IO.StreamReader($request.GetResponse().GetResponseStream())
    $last = -1; $finished = $false
    while ($null -ne ($line = $reader.ReadLine())) {
        $now = $line | ConvertFrom-Json
        if ($now.error) { throw "Downloading $Name failed: $($now.error)" }
        if ($now.status -eq 'success') { $finished = $true }
        if ($now.total -gt 1GB -and $now.completed) {
            $percent = [math]::Floor(100 * $now.completed / $now.total)
            if ($percent -ne $last) { Write-Host ('{0}% of {1:n0} GB' -f $percent, ($now.total / 1GB)); $last = $percent }
        }
    }
    if (-not $finished) { throw "Downloading $Name stopped early. Try again: it goes on where it was." }
}

function Install-LocalModel {
    Write-Host "`n==> On this PC" -ForegroundColor Cyan
    $memory = Get-GraphicsMemory
    $best = $Qwen | Where-Object { $memory -ge $_.Needs } | Select-Object -First 1
    if (-not $script:Model) {
        Write-Host "Your graphics card has $memory GB of memory."
        if (-not $best) { Write-Host 'That is too little for Qwen to be quick. It will work slowly; the cloud is the better choice.' -ForegroundColor Yellow }
        for ($i = 0; $i -lt $Qwen.Count; $i++) {
            $mark = if ($Qwen[$i] -eq $best) { '   <- fits this PC, recommended' } else { '' }
            Write-Host ("  {0}  {1}  ({2} GB download) {3}{4}" -f ($i + 1), $Qwen[$i].Name, $Qwen[$i].Disk, $Qwen[$i].Note, $mark)
        }
        $question = if ($best) { 'Press Enter for the recommended one, or type 1, 2 or 3' } else { 'Type 1, 2 or 3' }
        $allowed = if ($best) { '', '1', '2', '3' } else { '1', '2', '3' }
        $pick = Read-Choice $question $allowed
        $chosen = if ($pick) { $Qwen[[int]$pick - 1] } else { $best }
        $script:Model = $chosen.Name
        $free = (Get-Item $env:USERPROFILE).PSDrive.Free / 1GB
        if ($free -lt $chosen.Disk + 5) { throw "There is only $([math]::Round($free)) GB free on the disk. Make room and try again." }
    }
    Start-Ollama
    Write-Host "Downloading $script:Model. A download that stopped goes on where it was."
    Get-LocalModel $script:Model
    Write-Host 'Trying it (the first start takes up to a minute)...'
    $body = @{ model = $script:Model; stream = $false; think = $false; options = @{ num_predict = 20 }
        messages = @(@{ role = 'user'; content = 'Answer with one word: ready' }) } | ConvertTo-Json -Depth 5
    $reply = Invoke-RestMethod "$Ollama/api/chat" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 180
    if (-not $reply.message.content) { throw "$script:Model gave no answer." }
    Save-Model "ollama:$script:Model"
    Write-Host 'What Freefall sees stays on this PC.'
}

function Set-CloudModel {
    Write-Host "`n==> In the cloud" -ForegroundColor Cyan
    if (-not $script:Cloud) { Write-Host 'The company you choose receives pictures of your screen while Freefall works, and charges your account.' }
    # Freefall's own default model for each (src\freefall\first_model.py).
    $clouds = @{
        '1' = @{ Key = 'OPENAI_API_KEY'; Model = 'openai:gpt-6.1-terra'; Url = 'https://api.openai.com/v1/models'; Get = 'https://platform.openai.com/api-keys' }
        '2' = @{ Key = 'ANTHROPIC_API_KEY'; Model = 'anthropic:claude-haiku-5-5'; Url = 'https://api.anthropic.com/v1/models'; Get = 'https://platform.claude.com/settings/keys' }
        '3' = @{ Key = 'OPENROUTER_API_KEY'; Model = 'openrouter:openai/gpt-6.1-terra'; Url = 'https://openrouter.ai/api/v1/key'; Get = 'https://openrouter.ai/keys' }
    }
    $silent = [bool]$script:Cloud
    $number = if ($silent) { @{ openai = '1'; anthropic = '2'; openrouter = '3' }[$script:Cloud] } else { Read-Choice '1 OpenAI, 2 Anthropic, 3 OpenRouter' '1', '2', '3' }
    $company = $clouds[$number]
    if (-not $silent) { Write-Host "Get a key here: $($company.Get)" }
    while ($true) {
        if ($silent) { $key = "$env:FREEFALL_SETUP_KEY".Trim() }
        else {
            $secret = Read-Host "Paste your key (it stays hidden), or press Enter to use a saved $($company.Key)" -AsSecureString
            $key = (New-Object Net.NetworkCredential('', $secret)).Password.Trim()
        }
        $new = [bool]$key
        if (-not $new) { $key = [Environment]::GetEnvironmentVariable($company.Key, 'User') }
        if (-not $key -and $silent) { throw 'No key is saved yet. Paste your key first.' }
        if (-not $key) { Write-Host 'No key is saved yet.' -ForegroundColor Yellow; continue }
        # Asked only of the company the key belongs to.
        $headers = if ($company.Key -eq 'ANTHROPIC_API_KEY') { @{ 'x-api-key' = $key; 'anthropic-version' = '2023-06-01' } } else { @{ Authorization = "Bearer $key" } }
        try { Invoke-RestMethod $company.Url -Headers $headers -TimeoutSec 20 | Out-Null; break }
        catch {
            $status = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            if ($status -in 401, 403 -and $silent) { throw 'That key was refused. Copy the whole key and try again.' }
            if ($status -in 401, 403) { Write-Host 'That key was refused. Copy the whole key and try again.' -ForegroundColor Yellow }
            else { throw 'The key could not be checked. Look at the internet connection and try again.' }
        }
    }
    if ($new) { [Environment]::SetEnvironmentVariable($company.Key, $key, 'User') }
    Save-Model $company.Model
}

if ($List) {
    $memory = Get-GraphicsMemory
    $best = $Qwen | Where-Object { $memory -ge $_.Needs } | Select-Object -First 1
    @{ Memory = $memory; Models = @($Qwen | ForEach-Object { @{ Name = $_.Name; Disk = $_.Disk; Note = $_.Note; Best = ($_ -eq $best) } }) } |
        ConvertTo-Json -Depth 4 -Compress
    exit 0
}

try {
    if (-not $Local -and -not $Cloud) {
        Write-Host "`nWhere should the AI run?" -ForegroundColor Cyan
        Write-Host '  1  On this PC    Qwen: free, private, no account. Your screen never leaves this PC.'
        Write-Host '  2  In the cloud  OpenAI, Anthropic or OpenRouter: stronger, needs a paid key.'
        $Local = (Read-Choice 'Type 1 or 2' '1', '2') -eq '1'
    }
    if ($Local) { Install-LocalModel } else { Set-CloudModel }
} catch {
    Write-Host "`n$($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Nothing was changed. You can choose again in Settings in Freefall.'
    exit 1
}
