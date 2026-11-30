Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Net.Http

$repoRoot = Split-Path -Parent $PSScriptRoot

function Get-CommunicationLogs {
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = "docker.exe"
    $startInfo.Arguments = "compose logs --since=10m --tail=1000 communication"
    $startInfo.WorkingDirectory = $repoRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $process = [System.Diagnostics.Process]::Start($startInfo)
    $outputTask = $process.StandardOutput.ReadToEndAsync()
    $errorTask = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit(15000)) {
        $process.Kill()
        throw "Timed out while reading communication logs."
    }

    $output = $outputTask.Result
    $errorOutput = $errorTask.Result
    if ($process.ExitCode -ne 0) {
        throw "Could not read Docker Compose logs: $errorOutput"
    }

    return $output
}

function Send-TestRefresh(
    [string]$locationId,
    [string]$refreshId,
    [double]$seaLevelCm,
    [double]$leadTimeHours
) {
    $policy = @{
        forecast_horizon_hours = 36
        information_lead_hours = 6
        state_lead_hours = 4
        operational_lead_hours = 2
        regions = @{
            "test-region" = @{
                category_1_min_cm = 100
                category_2_min_cm = 150
                category_3_above_cm = 200
            }
        }
        locations = @{
            $locationId = @{ region = "test-region" }
        }
    }
    $forecasts = @(
        @{
            location_id = $locationId
            sea_level_cm = $seaLevelCm
            lead_time_hours = $leadTimeHours
        }
    )
    $requestBody = @{
        refresh_id = $refreshId
        location_id = $locationId
        origin = "simulation"
        forecasts_json = ConvertTo-Json -InputObject $forecasts -Compress -Depth 10
        policy_json = ConvertTo-Json -InputObject $policy -Compress -Depth 10
    }
    $body = ConvertTo-Json -InputObject $requestBody -Compress -Depth 10

    Invoke-RestMethod `
        -Uri "http://localhost:7077/forecast-refreshes" `
        -Method Post `
        -ContentType "application/json" `
        -Body $body `
        -TimeoutSec 15 `
        -ErrorAction Stop | Out-Null
}

