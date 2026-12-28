$q='\\tsclient\oelaunch'
for($i=0;$i -lt 240 -and -not (Test-Path $q);$i++){Start-Sleep -Milliseconds 250}
function L($m){try{[IO.File]::AppendAllText("$q\agent.log",(Get-Date -Format 'HH:mm:ss')+' '+$m+"`r`n")}catch{}}
function A{try{[IO.File]::WriteAllText("$q\agent.alive",'1')}catch{}}
function S{
 $t0=Get-Date
 try{
  Add-Type -AssemblyName System.Drawing -ErrorAction SilentlyContinue
  $sh=New-Object -ComObject WScript.Shell
  $f=@{'{6D809377-6AF0-444B-8957-A3773F02200E}'=$env:ProgramFiles;'{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}'=${env:ProgramFiles(x86)};'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}'="$env:windir\System32";'{F38BF404-1D43-42F2-9305-67DE0B28FC23}'=$env:windir}
  $c=@{}
  foreach($x in @([Environment]::GetFolderPath('CommonPrograms'),[Environment]::GetFolderPath('Programs'))){
   Get-ChildItem -LiteralPath $x -Recurse -Filter *.lnk -ErrorAction SilentlyContinue|ForEach-Object{
    A;$t='';try{$t=$sh.CreateShortcut($_.FullName).TargetPath}catch{}
    if($t -like '*.exe'){$c[$_.BaseName]=$t}}}
  try{Get-StartApps|ForEach-Object{
   $p=$_.AppID;foreach($k in $f.Keys){if($f[$k] -and $p.StartsWith($k,'OrdinalIgnoreCase')){$p=$f[$k]+$p.Substring($k.Length)}}
   if($p -match '^[A-Za-z]:\\.+\.exe$' -and -not $c.ContainsKey($_.Name)){$c[$_.Name]=$p}}}catch{}
  $r=foreach($n in $c.Keys){
   if($n -match 'uninstall|disinstall|readme|leggimi|help|guida|setup|website|sito web'){continue}
   $p=$c[$n];if(-not (Test-Path -LiteralPath $p)){continue}
   $i='';try{$b=[Drawing.Icon]::ExtractAssociatedIcon($p).ToBitmap();$m=New-Object IO.MemoryStream;$b.Save($m,[Drawing.Imaging.ImageFormat]::Png);$i=[Convert]::ToBase64String($m.ToArray())}catch{}
   [pscustomobject]@{name=$n;program=$p;icon=$i}}
  $j=ConvertTo-Json -Compress -InputObject @($r|Sort-Object name)
  [IO.File]::WriteAllText("$q\apps.tmp",$j,(New-Object Text.UTF8Encoding $false))
  Move-Item -LiteralPath "$q\apps.tmp" -Destination "$q\apps.json" -Force
  L "scan $(@($r).Count) programs in $([int]((Get-Date)-$t0).TotalSeconds) s"
 }catch{try{[IO.File]::WriteAllText("$q\apps-error.txt",$_.Exception.Message)}catch{};L "scan failed $($_.Exception.Message)"}
}
# Window placement: FreeRDP does not tell Windows the size Omarchy gives a RemoteApp window (tiling, floating,
# resizing), so Windows kept drawing the app at its own size and the window looked cut. The launcher writes
# geometry.txt (x, y, width, height, title of each app window, desktop coordinates); each window with a unique
# title is moved to that rectangle, once per change. Titles are never logged.
function G{
 try{$t=[IO.File]::GetLastWriteTimeUtc("$q\geometry.txt")}catch{return}
 $g=@();try{$g=[IO.File]::ReadAllLines("$q\geometry.txt",[Text.Encoding]::UTF8)}catch{return}
 $want=@{};$dup=@{};foreach($l in $g){$f=$l -split "`t",5;if($f.Count -eq 5 -and $f[4]){if($want.ContainsKey($f[4])){$dup[$f[4]]=1}else{$want[$f[4]]=$f}}}
 $have=[OE.W]::Titled();$n=0
 foreach($k in $want.Keys){if($dup.ContainsKey($k)){continue};$w=$k
  # Long titles (Edge: page title + profile + browser) reach Omarchy cut by RemoteApp: the one Windows title that
  # starts with the cut title is the same window
  if(-not $have.ContainsKey($k)){if($k.Length -lt 100){continue};$p=@($have.Keys|?{$_.StartsWith($k,[StringComparison]::Ordinal)});if($p.Count -ne 1){continue};$w=$p[0]}
  $n++;$f=$want[$k];$h=$have[$w];$tg="$($f[0]),$($f[1]) $($f[2])x$($f[3])"
  if($last["$h"] -ne $tg){$last["$h"]=$tg;if([OE.W]::IsZoomed($h)){[void][OE.W]::ShowWindow($h,9)}
   # Omarchy shows the visible frame: the invisible Windows 10/11 border is added back (else a floating window
   # moved 7 pixels at each round)
   $b=[OE.W]::Border($h)
   [void][OE.W]::SetWindowPos($h,[IntPtr]::Zero,[int]$f[0]-$b[0],[int]$f[1]-$b[1],[int]$f[2],[int]$f[3],0x14);$r=New-Object OE.W+RECT;[void][OE.W]::GetWindowRect($h,[ref]$r)
   L "placed a window at $tg (border $($b[0]),$($b[1]); Windows now $($r.L),$($r.T) $($r.R-$r.L)x$($r.B-$r.T))"}}
 $m="$($want.Count)/$n";if($m -ne $script:gm){$script:gm=$m;L "geometry: $($want.Count) Omarchy windows, $n matched"}
}
# Which program owns each window title: the launcher gives each app window its own window class in Omarchy
# (oe-winapp-<app>) from it. Only titles with one window, as for geometry; written when it changes.
function O{
 try{$o=[OE.W]::Owners()}catch{return}
 $t=New-Object Text.StringBuilder;$px=@{}
 foreach($k in $o.Keys){$i=$o[$k];if(-not $px.ContainsKey($i)){$x='';try{$x=(Get-Process -Id $i -ErrorAction Stop).Path}catch{};$px[$i]=$x}
  if($px[$i]){[void]$t.Append($k.Replace("`t",' ')+"`t"+$px[$i]+"`n")}}
 $v=$t.ToString();if($v -ne $script:ow){$script:ow=$v;try{[IO.File]::WriteAllText("$q\owners.tmp",$v,(New-Object Text.UTF8Encoding $false));Move-Item -LiteralPath "$q\owners.tmp" -Destination "$q\owners.txt" -Force}catch{}}
}
$fresh=$false;$mx=New-Object Threading.Mutex($false,'Local\OmarchyEnterpriseWinApps',[ref]$fresh)
if(-not $fresh){L 'previous apps session still open: logging off';try{[IO.File]::WriteAllText("$q\agent.stale",'1');Remove-Item -LiteralPath "$q\agent.alive" -Force -ErrorAction SilentlyContinue;[IO.File]::WriteAllText("$q\agent.ended",'1')}catch{};logoff;return}
function I{try{[IO.File]::ReadAllText("$q\connection.id").Trim()}catch{''}}
$cid=I
L 'start';$scanned=$false;$t1=Get-Date;$ow=$null;$known=@{};$last=@{};$gm=$null;$z=$null;$me=[Diagnostics.Process]::GetCurrentProcess();$seen=$false;$idle=0;$start=Get-Date
# Windows 11 menus (File in Notepad...) are translucent popups that RemoteApp shows as an empty grey rectangle: turn the
# transparency effects of this account off, before the first app starts. Nothing is written when they are off already.
$th='HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize';$tell=$false
try{if((Get-ItemProperty -LiteralPath $th -Name EnableTransparency -ErrorAction SilentlyContinue).EnableTransparency -eq 0){L 'transparency effects already off'}
 else{if(-not (Test-Path -LiteralPath $th)){[void](New-Item -Path $th -Force)}
  [void](New-ItemProperty -LiteralPath $th -Name EnableTransparency -PropertyType DWord -Value 0 -Force -ErrorAction Stop);$tell=$true;L 'transparency effects turned off'}
}catch{L "transparency effects not changed $($_.Exception.Message)"}
# Omarchy's theme (theme.txt, written by the launcher with omarchy-theme-color): light or dark apps, title bars in the
# theme's background colour (Windows picks the text colour), selections in its accent colour. Only values that differ
# are written; read again when the launcher writes a new one (theme changed in Omarchy).
$ts=@{t=$null}
function W($k,$n,$v){try{if(-not (Test-Path -LiteralPath $k)){[void](New-Item -Path $k -Force)}
 if((Get-ItemProperty -LiteralPath $k -Name $n -ErrorAction SilentlyContinue).$n -ne $v){[void](New-ItemProperty -LiteralPath $k -Name $n -PropertyType DWord -Value $v -Force -ErrorAction Stop);return 1}}catch{};return 0}
