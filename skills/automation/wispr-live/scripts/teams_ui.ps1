# Drives the Teams desktop app through Windows UI Automation. Used only by references/join-call.md.
# teams_ui.ps1 -Action restore|dump
# teams_ui.ps1 -Action open -Name "<group chat name>"
# teams_ui.ps1 -Action press -Name "<exact button name>"
# teams_ui.ps1 -Action meetnow -Name "<group chat name>"   (presses the Meet now button in that chat's header)
param([string]$Action,[string]$Name)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[System.Windows.Automation.AutomationElement]; $T=[System.Windows.Automation.TreeScope]; $TC=[System.Windows.Automation.Condition]::TrueCondition
function Wins { $A::RootElement.FindAll($T::Children,$TC) | ?{ $_.Current.Name -like '*Microsoft Teams*' } }
function All { foreach($w in Wins){ $w.FindAll($T::Descendants,$TC) } }
function Hit($e){
  $p=$null
  if($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$p)){ $p.Invoke(); return 'invoked' }
  if($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$p)){ $p.Select(); return 'selected' }
  if($e.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$p)){ $p.Toggle(); return 'toggled' }
  return 'no pattern' }
switch($Action){
 'restore' { Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr h,int c); [DllImport("user32.dll")] public static extern bool IsIconic(System.IntPtr h);'
          foreach($pr in Get-Process ms-teams -EA 0 | ?{ $_.MainWindowHandle -ne 0 }){ $h=$pr.MainWindowHandle
            if([W.U]::IsIconic($h)){ [W.U]::ShowWindow($h,3) | Out-Null; "restored: "+$pr.MainWindowTitle } else { "not minimized: "+$pr.MainWindowTitle } } }
 'dump' { foreach($w in Wins){ "WIN: "+$w.Current.Name }
          All | ?{ $_.Current.ControlType.ProgrammaticName -match 'Button|CheckBox|MenuItem' -and $_.Current.Name } | %{ $_.Current.ControlType.ProgrammaticName.Replace('ControlType.','')+" | "+$_.Current.Name } }
 'open' { $e=All | ?{ $_.Current.ControlType.ProgrammaticName -eq 'ControlType.TreeItem' -and $_.Current.Name -like "Group chat $Name *" } | select -First 1
          if($e){ "open: "+(Hit $e) } else { 'NOT_FOUND' } }
 'press'{ $e=All | ?{ $_.Current.Name -eq $Name -and $_.Current.IsEnabled } | select -First 1
          if($e){ "press '$Name': "+(Hit $e) } else { 'NOT_FOUND' } }
 'meetnow'{ $w=Wins | ?{ $_.Current.Name -like "Chat | $Name |*" } | select -First 1
          if(-not $w){ 'CHAT_NOT_OPEN'; break }
          # Two buttons share this name. The left one starts an unrelated meeting; the header one, furthest right, belongs to the chat.
          $e=@($w.FindAll($T::Descendants,$TC) | ?{ $_.Current.Name -eq 'Meet now' -and $_.Current.IsEnabled } | sort { $_.Current.BoundingRectangle.X } -Descending) | select -First 1
          if($e){ "meetnow: "+(Hit $e) } else { 'NOT_FOUND' } }
}