function Wait-ForDecision(
    [string]$refreshId,
    [string]$stageName,
    [string]$expectedLevel,
    [string]$expectedCategory,
    [string]$expectedTransition,
    [System.Windows.Forms.TextBox]$outputBox
) {
    $escapedRefreshId = [uri]::EscapeDataString($refreshId)
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $status = Invoke-RestMethod `
                -Uri "http://localhost:5001/preparedness/refreshes/$escapedRefreshId" `
                -TimeoutSec 5 `
                -ErrorAction Stop
        } catch {
            $response = $_.Exception.Response
            if ($response -and [int]$response.StatusCode -eq 404) {
                Start-Sleep -Seconds 2
                continue
            }
            throw
        }
        if ($status.decision_status -in @("decision", "disabled", "error")) {
            if ($status.decision_status -ne "decision") {
                throw "$stageName refresh ended with decision status $($status.decision_status)."
            }
            $level = [string]$status.variables.alertLevel
            $category = [string]$status.variables.dmiWarningCategory
            $transition = [string]$status.transition
            if ($level -ne $expectedLevel) {
                throw "$stageName expected alert level $expectedLevel but received $level."
            }
            if ($category -ne $expectedCategory) {
                throw "$stageName expected DMI category $expectedCategory but received $category."
            }
            if ($transition -ne $expectedTransition) {
                throw "$stageName expected transition $expectedTransition but received $transition."
            }
            $outputBox.AppendText(
                "$stageName decision received: level=$level category=$category transition=$transition.`r`n"
            )
            $outputBox.Refresh()
            return $status
        }
        Start-Sleep -Seconds 2
    }

    throw "Timed out waiting for the $stageName decision for refresh $refreshId."
}

function Assert-SameSimulationProcess(
    [object]$status,
    [string]$expectedCaseId,
    [string]$expectedProcessInstanceKey,
    [string]$stageName
) {
    if ([string]$status.case_id -ne $expectedCaseId) {
        throw "$stageName ran in a different preparedness case."
    }
    if ([string]$status.process_instance_key -ne $expectedProcessInstanceKey) {
        throw "$stageName started a different parent process instance."
    }
    if ([string]$status.process_mode -ne "shared") {
        throw "$stageName was not associated with the simulation parent process."
    }
}

function Wait-ForCamundaTasks(
    [string[]]$taskNames,
    [string]$refreshId,
    [string]$stageName,
    [System.Windows.Forms.TextBox]$outputBox
) {
    for ($attempt = 0; $attempt -lt 15; $attempt++) {
        $logLines = @((Get-CommunicationLogs) -split "`r?`n")
        $newTaskLines = @(
            $logLines |
                Where-Object {
                    $_.Contains("[Camunda] Simulating") -and
                    $_.Contains("(refresh $refreshId)")
                }
        )
        $matchedLines = @()
        foreach ($taskName in $taskNames) {
            $taskLine = $newTaskLines |
                Where-Object { $_.Contains("Simulating $taskName for case") } |
                Select-Object -First 1
            if (-not $taskLine) {
                $matchedLines = @()
                break
            }
            $matchedLines += $taskLine
        }

        if ($matchedLines.Count -eq $taskNames.Count) {
            foreach ($line in $matchedLines) {
                $outputBox.AppendText("$line`r`n")
            }
            $outputBox.Refresh()
            Start-Sleep -Seconds 1
            $caseIds = @(
                $matchedLines | ForEach-Object {
                    if ($_ -match 'for case ([^ ]+) \(refresh [^)]+\) at alert level ') {
                        $Matches[1]
                    }
                } | Select-Object -Unique
            )
            if ($caseIds.Count -ne 1) {
                throw "Camunda tasks did not share one preparedness case ID."
            }
            return $caseIds[0]
        }

        Start-Sleep -Seconds 2
    }

    throw "Timed out waiting for Camunda to run $stageName."
}

function Wait-ForTraceSeal(
    [string]$caseId,
    [System.Windows.Forms.TextBox]$outputBox
) {
    $lastError = "the trace has not been sealed"
    $uriCaseId = [uri]::EscapeDataString($caseId)
    for ($attempt = 0; $attempt -lt 150; $attempt++) {
        $trace = $null
        try {
            $trace = Invoke-RestMethod `
                -Uri "http://localhost:5010/traces/bpmn/$uriCaseId" `
                -TimeoutSec 5 `
                -ErrorAction Stop
        } catch {
            $lastError = $_.Exception.Message
        }
        if ($trace -and $trace.state -eq "sealed") {
            if ($trace.outcome -ne "COMPLETED") {
                throw "BPMN process ended with state $($trace.outcome), not COMPLETED."
            }
            $requiredActivities = @(
                "Process and evaluate DMI forecast",
                "Determine location-specific DMI warning category",
                "Internal preparedness",
                "Information preparedness",
                "Staff preparedness",
                "Operational preparedness",
                "PreparednessEpisodeCleared"
            )
            $missingActivities = @(
                $requiredActivities | Where-Object { $_ -notin $trace.events }
            )
            if ($missingActivities.Count -gt 0) {
                throw "Sealed trace is missing activities: $($missingActivities -join ', ')."
            }
            $outputBox.AppendText(
                "Completed trace sealed with all expected audit and task activities at $($trace.completed_at).`r`n"
            )
            $outputBox.Refresh()
            return
        }
        if ($trace) {
            $lastError = "trace state is $($trace.state)"
        }
        Start-Sleep -Seconds 2
    }

    throw "Timed out waiting for the completed trace to seal: $lastError"
}

