param(
    [string]$RawJson = ".\data\hpsc_shortages_2016_may_2026\hpsc_reports_2016-01-01_to_2026-05-31_shortage.raw.json",
    [string]$Csv = ".\data\hpsc_shortages_2016_may_2026\hpsc_reports_2016-01-01_to_2026-05-31_shortage.csv",
    [string]$Manifest = ".\data\hpsc_shortages_2016_may_2026\manifest.json"
)

$ErrorActionPreference = "Stop"

function Add-FlatValue {
    param([System.Collections.Specialized.OrderedDictionary]$Output, [string]$Prefix, $Value)

    if ($null -eq $Value) {
        $Output[$Prefix] = $null
        return
    }

    if ($Value -is [System.Array]) {
        $Output[$Prefix] = ($Value | ConvertTo-Json -Depth 20 -Compress)
    } elseif ($Value -is [System.Management.Automation.PSCustomObject]) {
        foreach ($property in $Value.PSObject.Properties) {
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

$records = Get-Content -LiteralPath $RawJson -Raw | ConvertFrom-Json
$records | ForEach-Object { ConvertTo-FlatObject $_ } | Export-Csv -LiteralPath $Csv -NoTypeInformation -Encoding UTF8

$manifestData = [ordered]@{
    downloaded_at = ([datetime]::UtcNow.ToString("o"))
    api_base = "https://healthproductshortages.ca/api/v1"
    date_field = "created_date"
    start = "2016-01-01"
    end = "2026-05-31"
    types = @("shortage")
    records_written = $records.Count
    raw_json = $RawJson
    csv = $Csv
    detail_mode = $false
    source_documentation = "https://healthproductshortages.ca/blog/52"
}
$manifestData | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $Manifest -Encoding UTF8

Write-Host ("Wrote {0:N0} records to CSV" -f $records.Count)
Write-Host "CSV: $Csv"
Write-Host "Manifest: $Manifest"
