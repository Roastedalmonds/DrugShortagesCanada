param(
    [string]$EnvFile = ".\api-cred.env",
    [string]$OutputDir = ".\data\hpsc_shortages_2016_may_2026",
    [string]$ApiBase = "https://healthproductshortages.ca/api/v1",
    [string]$Start = "2016-01-01",
    [string]$End = "2026-05-31",
    [string]$DateField = "created_date",
    [string]$Types = "shortage",
    [int]$Limit = 100,
    [double]$SearchPauseSeconds = 0.2,
    [switch]$FetchDetails,
    [double]$DetailPauseSeconds = 4.0
)

$ErrorActionPreference = "Stop"

function Read-EnvFile {
    param([string]$Path)

    $values = @{}
    if (Test-Path -LiteralPath $Path) {
        Get-Content -LiteralPath $Path | ForEach-Object {
            $line = $_.Trim()
            if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) {
                return
            }

            $parts = $line -split "=", 2
            $key = $parts[0].Trim()
            $value = $parts[1].Trim()
            if ($value.Length -ge 2) {
                $first = $value.Substring(0, 1)
                $last = $value.Substring($value.Length - 1, 1)
                if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                    $value = $value.Substring(1, $value.Length - 2)
                }
            }
            $values[$key] = $value
        }
    }

    foreach ($key in @("HPSC_EMAIL", "HPSC_PASSWORD", "HPSC_AUTH_TOKEN")) {
        $envValue = [Environment]::GetEnvironmentVariable($key)
        if ($envValue) {
            $values[$key] = $envValue
        }
    }
    return $values
}

function Invoke-HpscJson {
    param(
        [string]$Method,
        [string]$Uri,
        [hashtable]$Headers = @{},
        [hashtable]$Body = $null,
        [int]$Retries = 5,
        [double]$BackoffSeconds = 2.0
    )

    $requestHeaders = @{
        "Accept" = "application/json"
        "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    foreach ($key in $Headers.Keys) {
        $requestHeaders[$key] = $Headers[$key]
    }

    for ($attempt = 1; $attempt -le $Retries; $attempt++) {
        try {
            if ($Body) {
                return Invoke-RestMethod -Method $Method -Uri $Uri -Headers $requestHeaders -Body $Body -ContentType "application/x-www-form-urlencoded"
            }
            return Invoke-RestMethod -Method $Method -Uri $Uri -Headers $requestHeaders
        } catch {
            if ($attempt -eq $Retries) {
                throw
            }
            $sleepFor = $BackoffSeconds * $attempt
            Write-Host "Request failed; retrying in $sleepFor seconds ($attempt/$Retries)"
            Start-Sleep -Seconds $sleepFor
        }
    }
}

function Get-HpscAuthToken {
    param([hashtable]$EnvValues, [string]$ApiBase)

    if ($EnvValues.ContainsKey("HPSC_AUTH_TOKEN") -and $EnvValues["HPSC_AUTH_TOKEN"]) {
        return $EnvValues["HPSC_AUTH_TOKEN"]
    }
    if (-not $EnvValues.ContainsKey("HPSC_EMAIL") -or -not $EnvValues.ContainsKey("HPSC_PASSWORD")) {
        throw "Set HPSC_EMAIL/HPSC_PASSWORD or HPSC_AUTH_TOKEN in the env file."
    }

    $response = Invoke-WebRequest `
        -Uri "$ApiBase/login" `
        -Method Post `
        -Body @{ email = $EnvValues["HPSC_EMAIL"]; password = $EnvValues["HPSC_PASSWORD"] } `
        -ContentType "application/x-www-form-urlencoded" `
        -Headers @{ "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)" } `
        -UseBasicParsing

    $token = $response.Headers["auth-token"]
    if (-not $token) {
        throw "Login succeeded but no auth-token header was returned."
    }
    return $token
}

function Get-NestedValue {
    param($Record, [string]$Field)

    $value = $Record
    foreach ($part in ($Field -split "\.")) {
        if ($null -eq $value) {
            return $null
        }
        if ($value -is [hashtable]) {
            $value = $value[$part]
        } else {
            $property = $value.PSObject.Properties[$part]
            if ($null -eq $property) {
                return $null
            }
            $value = $property.Value
        }
    }
    return $value
}

function Get-ReportType {
    param($Record)

    $type = $Record.type
    if ($null -eq $type) {
        return ""
    }
    $label = $type.PSObject.Properties["label"]
    if ($label) {
        return [string]$label.Value
    }
    return [string]$type
}

function ConvertTo-ReportDate {
    param($Value)

    if (-not $Value) {
        return $null
    }
    try {
        return ([datetimeoffset]::Parse([string]$Value)).Date
    } catch {
        try {
            return ([datetime]::Parse(([string]$Value).Substring(0, 10))).Date
        } catch {
            return $null
        }
    }
}

function Test-KeepRecord {
    param($Record, [datetime]$StartDate, [datetime]$EndDate, [string]$DateField, [string[]]$WantedTypes)

    $recordDate = ConvertTo-ReportDate (Get-NestedValue $Record $DateField)
    if ($null -eq $recordDate -or $recordDate -lt $StartDate -or $recordDate -gt $EndDate) {
        return $false
    }

    if ($WantedTypes -contains "all") {
        return $true
    }

    $type = (Get-ReportType $Record).ToLowerInvariant()
    if (($WantedTypes -contains "shortage") -and $type -eq "shortage") {
        return $true
    }
    if (($WantedTypes -contains "discontinuance") -and ($type -eq "discontinuance" -or $type -eq "discontinuation")) {
        return $true
    }
    return $false
}