function Test-ApplicationVersionLogFiles([string]$caseId) {
    $pythonCheck = "import json,os,pathlib,sys; v=os.getenv('POESS_APPLICATION_VERSION','').strip(); c=sys.argv[1]; r=pathlib.Path('/data/bpmn'); e=r/'json'/f'{v}_events.json'; t=r/'json'/f'{v}_traces.json'; x=r/'xes'/f'{v}_process_log.xes'; paths=[e,t,x]; missing_files=[str(p) for p in paths if not p.is_file()]; events=json.loads(e.read_text(encoding='utf-8')) if e.is_file() else []; case_events=[item for item in events if item.get('case_id')==c]; names={item.get('event') for item in case_events}; required={'Process and evaluate DMI forecast','Determine location-specific DMI warning category'}; missing_events=sorted(required-names); eval_complete=any(item.get('event')=='Process and evaluate DMI forecast' and isinstance(item.get('payload'),dict) and item['payload'].get('lifecycle')=='complete' for item in case_events); category_complete=any(item.get('event')=='Determine location-specific DMI warning category' and isinstance(item.get('payload'),dict) and item['payload'].get('lifecycle')=='complete' for item in case_events); metadata=json.loads(t.read_text(encoding='utf-8')) if t.is_file() else {}; sealed=metadata.get(c,{}).get('state')=='sealed'; good=bool(v and not missing_files and not missing_events and eval_complete and category_complete and sealed); print(v if good else f'verification failed: missing_files={missing_files}, missing_audit_events={missing_events}, evaluation_complete={eval_complete}, category_complete={category_complete}, trace_sealed={sealed}', file=sys.stdout if good else sys.stderr); sys.exit(0 if good else 1)"
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = "docker.exe"
    $startInfo.Arguments = "compose exec -T event_logs_service python -c `"$pythonCheck`" `"$caseId`""
    $startInfo.WorkingDirectory = $repoRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $process = [System.Diagnostics.Process]::Start($startInfo)
    $outputTask = $process.StandardOutput.ReadToEndAsync()
    $errorTask = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit(15000)) {
        $process.Kill()
        throw "Timed out while checking application-versioned BPMN logs."
    }

    $version = $outputTask.Result.Trim()
    $errorOutput = $errorTask.Result
    if ($process.ExitCode -ne 0) {
        throw "Could not verify application-versioned BPMN logs: $errorOutput"
    }
    if ($version -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$') {
        throw "The event-log service returned an invalid application version: $version"
    }

    return $version
}

function Start-DmiCommunicationLogRead {
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo
    $startInfo.FileName = "docker.exe"
    $startInfo.Arguments = "compose logs --since=10m --tail=1000 communication"
    $startInfo.WorkingDirectory = $repoRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true

    $script:dmiLogProcess = [System.Diagnostics.Process]::Start($startInfo)
    $script:dmiLogOutputTask = $script:dmiLogProcess.StandardOutput.ReadToEndAsync()
    $script:dmiLogErrorTask = $script:dmiLogProcess.StandardError.ReadToEndAsync()
    $script:dmiLogStartedAt = [DateTime]::UtcNow
}

function Get-DmiForecastOutcomeSnapshot(
    [string]$refreshId,
    [string]$logOutput
) {
    $lines = @($logOutput -split "`r?`n")
    $taskLines = @(
        $lines |
            Where-Object {
                $_.Contains("[Camunda] Simulating") -and
                $_.Contains("(refresh $refreshId)")
            }
    )

    return [PSCustomObject]@{
        TaskLines = $taskLines
    }
}

function Complete-DmiForecastRefresh {
    $script:dmiPollTimer.Stop()
    if ($script:dmiLogProcess) {
        if (-not $script:dmiLogProcess.HasExited) {
            $script:dmiLogProcess.Kill()
        }
        $script:dmiLogProcess.Dispose()
        $script:dmiLogProcess = $null
    }
    $script:dmiFetchButton.Enabled = $true
    $script:dmiPhase = "idle"
    $script:dmiRequestTask = $null
    if ($script:dmiRequest) {
        $script:dmiRequest.Dispose()
        $script:dmiRequest = $null
    }
    $script:dmiFetchButton.Refresh()
    $script:dmiOutputBox.Refresh()
}

function Add-DmiForecastOutput([string]$message) {
    $script:dmiOutputBox.AppendText("$message`r`n")
    $script:dmiOutputBox.Refresh()
}

$form = New-Object System.Windows.Forms.Form
$form.Text = "Preparedness Flow Test"
$form.StartPosition = "CenterScreen"
$form.ClientSize = New-Object System.Drawing.Size(760, 500)
$form.MinimumSize = New-Object System.Drawing.Size(650, 400)

$intro = New-Object System.Windows.Forms.Label
$intro.Location = New-Object System.Drawing.Point(16, 16)
$intro.Size = New-Object System.Drawing.Size(720, 42)
$intro.Text = "Run the standard full flow or a randomized water-level flow, then verify audit events and application-versioned logs."
$form.Controls.Add($intro)

$runButton = New-Object System.Windows.Forms.Button
$runButton.Location = New-Object System.Drawing.Point(16, 68)
$runButton.Size = New-Object System.Drawing.Size(190, 34)
$runButton.Text = "Run full preparedness flow"
$form.Controls.Add($runButton)