function B($h){[Convert]::ToInt32('FF'+$h.Substring(4,2)+$h.Substring(2,2)+$h.Substring(0,2),16)}
function TH{$f="$q\theme.txt";$i=Get-Item -LiteralPath $f -ErrorAction SilentlyContinue
 if(-not $i -or $i.LastWriteTimeUtc -eq $ts.t){return 0};$ts.t=$i.LastWriteTimeUtc;$t=@{}
 try{foreach($l in [IO.File]::ReadAllLines($f)){if($l -match '^(mode|accent|background)=(light|dark|[0-9a-fA-F]{6})$'){$t[$matches[1]]=$matches[2]}}}catch{}
 if($t.Count -ne 3 -or $t.mode -notmatch '^(light|dark)$' -or $t.accent -notmatch '^[0-9a-fA-F]{6}$' -or $t.background -notmatch '^[0-9a-fA-F]{6}$'){L 'theme ignored';return 0}
 $lt=[int]($t.mode -eq 'light');$d='HKCU:\Software\Microsoft\Windows\DWM';$a='HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Accent'
 $c=(W $th 'AppsUseLightTheme' $lt)+(W $th 'SystemUsesLightTheme' $lt)+(W $d 'ColorPrevalence' 1)+(W $d 'AccentColor' (B $t.background))
 $c+=(W $d 'AccentColorInactive' (B $t.background))+(W $a 'AccentColorMenu' (B $t.accent))
 L "theme $($t.mode): $c settings changed";return $c}
