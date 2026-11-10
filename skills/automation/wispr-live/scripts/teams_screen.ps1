# Streams pictures of the Teams meeting window, even when other windows cover it.
# Runs until stopped. Prints one line per event:
#   F <epoch-ms> <base64 jpeg>    a picture
#   S CAPTURING|MINIMIZED|NO_WINDOW   when the window state changes
# A minimized window cannot be captured: Windows stops drawing it.
param([int]$EveryMs = 500, [int]$Quality = 80, [switch]$Once)
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System; using System.Runtime.InteropServices; using System.Text;
public class W {
 public delegate bool EnumProc(IntPtr h, IntPtr l);
 [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr l);
 [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
 [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
 [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint f);
 public struct RECT { public int L,T,R,B; }
}
"@
# The main Teams window's title starts with its section name; the meeting window's title starts with the meeting or people.
$sections = 'Chat','Activity','Calendar','Teams','Calls','OneDrive','Apps','Communities','Files','Copilot','Settings'

function Find-Meeting {
  $teams = (Get-Process -Name ms-teams,Teams -ErrorAction SilentlyContinue).Id
  $found = New-Object System.Collections.ArrayList
  [W]::EnumWindows({ param($h,$l)
    $p=0; [void][W]::GetWindowThreadProcessId($h,[ref]$p)
    if ($teams -contains $p -and [W]::IsWindowVisible($h)) {
      $sb=New-Object Text.StringBuilder 512; [void][W]::GetWindowText($h,$sb,512); $t=$sb.ToString()
      if ($t.Length -gt 0 -and $sections -notcontains ($t -split ' \| ')[0]) {
        $r=New-Object W+RECT; [void][W]::GetWindowRect($h,[ref]$r)
        [void]$found.Add([pscustomobject]@{H=$h;W=$r.R-$r.L;Ht=$r.B-$r.T;Min=[W]::IsIconic($h)})
      }
    }; $true }, [IntPtr]::Zero) | Out-Null
  $win = $found | Where-Object { -not $_.Min -and $_.W -gt 300 } | Sort-Object { $_.W * $_.Ht } -Descending | Select-Object -First 1
  if ($win) { return $win }
  if ($found | Where-Object { $_.Min }) { return 'MINIMIZED' }
  return 'NO_WINDOW'
}

$jpg = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
$ep = New-Object Drawing.Imaging.EncoderParameters 1
$ep.Param[0] = New-Object Drawing.Imaging.EncoderParameter([Drawing.Imaging.Encoder]::Quality, [long]$Quality)
$out = [Console]::Out
$state = ''; $win = $null; $lastFind = [DateTime]::MinValue
while ($true) {
  $t0 = [DateTime]::UtcNow
  # Look for the window again every 3 seconds, or when it closes or is minimized.
  if (($t0 - $lastFind).TotalSeconds -ge 3 -or -not ($win -is [psobject]) -or -not [W]::IsWindow($win.H) -or [W]::IsIconic($win.H)) {
    $win = Find-Meeting; $lastFind = $t0
    if ($win -is [psobject]) { $r=New-Object W+RECT; [void][W]::GetWindowRect($win.H,[ref]$r); $win.W=$r.R-$r.L; $win.Ht=$r.B-$r.T }
  }
  $now = if ($win -is [psobject]) { 'CAPTURING' } else { $win }
  if ($now -ne $state) { $out.WriteLine("S $now"); $out.Flush(); $state = $now }
  if ($win -is [psobject]) {
    $bmp = New-Object Drawing.Bitmap $win.W, $win.Ht
    $g = [Drawing.Graphics]::FromImage($bmp); $dc = $g.GetHdc()
    [void][W]::PrintWindow($win.H, $dc, 2); $g.ReleaseHdc($dc); $g.Dispose()
    $ms = New-Object IO.MemoryStream; $bmp.Save($ms, $jpg, $ep); $bmp.Dispose()
    $epoch = [long](($t0 - [DateTime]'1970-01-01').TotalMilliseconds)
    $out.WriteLine("F $epoch " + [Convert]::ToBase64String($ms.ToArray())); $out.Flush(); $ms.Dispose()
  }
  if ($Once) { break }
  $wait = $EveryMs - [int]([DateTime]::UtcNow - $t0).TotalMilliseconds
  if ($wait -gt 0) { Start-Sleep -Milliseconds $wait }
}