$operateButton = New-Object System.Windows.Forms.Button
$operateButton.Location = New-Object System.Drawing.Point(218, 68)
$operateButton.Size = New-Object System.Drawing.Size(165, 34)
$operateButton.Text = "Open Camunda Operate"
$form.Controls.Add($operateButton)

$fetchDmiButton = New-Object System.Windows.Forms.Button
$fetchDmiButton.Location = New-Object System.Drawing.Point(397, 68)
$fetchDmiButton.Size = New-Object System.Drawing.Size(190, 34)
$fetchDmiButton.Text = "Fetch DMI forecast now"
$form.Controls.Add($fetchDmiButton)

$randomRunButton = New-Object System.Windows.Forms.Button
$randomRunButton.Location = New-Object System.Drawing.Point(597, 68)
$randomRunButton.Size = New-Object System.Drawing.Size(147, 34)
$randomRunButton.Text = "Run random flow"
$form.Controls.Add($randomRunButton)

$outputBox = New-Object System.Windows.Forms.TextBox
$outputBox.Location = New-Object System.Drawing.Point(16, 116)
$outputBox.Size = New-Object System.Drawing.Size(728, 366)
$outputBox.Anchor = "Top, Bottom, Left, Right"
$outputBox.Multiline = $true
$outputBox.ReadOnly = $true
$outputBox.ScrollBars = "Vertical"
$outputBox.WordWrap = $false
$outputBox.Font = New-Object System.Drawing.Font("Consolas", 9)
$form.Controls.Add($outputBox)