function Add-FlatValue {
    param([System.Collections.Specialized.OrderedDictionary]$Output, [string]$Prefix, $Value)

    if ($null -eq $Value) {
        $Output[$Prefix] = $null
        return
    }

    if ($Value -is [System.Array]) {
        $Output[$Prefix] = ($Value | ConvertTo-Json -Depth 20 -Compress)
    } elseif ($Value -is [System.Management.Automation.PSCustomObject]) {
        $properties = $Value.PSObject.Properties | Where-Object { $_.MemberType -eq "NoteProperty" -or $_.MemberType -eq "Property" }
        foreach ($property in $properties) {
            $childPrefix = if ($Prefix) { "$Prefix`_$($property.Name)" } else { $property.Name }
            Add-FlatValue $Output $childPrefix $property.Value
        }
    } else {
        $Output[$Prefix] = $Value
    }
}

function ConvertTo-FlatObject {
    param($Record)

    $output = [ordered]@{}
    Add-FlatValue $output "" $Record
    return [pscustomobject]$output
}

$envValues = Read-EnvFile $EnvFile
$token = Get-HpscAuthToken $envValues $ApiBase
$headers = @{ "auth-token" = $token }

$allRecords = New-Object System.Collections.Generic.List[object]
$offset = 0
$total = $null

while ($null -eq $total -or $offset -lt $total) {
    $uri = "$ApiBase/search?orderby=id&order=asc&limit=$Limit&offset=$offset"
    $response = Invoke-HpscJson -Method "GET" -Uri $uri -Headers $headers
    if ($null -eq $response.data) {
        throw "Search response did not contain a data array."
    }

    foreach ($record in $response.data) {
        $allRecords.Add($record)
    }

    $total = [int]$response.total
    $returnedLimit = [int]$response.limit
    Write-Host ("Fetched {0:N0} / {1:N0} search records" -f $allRecords.Count, $total)

    if ($response.data.Count -eq 0) {
        break
    }
    $offset += $returnedLimit
    if ($SearchPauseSeconds -gt 0) {
        Start-Sleep -Milliseconds ([int]($SearchPauseSeconds * 1000))
    }
}

$startDate = ([datetime]::ParseExact($Start, "yyyy-MM-dd", $null)).Date
$endDate = ([datetime]::ParseExact($End, "yyyy-MM-dd", $null)).Date
$wantedTypes = $Types.Split(",") | ForEach-Object { $_.Trim().ToLowerInvariant() } | Where-Object { $_ }

$filtered = @(
    foreach ($record in $allRecords) {
        if (Test-KeepRecord $record $startDate $endDate $DateField $wantedTypes) {
            $record
        }
    }
)

New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$typeLabel = ($wantedTypes | Sort-Object) -join "_"
$label = "${Start}_to_${End}_${typeLabel}"
$rawPath = Join-Path $OutputDir "hpsc_reports_${label}.raw.json"
$csvPath = Join-Path $OutputDir "hpsc_reports_${label}.csv"
$manifestPath = Join-Path $OutputDir "manifest.json"

$filtered | ConvertTo-Json -Depth 30 | Set-Content -LiteralPath $rawPath -Encoding UTF8
$filtered | ForEach-Object { ConvertTo-FlatObject $_ } | Export-Csv -LiteralPath $csvPath -NoTypeInformation -Encoding UTF8

$manifest = [ordered]@{
    downloaded_at = ([datetime]::UtcNow.ToString("o"))
    api_base = $ApiBase
    date_field = $DateField
    start = $Start
    end = $End
    types = $wantedTypes
    search_records_downloaded = $allRecords.Count
    records_written = $filtered.Count
    raw_json = $rawPath
    csv = $csvPath
    detail_mode = [bool]$FetchDetails
    source_documentation = "https://healthproductshortages.ca/blog/52"
}
$manifest | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

if ($FetchDetails) {
    $detailsDir = Join-Path $OutputDir "details"
    New-Item -ItemType Directory -Force -Path $detailsDir | Out-Null
    $index = 0
    foreach ($record in $filtered) {
        $index++
        $type = (Get-ReportType $record).ToLowerInvariant()
        if ($type -eq "shortage") {
            $endpoint = "shortages"
        } elseif ($type -eq "discontinuance" -or $type -eq "discontinuation") {
            $endpoint = "discontinuances"
        } else {
            continue
        }
        $id = $record.id
        $detailPath = Join-Path $detailsDir "${endpoint}_${id}.json"
        if (Test-Path -LiteralPath $detailPath) {
            continue
        }
        $detail = Invoke-HpscJson -Method "GET" -Uri "$ApiBase/$endpoint/$id" -Headers $headers
        $detail | ConvertTo-Json -Depth 30 | Set-Content -LiteralPath $detailPath -Encoding UTF8
        Write-Host ("Fetched detail {0:N0} / {1:N0}: {2}/{3}" -f $index, $filtered.Count, $endpoint, $id)
        if ($DetailPauseSeconds -gt 0) {
            Start-Sleep -Milliseconds ([int]($DetailPauseSeconds * 1000))
        }
    }
}

Write-Host ("Wrote {0:N0} filtered records" -f $filtered.Count)
Write-Host "Raw JSON: $rawPath"
Write-Host "CSV: $csvPath"
Write-Host "Manifest: $manifestPath"
