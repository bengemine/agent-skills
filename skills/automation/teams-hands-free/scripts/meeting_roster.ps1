# Prints the real name of everyone in the open Teams desktop meeting, one per line.
# It opens the meeting's People panel for a few seconds, reads the rows, then closes the panel.
# Prints NO_MEETING, NO_PEOPLE_BUTTON or NO_ROSTER when it cannot.
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[System.Windows.Automation.AutomationElement]; $T=[System.Windows.Automation.TreeScope]; $TC=[System.Windows.Automation.Condition]::TrueCondition
function Hit($e){ $p=$null
  if($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$p)){ $p.Invoke(); return }
  if($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$p)){ $p.Toggle() } }
$nc=New-Object System.Windows.Automation.PropertyCondition($A::NameProperty,'Leave')
$w=$A::RootElement.FindAll($T::Children,$TC) | ?{ $_.FindFirst($T::Descendants,$nc) } | select -First 1
if(-not $w){ 'NO_MEETING'; exit }
$b=$w.FindAll($T::Descendants,$TC) | ?{ $_.Current.Name -eq 'People' -and $_.Current.IsEnabled } | select -First 1
if(-not $b){ 'NO_PEOPLE_BUTTON'; exit }
# Each person row is named "<name>, Has control ..., muted, ...". Note-taker bots end in " Unverified".
Hit $b; $rows=@()
for($i=0; $i -lt 10 -and -not $rows; $i++){ Start-Sleep -Milliseconds 800
  $rows=@($w.FindAll($T::Descendants,$TC) | %{ $_.Current.Name } | ?{ $_ -match ', (Has control|Context menu|Has context menu)' }) }
Hit $b
if(-not $rows){ 'NO_ROSTER'; exit }
$rows | %{ $_ -replace '^Myself video, ','' -replace ',.*$','' } | ?{ $_ -notmatch ' Unverified$' } | sort -Unique