$script:dmiFetchButton = $fetchDmiButton
$script:dmiOutputBox = $outputBox
$script:dmiHttpClient = [System.Net.Http.HttpClient]::new()
$script:dmiHttpClient.Timeout = [TimeSpan]::FromSeconds(100)
$script:dmiPollTimer = New-Object System.Windows.Forms.Timer
$script:dmiPollTimer.Interval = 2000
$script:dmiPhase = "idle"
$script:dmiPollTimer.Add_Tick({
    if ($script:dmiPhase -eq "request") {
        if (-not $script:dmiRequestTask.IsCompleted) {
            return
        }

        try {
            if ($script:dmiRequestTask.IsCanceled) {
                throw "The DMI forecast request was cancelled."
            }
            if ($script:dmiRequestTask.IsFaulted) {
                throw $script:dmiRequestTask.Exception.GetBaseException()
            }

            $response = $script:dmiRequestTask.GetAwaiter().GetResult()
            try {
                $response.EnsureSuccessStatusCode()
                $responseBody = $response.Content.ReadAsStringAsync().
                    GetAwaiter().GetResult()
                $result = ConvertFrom-Json -InputObject $responseBody -ErrorAction Stop
            } finally {
                $response.Dispose()
            }

            if ([string]::IsNullOrWhiteSpace([string]$result.refresh_id)) {
                throw "The DMI adapter response did not contain a refresh ID."
            }

            $script:dmiRefreshId = [string]$result.refresh_id
            $script:dmiRefreshStatus = $null
            $script:dmiSeenTaskLines = @{}
            $script:dmiQuietPolls = 0
            $script:dmiOutcomeDisplayed = $false
            $script:dmiPollDeadline = [DateTime]::UtcNow.AddSeconds(180)
            Add-DmiForecastOutput(
                "DMI refresh $($result.refresh_id) accepted: $($result.forecast_count) forecast points submitted directly to Siddhi (refreshes sent: $($result.sent))."
            )
            $script:dmiPhase = "poll"
            return
        } catch {
            Add-DmiForecastOutput(
                "DMI forecast fetch failed: $($_.Exception.Message)"
            )
            Complete-DmiForecastRefresh
            return
        }
    }

    if ($script:dmiPhase -ne "poll") {
        return
    }

    try {
        if (-not $script:dmiLogProcess) {
            Start-DmiCommunicationLogRead
            return
        }
        if (-not $script:dmiLogProcess.HasExited) {
            if (
                [DateTime]::UtcNow - $script:dmiLogStartedAt -gt
                [TimeSpan]::FromSeconds(15)
            ) {
                throw "Timed out while reading communication logs."
            }
            return
        }
        if (
            -not $script:dmiLogOutputTask.IsCompleted -or
            -not $script:dmiLogErrorTask.IsCompleted
        ) {
            return
        }

        $logOutput = $script:dmiLogOutputTask.Result
        $logError = $script:dmiLogErrorTask.Result
        $logExitCode = $script:dmiLogProcess.ExitCode
        $script:dmiLogProcess.Dispose()
        $script:dmiLogProcess = $null
        if ($logExitCode -ne 0) {
            throw "Could not read Docker Compose logs: $logError"
        }

        $snapshot = Get-DmiForecastOutcomeSnapshot `
            $script:dmiRefreshId `
            $logOutput
        $newTaskLines = @()
        foreach ($line in $snapshot.TaskLines) {
            if (-not $script:dmiSeenTaskLines.ContainsKey($line)) {
                $script:dmiSeenTaskLines[$line] = $true
                $newTaskLines += $line
                Add-DmiForecastOutput $line
            }
        }

        $escapedRefreshId = [uri]::EscapeDataString($script:dmiRefreshId)
        $script:dmiRefreshStatus = Invoke-RestMethod `
            -Uri "http://localhost:5001/preparedness/refreshes/$escapedRefreshId" `
            -TimeoutSec 5 `
            -ErrorAction Stop
        $decisionStatus = [string]$script:dmiRefreshStatus.decision_status
        if ($decisionStatus -in @("decision", "disabled", "error")) {
            $alertLevel = [string]$script:dmiRefreshStatus.variables.alertLevel
            $warningCategory = [string]$script:dmiRefreshStatus.variables.dmiWarningCategory
            $transition = [string]$script:dmiRefreshStatus.transition
            $processSummary = "Camunda process=none"
            if (-not [string]::IsNullOrWhiteSpace(
                [string]$script:dmiRefreshStatus.process_instance_key
            )) {
                $processState = [string]$script:dmiRefreshStatus.process_state
                if ([string]::IsNullOrWhiteSpace($processState)) {
                    $processState = [string]$script:dmiRefreshStatus.process_observation
                }
                $processSummary = (
                    "Camunda process=$($script:dmiRefreshStatus.process_instance_key) " +
                    "mode=$($script:dmiRefreshStatus.process_mode) " +
                    "state=$processState"
                )
            }
            if ($newTaskLines.Count -gt 0) {
                $script:dmiQuietPolls = 0
            } else {
                $script:dmiQuietPolls += 1
            }

            if (-not $script:dmiOutcomeDisplayed) {
                Add-DmiForecastOutput(
                    "Preparedness outcome: status=$decisionStatus level=$alertLevel category=$warningCategory transition=$transition; $processSummary."
                )
                $script:dmiOutcomeDisplayed = $true
            }
            if ($decisionStatus -ne "decision") {
                Add-DmiForecastOutput(
                    "The refresh did not produce a valid preparedness decision; inspect its status details."
                )
                Complete-DmiForecastRefresh
                return
            }
            if (
                $warningCategory -notin @(
                    "NONE",
                    "CATEGORY_1",
                    "CATEGORY_2",
                    "CATEGORY_3"
                )
            ) {
                throw "The refresh result did not contain a valid DMI warning category."
            }
            if ($alertLevel -eq "NONE") {
                Add-DmiForecastOutput(
                    "No warning threshold was crossed; no escalation tasks were expected."
                )
                Complete-DmiForecastRefresh
                return
            }
            if ($transition -ne "opened" -or $script:dmiSeenTaskLines.Count -gt 0) {
                if ($script:dmiQuietPolls -ge 5) {
                    if ($script:dmiSeenTaskLines.Count -eq 0) {
                        Add-DmiForecastOutput(
                            "This refresh did not open a new preparedness episode; no new escalation tasks were expected."
                        )
                    }
                    Complete-DmiForecastRefresh
                    return
                }
            } else {
                $script:dmiQuietPolls = 0
            }
        }

        if ([DateTime]::UtcNow -ge $script:dmiPollDeadline) {
            if ($decisionStatus -notin @("decision", "disabled", "error")) {
                Add-DmiForecastOutput(
                    "No terminal decision was recorded for refresh $script:dmiRefreshId; current status is $decisionStatus."
                )
            } elseif ($script:dmiRefreshStatus.transition -eq "opened" -and
                $script:dmiSeenTaskLines.Count -eq 0) {
                Add-DmiForecastOutput(
                    "The warning opened an episode, but no escalation task was logged before the timeout."
                )
            }
            Complete-DmiForecastRefresh
        }
    } catch {
        Add-DmiForecastOutput(
            "The DMI refresh was submitted, but its outcome could not be read: $($_.Exception.Message)"
        )
        Complete-DmiForecastRefresh
    }
})

$operateButton.Add_Click({
    Start-Process "http://localhost:8081"
})

$fetchDmiButton.Add_Click({
    $script:dmiFetchButton.Enabled = $false
    $outputBox.AppendText("Fetching the latest DMI forecast and starting its preparedness process...`r`n")
    $outputBox.Refresh()

    try {
        $script:dmiRequest = [System.Net.Http.HttpRequestMessage]::new(
            [System.Net.Http.HttpMethod]::Post,
            "http://localhost:5000/ingest/forecast"
        )
        $script:dmiRequestTask = $script:dmiHttpClient.SendAsync(
            $script:dmiRequest
        )
        $script:dmiPhase = "request"
        $script:dmiPollTimer.Start()
    } catch {
        Add-DmiForecastOutput(
            "DMI forecast fetch failed: $($_.Exception.Message)"
        )
        Complete-DmiForecastRefresh
    }
})

$form.Add_FormClosing({
    $script:dmiPollTimer.Stop()
    if ($script:dmiLogProcess) {
        if (-not $script:dmiLogProcess.HasExited) {
            $script:dmiLogProcess.Kill()
        }
        $script:dmiLogProcess.Dispose()
        $script:dmiLogProcess = $null
    }
    if ($script:dmiHttpClient) {
        $script:dmiHttpClient.CancelPendingRequests()
        $script:dmiHttpClient.Dispose()
    }
    if ($script:dmiRequest) {
        $script:dmiRequest.Dispose()
        $script:dmiRequest = $null
    }
})

$runButton.Add_Click({
    $runButton.Enabled = $false
    $randomRunButton.Enabled = $false
    $outputBox.Clear()

    try {
        $stamp = Get-Date -Format "yyyyMMddHHmmssfff"
        $locationId = "e2e-test-$stamp"
        $health = Invoke-RestMethod `
            -Uri "http://localhost:5001/health" `
            -TimeoutSec 5 `
            -ErrorAction Stop
        if ($health.status -ne "ok") {
            throw "Communication is not ready (health status: $($health.status))."
        }

        $seaLevelCm = Get-Random -Minimum 150 -Maximum 201
        $informationLeadHours = Get-Random -Minimum 5 -Maximum 7
        $stateLeadHours = Get-Random -Minimum 3 -Maximum 5
        $operationalLeadHours = Get-Random -Minimum 0 -Maximum 3

        $outputBox.AppendText("Location: $locationId`r`n")
        $outputBox.AppendText("Randomized sea level: $seaLevelCm cm (CATEGORY_2)`r`n")
        $outputBox.AppendText("Running staged alert decisions and automatic clear...`r`n`r`n")
        $outputBox.Refresh()

        $refreshId = "e2e-$stamp-information"
        Send-TestRefresh $locationId $refreshId $seaLevelCm $informationLeadHours
        $outputBox.AppendText(
            "Sent INFORMATION forecast: $seaLevelCm cm at $informationLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $informationStatus = Wait-ForDecision `
            $refreshId "INFORMATION" "INFORMATION" "CATEGORY_2" "opened" `
            $outputBox
        if (
            [string]::IsNullOrWhiteSpace([string]$informationStatus.case_id) -or
            [string]::IsNullOrWhiteSpace([string]$informationStatus.process_instance_key)
        ) {
            throw "INFORMATION did not report its parent process identity."
        }
        if ([string]$informationStatus.process_mode -ne "parent") {
            throw "INFORMATION did not start the simulation parent process."
        }
        $caseId = Wait-ForCamundaTasks `
            @("internalPreparedness", "informationPreparedness") `
            $refreshId "INFORMATION" $outputBox
        if ($caseId -ne [string]$informationStatus.case_id) {
            throw "INFORMATION task logs do not match the refresh parent process case."
        }

        $refreshId = "e2e-$stamp-state"
        Send-TestRefresh $locationId $refreshId $seaLevelCm $stateLeadHours
        $outputBox.AppendText(
            "Sent STATE forecast: $seaLevelCm cm at $stateLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $stateStatus = Wait-ForDecision `
            $refreshId "STATE" "STATE" "CATEGORY_2" "escalated" `
            $outputBox
        Assert-SameSimulationProcess `
            $stateStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "STATE"
        Wait-ForCamundaTasks `
            @("staffPreparedness") `
            $refreshId "STATE" $outputBox

        $refreshId = "e2e-$stamp-operational"
        Send-TestRefresh $locationId $refreshId $seaLevelCm $operationalLeadHours
        $outputBox.AppendText(
            "Sent OPERATIONAL forecast: $seaLevelCm cm at $operationalLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $operationalStatus = Wait-ForDecision `
            $refreshId "OPERATIONAL" "OPERATIONAL" "CATEGORY_2" "escalated" `
            $outputBox
        Assert-SameSimulationProcess `
            $operationalStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "OPERATIONAL"
        Wait-ForCamundaTasks `
            @(
                "operationalPreparedness",
                "policeNotification",
                "policeMobilization",
                "citizenEvacuation"
            ) `
            $refreshId "OPERATIONAL" $outputBox

        $refreshId = "e2e-$stamp-clear"
        Send-TestRefresh $locationId $refreshId 99 1
        $outputBox.AppendText("Sent NONE forecast: 99 cm at 1 hour to clear the alert.`r`n")
        $outputBox.Refresh()
        $clearStatus = Wait-ForDecision `
            $refreshId "clear/NONE" "NONE" "NONE" "cleared" `
            $outputBox
        Assert-SameSimulationProcess `
            $clearStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "clear/NONE"
        Wait-ForTraceSeal $caseId $outputBox
        $applicationVersion = Test-ApplicationVersionLogFiles $caseId
        $outputBox.AppendText(
            "Application version $applicationVersion contains the KDI audit events and sealed trace for case $caseId.`r`n"
        )

        $outputBox.AppendText(
            "`r`nPASS: INFORMATION, STATE, OPERATIONAL, and NONE decisions shared one parent process; KDI audit events and task activities were logged, the completed process trace was sealed, and its logs use the active application version.`r`n"
        )
    } catch {
        $outputBox.AppendText("FULL FLOW TEST FAILED: $($_.Exception.Message)`r`n")
        $outputBox.AppendText("Check that the Docker Compose services are running and healthy.`r`n")
    } finally {
        $runButton.Enabled = $true
        $randomRunButton.Enabled = $true
    }
})

$randomRunButton.Add_Click({
    $runButton.Enabled = $false
    $randomRunButton.Enabled = $false
    $outputBox.Clear()

    try {
        $stamp = Get-Date -Format "yyyyMMddHHmmssfff"
        $locationId = "e2e-random-$stamp"
        $health = Invoke-RestMethod `
            -Uri "http://localhost:5001/health" `
            -TimeoutSec 5 `
            -ErrorAction Stop
        if ($health.status -ne "ok") {
            throw "Communication is not ready (health status: $($health.status))."
        }

        $informationSeaLevelCm = Get-Random -Minimum 160 -Maximum 181
        $dipStage = Get-Random -Minimum 0 -Maximum 3
        if ($dipStage -eq 1) {
            $stateSeaLevelCm = Get-Random `
                -Minimum 151 `
                -Maximum $informationSeaLevelCm
            $operationalSeaLevelCm = Get-Random `
                -Minimum ($informationSeaLevelCm + 1) `
                -Maximum 201
            $waterPattern = "dip before STATE, then rise before OPERATIONAL"
        } elseif ($dipStage -eq 2) {
            $stateSeaLevelCm = Get-Random `
                -Minimum ($informationSeaLevelCm + 1) `
                -Maximum 191
            $operationalSeaLevelCm = Get-Random `
                -Minimum 151 `
                -Maximum $stateSeaLevelCm
            $waterPattern = "rise before STATE, then dip before OPERATIONAL"
        } else {
            $stateSeaLevelCm = Get-Random `
                -Minimum ($informationSeaLevelCm + 1) `
                -Maximum 191
            $operationalSeaLevelCm = Get-Random `
                -Minimum ($stateSeaLevelCm + 1) `
                -Maximum 201
            $waterPattern = "rise through all preparedness levels"
        }

        $informationLeadHours = Get-Random -Minimum 5 -Maximum 7
        $stateLeadHours = Get-Random -Minimum 3 -Maximum 5
        $operationalLeadHours = Get-Random -Minimum 0 -Maximum 3

        $outputBox.AppendText("Location: $locationId`r`n")
        $outputBox.AppendText(
            "Randomized water levels: INFORMATION $informationSeaLevelCm cm, STATE $stateSeaLevelCm cm, OPERATIONAL $operationalSeaLevelCm cm.`r`n"
        )
        $outputBox.AppendText("Water pattern: $waterPattern.`r`n")
        $outputBox.AppendText(
            "All escalation readings remain in CATEGORY_2; running the randomized flow in one parent process.`r`n`r`n"
        )
        $outputBox.Refresh()

        $refreshId = "e2e-random-$stamp-information"
        Send-TestRefresh `
            $locationId $refreshId `
            $informationSeaLevelCm $informationLeadHours
        $outputBox.AppendText(
            "Sent INFORMATION forecast: $informationSeaLevelCm cm at $informationLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $informationStatus = Wait-ForDecision `
            $refreshId "INFORMATION" "INFORMATION" "CATEGORY_2" "opened" `
            $outputBox
        if (
            [string]::IsNullOrWhiteSpace([string]$informationStatus.case_id) -or
            [string]::IsNullOrWhiteSpace([string]$informationStatus.process_instance_key)
        ) {
            throw "INFORMATION did not report its parent process identity."
        }
        if ([string]$informationStatus.process_mode -ne "parent") {
            throw "INFORMATION did not start the simulation parent process."
        }
        $caseId = Wait-ForCamundaTasks `
            @("internalPreparedness", "informationPreparedness") `
            $refreshId "INFORMATION" $outputBox
        if ($caseId -ne [string]$informationStatus.case_id) {
            throw "INFORMATION task logs do not match the refresh parent process case."
        }

        $refreshId = "e2e-random-$stamp-state"
        Send-TestRefresh `
            $locationId $refreshId `
            $stateSeaLevelCm $stateLeadHours
        $outputBox.AppendText(
            "Sent STATE forecast: $stateSeaLevelCm cm at $stateLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $stateStatus = Wait-ForDecision `
            $refreshId "STATE" "STATE" "CATEGORY_2" "escalated" `
            $outputBox
        Assert-SameSimulationProcess `
            $stateStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "STATE"
        Wait-ForCamundaTasks `
            @("staffPreparedness") `
            $refreshId "STATE" $outputBox

        $refreshId = "e2e-random-$stamp-operational"
        Send-TestRefresh `
            $locationId $refreshId `
            $operationalSeaLevelCm $operationalLeadHours
        $outputBox.AppendText(
            "Sent OPERATIONAL forecast: $operationalSeaLevelCm cm at $operationalLeadHours hours.`r`n"
        )
        $outputBox.Refresh()
        $operationalStatus = Wait-ForDecision `
            $refreshId "OPERATIONAL" "OPERATIONAL" "CATEGORY_2" "escalated" `
            $outputBox
        Assert-SameSimulationProcess `
            $operationalStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "OPERATIONAL"
        Wait-ForCamundaTasks `
            @(
                "operationalPreparedness",
                "policeNotification",
                "policeMobilization",
                "citizenEvacuation"
            ) `
            $refreshId "OPERATIONAL" $outputBox

        $refreshId = "e2e-random-$stamp-clear"
        Send-TestRefresh $locationId $refreshId 99 1
        $outputBox.AppendText(
            "Sent NONE forecast: 99 cm at 1 hour to clear the alert.`r`n"
        )
        $outputBox.Refresh()
        $clearStatus = Wait-ForDecision `
            $refreshId "clear/NONE" "NONE" "NONE" "cleared" `
            $outputBox
        Assert-SameSimulationProcess `
            $clearStatus $informationStatus.case_id `
            $informationStatus.process_instance_key "clear/NONE"
        Wait-ForTraceSeal $caseId $outputBox
        $applicationVersion = Test-ApplicationVersionLogFiles $caseId
        $outputBox.AppendText(
            "Application version $applicationVersion contains the audit events and sealed trace for case $caseId.`r`n"
        )
        $outputBox.AppendText(
            "`r`nPASS: randomized water levels completed INFORMATION, STATE, OPERATIONAL, and NONE in one parent process; task activities were logged and the completed trace was sealed.`r`n"
        )
    } catch {
        $outputBox.AppendText("RANDOM FLOW TEST FAILED: $($_.Exception.Message)`r`n")
        $outputBox.AppendText("Check that the Docker Compose services are running and healthy.`r`n")
    } finally {
        $runButton.Enabled = $true
        $randomRunButton.Enabled = $true
    }
})

[void]$form.ShowDialog()
