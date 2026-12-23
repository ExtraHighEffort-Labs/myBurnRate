<#
.SYNOPSIS
    Presses named buttons and tabs in a window's web page through Windows UI Automation, as a screen reader would.
    It moves no pointer and sends no keys. Prints what it did. Exit 1 when a control never appears.
#>
param(
    [Parameter(Mandatory = $true)][string]$Window,
    [Parameter(Mandatory = $true)][string]$Names,
    [int]$Seconds = 60
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$auto = [Windows.Automation.AutomationElement]
$kinds = [Windows.Automation.ControlType]::Button, [Windows.Automation.ControlType]::TabItem, [Windows.Automation.ControlType]::MenuItem
$pressable = New-Object Windows.Automation.OrCondition([Windows.Automation.Condition[]]($kinds | ForEach-Object {
            New-Object Windows.Automation.PropertyCondition($auto::ControlTypeProperty, $_) }))

function Find-Control([string]$Name) {
    # The exact name, or else one that starts with it: a badge such as "Update available" becomes part of the name.
    $titled = New-Object Windows.Automation.PropertyCondition($auto::NameProperty, $Window)
    $all = @(foreach ($top in $auto::RootElement.FindAll('Children', $titled)) {
            $top.FindAll('Descendants', $pressable) | Where-Object { $_.Current.IsEnabled }
        })
    $exact = @($all | Where-Object { $_.Current.Name -eq $Name })
    if ($exact) { return $exact[0] }
    @($all | Where-Object { $_.Current.Name.StartsWith("$Name ") })[0]
}

function Show-Controls {
    $titled = New-Object Windows.Automation.PropertyCondition($auto::NameProperty, $Window)
    foreach ($top in $auto::RootElement.FindAll('Children', $titled)) {
        $all = $top.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition)
        ($all | ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -Unique -First 60) -join ' | '
    }
}

foreach ($name in $Names -split '>') {
    $name = $name.Trim()
    $end = (Get-Date).AddSeconds($Seconds)
    do {
        $control = try { Find-Control $name } catch { $null }  # the page redraws while it is read
        if (-not $control) { Start-Sleep -Milliseconds 500 }
    } until ($control -or (Get-Date) -gt $end)
    if (-not $control) {
        "'$name' never appeared. The window has: $(Show-Controls)"
        exit 1
    }
    $pattern = $null
    if ($control.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { $pattern.Invoke() }
    elseif ($control.TryGetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) { $pattern.Select() }
    elseif ($control.TryGetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$pattern)) { $pattern.Expand() }
    else { "'$name' cannot be pressed"; exit 1 }
    "pressed '$name'"
}
