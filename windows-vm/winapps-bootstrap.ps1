$q='\\tsclient\oelaunch'
for($i=0;$i -lt 240 -and -not (Test-Path "$q\agent.ps1");$i++){Start-Sleep -Milliseconds 250}
try{. ([ScriptBlock]::Create([IO.File]::ReadAllText("$q\agent.ps1")))}catch{try{[IO.File]::AppendAllText("$q\agent.log","bootstrap failed $($_.Exception.Message)`r`n")}catch{};logoff}
