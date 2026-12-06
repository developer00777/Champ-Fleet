<#
  Champ Fleet launcher.
    fleet                 open the fleet window (all worker panes, board, alerts)
    fleet status          board summary
    fleet add ...         add a card   (same args as: python kb.py add --help)
    fleet list|show|comment|move ...   passthrough to kb.py
    fleet env             which Docker stacks are running
    fleet worker a b ...  (re)open those workers in a new tab
#>
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$py = (Get-Command python).Source

if ($Rest -and $Rest.Count -gt 0) {
    switch ($Rest[0]) {
        'env' { docker ps --format 'table {{.Label "com.docker.compose.project"}}\t{{.Names}}\t{{.Status}}\t{{.Ports}}'; return }
        'worker' {
            # fleet worker <name> [<name> ...]  -> (re)open those workers as panes in a new tab of the fleet window
            $names = $Rest[1..($Rest.Count - 1)]
            $cmds = @(); $i = 0
            foreach ($n in $names) {
                $pane = "--title `"$n`" -d `"$here`" `"$py`" `"$here\worker.py`" $n"
                if ($i -eq 0) { $cmds += "new-tab --tabColor `"#E8590C`" $pane" } elseif ($i % 2 -eq 1) { $cmds += "split-pane -V $pane" } else { $cmds += "split-pane -H $pane" }
                $i++
            }
            Start-Process wt.exe -ArgumentList ("-w champ-fleet " + ($cmds -join ' ; '))
            return
        }
        default { & $py "$here\kb.py" @Rest; return }
    }
}

function Pane([string]$title, [string]$script, [string]$arg) {
    return "--title `"$title`" -d `"$here`" `"$py`" `"$here\$script`" $arg"
}

$tabs = @(
    @{ name = 'Control'; panes = @((Pane 'orchestrator' 'worker.py' 'orchestrator'), (Pane 'board' 'kb.py' 'status --watch'), (Pane 'alerts' 'watcher.py' '')) },
    @{ name = 'AWS';     panes = @((Pane 'aws-infra' 'worker.py' 'aws-infra'), (Pane 'aws-backend' 'worker.py' 'aws-backend'), (Pane 'aws-qa' 'worker.py' 'aws-qa')) },
    @{ name = 'Mobile';  panes = @((Pane 'flutter-dev' 'worker.py' 'flutter-dev'), (Pane 'flutter-ui' 'worker.py' 'flutter-ui'), (Pane 'mobile-qa' 'worker.py' 'mobile-qa')) },
    @{ name = 'Web';     panes = @((Pane 'web-frontend' 'worker.py' 'web-frontend'), (Pane 'web-backend' 'worker.py' 'web-backend'), (Pane 'web-qa' 'worker.py' 'web-qa')) },
    @{ name = 'Ship';    panes = @((Pane 'reviewer' 'worker.py' 'reviewer'), (Pane 'cf-deployer' 'worker.py' 'cf-deployer')) }
)

$parts = @()
foreach ($t in $tabs) {
    $p = $t.panes
    $parts += "new-tab --tabColor `"#E8590C`" $($p[0])"
    if ($p.Count -ge 2) { $parts += "split-pane -V --size 0.5 $($p[1])" }
    if ($p.Count -ge 3) { $parts += "split-pane -H --size 0.5 $($p[2])" }
}
$parts += 'focus-tab -t 0'
$wtArgs = "-w champ-fleet " + ($parts -join ' ; ')
Start-Process wt.exe -ArgumentList $wtArgs
Write-Host "Champ Fleet window opened. Boards: Obsidian > Kanban > AWS Lab / Mobile / Web Env Board."
