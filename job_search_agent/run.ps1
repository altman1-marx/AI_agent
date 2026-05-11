param(
    [int]$MaxQueries = 72,
    [int]$PerQuery = 10,
    [switch]$NoFetchDetails,
    [ValidateSet("auto", "duckduckgo", "bing")]
    [string]$Engine = "auto"
)

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ArgsList = @(
    "$ScriptDir\search_jobs.py",
    "--config", "$ScriptDir\config.json",
    "--max-queries", "$MaxQueries",
    "--per-query", "$PerQuery",
    "--engine", "$Engine"
)

if ($NoFetchDetails) {
    $ArgsList += "--no-fetch-details"
}

python @ArgsList