if((TH) -gt 0){$tell=$true}
while($true){
 A
 # A new connection to this session (Windows does not start the program again on reconnection): hand over to the
 # starter it brought, keeping the session and its apps.
 $n=I;if($n -and $n -ne $cid){L 'new connection: restarting the starter';$mx.Dispose();. ([ScriptBlock]::Create([IO.File]::ReadAllText("$q\agent.ps1")));return}
 Get-ChildItem -LiteralPath $q -Filter *.req -ErrorAction SilentlyContinue|Sort-Object Name|ForEach-Object{
  $p='';try{$p=[IO.File]::ReadAllText($_.FullName).Trim()}catch{}
  Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
  # "program" or "program<TAB>file": the file is in the Omarchy home shared as \\tsclient\home (never logged)
  $a='';if($p.Contains("`t")){$a=$p.Substring($p.IndexOf("`t")+1);$p=$p.Substring(0,$p.IndexOf("`t"))}
  if($p -eq '#scan'){S;$scanned=$true;$start=Get-Date}
  elseif($p -match '^[A-Za-z]:\\[^"<>|*?\x00-\x1f]+\.[Ee][Xx][Ee]$' -and $p -notmatch '\.\.'){
   if($a -eq ''){try{Start-Process -FilePath $p;L "run $p"}catch{L "fail $p $($_.Exception.Message)"}}
   elseif($a -match '^\\\\tsclient\\home\\[^"\x00-\x1f]+$' -and $a -notmatch '\\\.\.(\\|$)'){
    # a PowerShell script runs with -File (execution policy applies) in a window that stays open
    $r=@('"'+$a+'"');if([IO.Path]::GetFileName($p) -ieq 'powershell.exe'){$r=@('-NoExit','-File','"'+$a+'"')}
    try{Start-Process -FilePath $p -ArgumentList $r;L "run $p with a file"}catch{L "fail $p $($_.Exception.Message)"}}
   else{L 'refused file'}}
  else{L 'refused request'}}
 if((TH) -gt 0){$tell=$true}
 # Tell the running programs (WM_SETTINGCHANGE to every window), after the first requests: compiling takes seconds. A type
 # of its own, because OE.W may already be loaded by the starter of an earlier connection.
 if($tell){$tell=$false;try{Add-Type -Namespace OE -Name T -MemberDefinition '[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, UIntPtr w, string l, uint f, uint t, out UIntPtr r);'
  $r=[UIntPtr]::Zero;[void][OE.T]::SendMessageTimeout([IntPtr]0xffff,0x1A,[UIntPtr]::Zero,'ImmersiveColorSet',2,500,[ref]$r)}catch{}}
 $w=@(Get-Process -ErrorAction SilentlyContinue|Where-Object{$_.SessionId -eq $me.SessionId -and $_.Id -ne $me.Id -and $_.MainWindowHandle -ne 0})
 if($z -eq $null){try{Add-Type -Namespace OE -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c); [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r); [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i); public struct RECT { public int L; public int T; public int R; public int B; } [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int cx, int cy, uint f); [DllImport("user32.dll")] static extern bool EnumWindows(EP cb, IntPtr l); [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h); [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n); [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int a, out RECT r, int n); public static int[] Border(IntPtr h) { RECT w, f; if (!GetWindowRect(h, out w) || DwmGetWindowAttribute(h, 9, out f, 16) != 0) return new int[] { 0, 0 }; return new int[] { f.L - w.L, f.T - w.T }; } public delegate bool EP(IntPtr h, IntPtr l); public static System.Collections.Generic.Dictionary<string, IntPtr> Titled() { var d = new System.Collections.Generic.Dictionary<string, IntPtr>(); var dup = new System.Collections.Generic.HashSet<string>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h)) return true; var b = new System.Text.StringBuilder(1024); if (GetWindowText(h, b, 1024) <= 0) return true; string t = b.ToString(); if (d.ContainsKey(t)) dup.Add(t); else d[t] = h; return true; }, IntPtr.Zero); foreach (var t in dup) d.Remove(t); return d; } [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); public static System.Collections.Generic.Dictionary<string, int> Owners() { var o = new System.Collections.Generic.Dictionary<string, int>(); foreach (var e in Titled()) { uint p; GetWindowThreadProcessId(e.Value, out p); o[e.Key] = (int)p; } return o; }';$z=$true;L "desktop $([OE.W]::GetSystemMetrics(78))x$([OE.W]::GetSystemMetrics(79))"}catch{$z=$false;L 'no window restore'}}
 if($z){foreach($x in $w){try{$h="$($x.MainWindowHandle)";if(-not $known.ContainsKey($h)){$known[$h]=1;$r=New-Object OE.W+RECT;[void][OE.W]::GetWindowRect($x.MainWindowHandle,[ref]$r);L "window $($x.ProcessName) at $($r.L),$($r.T) size $($r.R-$r.L)x$($r.B-$r.T)"}}catch{}
  try{if([OE.W]::IsZoomed($x.MainWindowHandle)){[void][OE.W]::ShowWindow($x.MainWindowHandle,9);$last.Remove("$($x.MainWindowHandle)");$r=New-Object OE.W+RECT;[void][OE.W]::GetWindowRect($x.MainWindowHandle,[ref]$r);L "restored $($x.ProcessName) to $($r.L),$($r.T) size $($r.R-$r.L)x$($r.B-$r.T)"}}catch{}}}
 if($z){G;O}
 # The list of programs is refreshed by itself once per connection (the Control Center shows the last one)
 if(-not $scanned -and ((Get-Date)-$t1).TotalSeconds -ge 20){$scanned=$true;S}
 if($w.Count -gt 0){$seen=$true;$idle=0}else{$idle++}
 if(($seen -and $idle -ge 240) -or (-not $seen -and ((Get-Date)-$start).TotalSeconds -ge 180)){
  L "end seen=$seen"
  try{Remove-Item -LiteralPath "$q\agent.alive" -Force;[IO.File]::WriteAllText("$q\agent.ended",'1')}catch{}
  logoff;break}
 Start-Sleep -Milliseconds 500}
