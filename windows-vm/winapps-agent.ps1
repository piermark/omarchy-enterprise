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
# geometry.txt (x, y, width, height, RemoteApp window id, title of each app window, desktop coordinates); each window
# is moved to that rectangle, once per change. The window id is the Windows window handle (FreeRDP's RAIL:<id>), used
# when that window still has the same title: windows without a title or with the same title as another are placed too.
# Otherwise the one window with that title. Titles are never logged.
function G{
 $g=@();try{$g=[IO.File]::ReadAllLines("$q\geometry.txt",[Text.Encoding]::UTF8)}catch{return}
 $e=@();$cnt=@{};foreach($l in $g){$f=$l -split "`t",6;if($f.Count -eq 6){$e+=,$f;$cnt[$f[5]]=1+[int]$cnt[$f[5]]}}
 $have=[OE.W8]::Titled();$n=0
 foreach($f in $e){$k=$f[5];$h=[IntPtr]::Zero
  if($f[4] -match '^[0-9A-Fa-f]{1,16}$'){$c=[IntPtr][Convert]::ToInt64($f[4],16)
   if([OE.W8]::Shown($c)){$t=[OE.W8]::Text($c);if($t -eq $k -or ($k.Length -ge 100 -and $t.StartsWith($k,[StringComparison]::Ordinal))){$h=$c}}}
  if($h -eq [IntPtr]::Zero){if(-not $k -or $cnt[$k] -ne 1){continue}
   # Long titles (Edge: page title + profile + browser) reach Omarchy cut by RemoteApp: the one Windows title that
   # starts with the cut title is the same window
   if($have.ContainsKey($k)){$h=$have[$k]}elseif($k.Length -ge 100){$p=@($have.Keys|?{$_.StartsWith($k,[StringComparison]::Ordinal)});if($p.Count -eq 1){$h=$have[$p[0]]}}
   if($h -eq [IntPtr]::Zero){continue}}
  # Menus, tooltips and other popups (no title bar, no sizing border, or tool windows) keep the size and place Windows
  # gives them: made as large as the floating window Omarchy gave them, Edge's transparent popups became large black boxes
  if([OE.W8]::Popup($h,$tries)){continue}
  $n++;$tg="$($f[0]),$($f[1]) $($f[2])x$($f[3])"
  if($last["$h"] -ne $tg){$last["$h"]=$tg;if([OE.W8]::IsZoomed($h)){[void][OE.W8]::ShowWindow($h,9)}
   # Omarchy shows the visible frame: the invisible Windows 10/11 border is added back (else a floating window
   # moved 7 pixels at each round)
   # A window that cannot be resized in Windows (fixed.txt) is only moved: made larger it kept its content in a corner
   $b=[OE.W8]::Border($h);$v=$false;$sf=0x14;if($fseen.TryGetValue($h,[ref]$v) -and $v){$sf=0x15}
   # A tile smaller than the app's minimum size cut the app: it gets its minimum and fixed.txt (min) asks Omarchy to float it at
   # that size (once); a later rectangle that fits drops the request
   $fw=[int]$f[2];$fh=[int]$f[3];$mn=[OE.W8]::Min($h);$mw=$mn[0]-$b[0]-$b[2];$mh=$mn[1]-$b[1]-$b[3]
   if($sf -eq 0x14 -and $mn[0] -gt 0 -and ($fw -lt $mw-4 -or $fh -lt $mh-4)){$fw=[Math]::Max($fw,$mw);$fh=[Math]::Max($fh,$mh);$minw[[long]$h]="$fw`t$fh";L "window smaller than its minimum, asked to float at ${fw}x$fh"}else{[void]$minw.Remove([long]$h)}
   [void][OE.W8]::SetWindowPos($h,[IntPtr]::Zero,[int]$f[0]-$b[0],[int]$f[1]-$b[1],$fw+$b[0]+$b[2],$fh+$b[1]+$b[3],$sf);$r=New-Object OE.W8+RECT;[void][OE.W8]::GetWindowRect($h,[ref]$r)
   L "placed a window at $tg (border $($b -join ','); Windows now $($r.L),$($r.T) $($r.R-$r.L)x$($r.B-$r.T))"}}
 $m="$($e.Count)/$n";if($m -ne $script:gm){$script:gm=$m;L "geometry: $($e.Count) Omarchy windows, $n matched"}
}
# Which program owns each window title: the launcher gives each app window its own window class in Omarchy
# (oe-winapp-<app>) from it. Only titles with one window, as for geometry; written when it changes.
function O{
 try{$o=[OE.W8]::Owners()}catch{return}
 $t=New-Object Text.StringBuilder;$px=@{}
 foreach($k in $o.Keys){$i=$o[$k];if(-not $px.ContainsKey($i)){$x='';try{$x=(Get-Process -Id $i -ErrorAction Stop).Path}catch{};$px[$i]=$x}
  if($px[$i]){[void]$t.Append($k.Replace("`t",' ')+"`t"+$px[$i]+"`n")}}
 $v=$t.ToString();if($v -ne $script:ow){$script:ow=$v;try{[IO.File]::WriteAllText("$q\owners.tmp",$v,(New-Object Text.UTF8Encoding $false));Move-Item -LiteralPath "$q\owners.tmp" -Destination "$q\owners.txt" -Force}catch{}}
}
$fresh=$false;$mx=New-Object Threading.Mutex($false,'Local\OmarchyEnterpriseWinApps',[ref]$fresh)
if(-not $fresh){L 'previous apps session still open: logging off';try{[IO.File]::WriteAllText("$q\agent.stale",'1');Remove-Item -LiteralPath "$q\agent.alive" -Force -ErrorAction SilentlyContinue;[IO.File]::WriteAllText("$q\agent.ended",'1')}catch{};logoff;return}
function I{try{[IO.File]::ReadAllText("$q\connection.id").Trim()}catch{''}}
$cid=I
L 'start';$scanned=$false;$t1=Get-Date;$ow=$null;$known=@{};$last=@{};$gm=$null;$z=$null;$tries=New-Object 'System.Collections.Generic.Dictionary[IntPtr,int]';$fseen=New-Object 'System.Collections.Generic.Dictionary[IntPtr,bool]';$minw=@{};$fxs=@();$helpers=New-Object 'System.Collections.Generic.HashSet[string]';foreach($n in 'rdpinit','shellappruntime','textinputhost','shellexperiencehost','startmenuexperiencehost','searchhost','searchapp','ctfmon','lockapp'){[void]$helpers.Add($n)};$frames=$true;try{if([IO.File]::ReadAllText("$q\titlebars.txt").Trim() -eq 'windows'){$frames=$false}}catch{};$me=[Diagnostics.Process]::GetCurrentProcess();$seen=$false;$idle=0;$start=Get-Date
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
# Edge and Chrome draw with the GPU (DirectComposition): in a RemoteApp window their picture stayed where the window was
# before Omarchy moved or resized it (part black, part cut off, clicks in the wrong place). The VM has no real GPU, so
# their hardware acceleration is turned off in the browser's own setting (Local State, while it is not running) and each
# start from here passes --disable-gpu.
$cr=@{msedge="$env:LOCALAPPDATA\Microsoft\Edge\User Data\Local State";chrome="$env:LOCALAPPDATA\Google\Chrome\User Data\Local State"}
# With a real GPU given to the VM (gpu.txt from the launcher) nothing is turned off.
$hw=Test-Path -LiteralPath "$q\gpu.txt";if($hw){L 'GPU in the VM: browsers keep their hardware acceleration'}
function NG{if($hw){return};foreach($k in $cr.Keys){$f=$cr[$k];if(-not (Test-Path -LiteralPath $f) -or (Get-Process -Name $k -ErrorAction SilentlyContinue)){continue}
 try{$j=[IO.File]::ReadAllText($f);$o=$j
  if($j -match '"hardware_acceleration_mode"\s*:\s*\{\s*"enabled"\s*:\s*true'){$j=$j -replace '("hardware_acceleration_mode"\s*:\s*\{\s*"enabled"\s*:\s*)true','${1}false'}
  elseif($j -notmatch '"hardware_acceleration_mode"' -and $j.StartsWith('{')){$j='{"hardware_acceleration_mode":{"enabled":false},'+$j.Substring(1)}
  if($j -ne $o){[IO.File]::WriteAllText($f,$j,(New-Object Text.UTF8Encoding $false));L "$k hardware acceleration turned off"}}catch{L "$k hardware acceleration not changed"}}}
NG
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
   $gx=@();if(-not $hw -and [IO.Path]::GetFileNameWithoutExtension($p) -in @('msedge','chrome')){NG;$gx=@('--disable-gpu','--disable-gpu-compositing')}
   if($a -eq ''){try{if($gx){Start-Process -FilePath $p -ArgumentList $gx}else{Start-Process -FilePath $p};L "run $p"}catch{L "fail $p $($_.Exception.Message)"}}
   elseif($a -match '^\\\\tsclient\\home\\[^"\x00-\x1f]+$' -and $a -notmatch '\\\.\.(\\|$)'){
    # a PowerShell script runs with -File (execution policy applies) in a window that stays open
    $r=@($gx)+@('"'+$a+'"');if([IO.Path]::GetFileName($p) -ieq 'powershell.exe'){$r=@('-NoExit','-File','"'+$a+'"')}
    try{Start-Process -FilePath $p -ArgumentList $r;L "run $p with a file"}catch{L "fail $p $($_.Exception.Message)"}}
   else{L 'refused file'}}
  else{L 'refused request'}}
 if((TH) -gt 0){$tell=$true}
 # Tell the running programs (WM_SETTINGCHANGE to every window), after the first requests: compiling takes seconds. A type
 # of its own, because OE.W may already be loaded by the starter of an earlier connection.
 if($tell){$tell=$false;try{Add-Type -Namespace OE -Name T -MemberDefinition '[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, UIntPtr w, string l, uint f, uint t, out UIntPtr r);'
  $r=[UIntPtr]::Zero;[void][OE.T]::SendMessageTimeout([IntPtr]0xffff,0x1A,[UIntPtr]::Zero,'ImmersiveColorSet',2,500,[ref]$r)}catch{}}
 $w=@(Get-Process -ErrorAction SilentlyContinue|Where-Object{$_.SessionId -eq $me.SessionId -and $_.Id -ne $me.Id -and $_.MainWindowHandle -ne 0})
 # OE.W8: a new name whenever the methods change (a type loaded by the starter of an earlier connection cannot be redefined)
 if($z -eq $null){try{Add-Type -Namespace OE -Name W8 -MemberDefinition '[DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c); [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r); [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i); public struct RECT { public int L; public int T; public int R; public int B; } [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int cx, int cy, uint f); [DllImport("user32.dll")] static extern bool EnumWindows(EP cb, IntPtr l); [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h); [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int n); [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int a, out RECT r, int n); public static int[] Border(IntPtr h) { RECT w, f; if (!GetWindowRect(h, out w) || DwmGetWindowAttribute(h, 9, out f, 16) != 0) return new int[] { 0, 0, 0, 0 }; return new int[] { f.L - w.L, f.T - w.T, w.R - f.R, w.B - f.B }; } public delegate bool EP(IntPtr h, IntPtr l); public static System.Collections.Generic.Dictionary<string, IntPtr> Titled() { var d = new System.Collections.Generic.Dictionary<string, IntPtr>(); var dup = new System.Collections.Generic.HashSet<string>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h)) return true; var b = new System.Text.StringBuilder(1024); if (GetWindowText(h, b, 1024) <= 0) return true; string t = b.ToString(); if (d.ContainsKey(t)) dup.Add(t); else d[t] = h; return true; }, IntPtr.Zero); foreach (var t in dup) d.Remove(t); return d; } [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); [DllImport("user32.dll")] static extern IntPtr MonitorFromRect(ref RECT r, uint f); [StructLayout(LayoutKind.Sequential)] public struct MI { public int S; public RECT M; public RECT W; public uint F; } [DllImport("user32.dll")] static extern bool GetMonitorInfo(IntPtr m, ref MI i); [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i); public static int Inside(System.Collections.Generic.HashSet<IntPtr> skip, uint pid) { int n = 0; EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h) || skip.Contains(h) || IsZoomed(h)) return true; uint p; GetWindowThreadProcessId(h, out p); if (p == pid) return true; if ((GetWindowLong(h, -20) & 0x80) != 0) return true; RECT r; if (!GetWindowRect(h, out r)) return true; int w = r.R - r.L, t = r.B - r.T; if (w < 40 || t < 30) return true; IntPtr m = MonitorFromRect(ref r, 2); MI i = new MI(); i.S = 40; if (!GetMonitorInfo(m, ref i)) return true; RECT a = i.W; if (w > a.R - a.L || t > a.B - a.T) return true; int x = Math.Min(Math.Max(r.L, a.L), a.R - w), y = Math.Min(Math.Max(r.T, a.T), a.B - t); if (x != r.L || y != r.T) { SetWindowPos(h, IntPtr.Zero, x, y, 0, 0, 0x15); n++; } return true; }, IntPtr.Zero); return n; } public static System.Collections.Generic.Dictionary<string, int> Owners() { var o = new System.Collections.Generic.Dictionary<string, int>(); foreach (var e in Titled()) { uint p; GetWindowThreadProcessId(e.Value, out p); o[e.Key] = (int)p; } return o; } [DllImport("user32.dll")] static extern bool IsWindow(IntPtr h); [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h); public static bool Shown(IntPtr h) { return IsWindow(h) && IsWindowVisible(h) && (GetWindowLong(h, -16) & 0x40000000) == 0; } public static string Text(IntPtr h) { var b = new System.Text.StringBuilder(1024); GetWindowText(h, b, 1024); return b.ToString(); } [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v); public struct PT { public int X; public int Y; } [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h, ref PT p); public struct MMI { public PT R; public PT MaxS; public PT MaxP; public PT MinT; public PT MaxT; } [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW")] static extern IntPtr SendMinMax(IntPtr h, uint m, IntPtr w, ref MMI l, uint f, uint t, out IntPtr r); public static int[] Min(IntPtr h) { MMI m = new MMI(); IntPtr r; if (SendMinMax(h, 0x24, IntPtr.Zero, ref m, 2, 200, out r) == IntPtr.Zero || m.MinT.X <= 0 || m.MinT.Y <= 0 || m.MinT.X > 16384 || m.MinT.Y > 16384) return new int[] { 0, 0 }; return new int[] { m.MinT.X, m.MinT.Y }; } public static System.Collections.Generic.List<string> Helpers(uint pid, System.Collections.Generic.HashSet<string> names) { var o = new System.Collections.Generic.List<string>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h)) return true; uint p; GetWindowThreadProcessId(h, out p); if (p == pid || (GetWindowLong(h, -16) & 0x40000000) != 0) return true; RECT r; bool hide = GetWindowRect(h, out r) && (r.R - r.L <= 1 || r.B - r.T <= 1); if (!hide) { try { hide = names.Contains(System.Diagnostics.Process.GetProcessById((int)p).ProcessName.ToLowerInvariant()); } catch { } } if (hide) o.Add(((long)h).ToString("X8") + "\t0\t0\thidden"); return true; }, IntPtr.Zero); return o; } public static System.Collections.Generic.List<string> Fixed(uint pid, System.Collections.Generic.Dictionary<IntPtr, bool> seen) { var o = new System.Collections.Generic.List<string>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h) || IsIconic(h)) return true; uint p; GetWindowThreadProcessId(h, out p); if (p == pid) return true; int s = GetWindowLong(h, -16), x = GetWindowLong(h, -20); if ((s & 0x40000000) != 0 || (x & 0x80) != 0) return true; bool f; if (!seen.TryGetValue(h, out f)) { f = (s & 0x00C00000) == 0x00C00000 && (s & 0x00040000) == 0; seen[h] = f; } if (!f) return true; RECT r; if (DwmGetWindowAttribute(h, 9, out r, 16) != 0 && !GetWindowRect(h, out r)) return true; o.Add(((long)h).ToString("X8") + "\t" + (r.R - r.L) + "\t" + (r.B - r.T) + "\tfixed"); return true; }, IntPtr.Zero); return o; } public static System.Collections.Generic.List<IntPtr> Frames(uint pid, System.Collections.Generic.Dictionary<IntPtr, int> tries) { var o = new System.Collections.Generic.List<IntPtr>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h) || IsIconic(h)) return true; uint p; GetWindowThreadProcessId(h, out p); if (p == pid) return true; int s = GetWindowLong(h, -16), x = GetWindowLong(h, -20); if ((s & 0x00C00000) != 0x00C00000 || (s & 0x40000000) != 0 || (x & 0x80) != 0) return true; int n; tries.TryGetValue(h, out n); if (n >= 3) return true; RECT f; if (DwmGetWindowAttribute(h, 9, out f, 16) != 0 && !GetWindowRect(h, out f)) return true; PT c = new PT(); if (!ClientToScreen(h, ref c) || c.Y - f.T < 16) return true; SetWindowLong(h, -16, s & ~0x00C40000); SetWindowPos(h, IntPtr.Zero, 0, 0, 0, 0, 0x37); tries[h] = n + 1; o.Add(h); return true; }, IntPtr.Zero); return o; } [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int n); [DllImport("user32.dll")] static extern bool SystemParametersInfo(uint a, uint p, ref int v, uint f); [DllImport("user32.dll", EntryPoint = "SystemParametersInfo")] static extern bool SetParameter(uint a, uint p, IntPtr v, uint f); public static int Effects() { uint[] get = { 0x1024, 0x1012, 0x1002, 0x1016, 0x1018, 0x1014, 0x1004 }; int n = 0; foreach (uint g in get) { int v = 0; if (SystemParametersInfo(g, 0, ref v, 0) && v != 0 && SetParameter(g + 1, 0, IntPtr.Zero, 3)) n++; } return n; } public static bool Shadow(IntPtr h) { var b = new System.Text.StringBuilder(64); GetClassName(h, b, 64); return b.ToString() == "SysShadow"; } [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextLength(IntPtr h); public static bool Popup(IntPtr h, System.Collections.Generic.Dictionary<IntPtr, int> tries) { int s = GetWindowLong(h, -16), x = GetWindowLong(h, -20); if ((x & 0x80) != 0 || (x & 0x08000000) != 0) return true; if (GetWindowTextLength(h) == 0 && !tries.ContainsKey(h)) return true; return (s & unchecked((int)0x80000000)) != 0 && (s & 0x00C00000) != 0x00C00000 && (s & 0x00040000) == 0 && !tries.ContainsKey(h); } public static System.Collections.Generic.List<string> Popups(uint pid, System.Collections.Generic.Dictionary<IntPtr, int> tries, System.Collections.Generic.HashSet<string> names) { var o = new System.Collections.Generic.List<string>(); EnumWindows(delegate (IntPtr h, IntPtr l) { if (!IsWindowVisible(h) || IsIconic(h)) return true; if (Shadow(h)) { o.Add(((long)h).ToString("X8") + "\t0\t0\thidden"); return true; } uint p; GetWindowThreadProcessId(h, out p); if (p == pid || (GetWindowLong(h, -16) & 0x40000000) != 0 || !Popup(h, tries)) return true; RECT r; if (!GetWindowRect(h, out r) || r.R - r.L <= 1 || r.B - r.T <= 1) return true; try { if (names.Contains(System.Diagnostics.Process.GetProcessById((int)p).ProcessName.ToLowerInvariant())) return true; } catch { } o.Add(((long)h).ToString("X8") + "\t" + (r.R - r.L) + "\t" + (r.B - r.T) + "\tpopup\t" + r.L + "\t" + r.T); return true; }, IntPtr.Zero); return o; }';$z=$true;L "desktop $([OE.W8]::GetSystemMetrics(78))x$([OE.W8]::GetSystemMetrics(79))"
  # Shadows under menus and tooltips (separate SysShadow windows) and their fade/slide animations reached Omarchy as black
  # translucent boxes over Edge and the other apps: turned off for this account, as transparency was
  try{$c=[OE.W8]::Effects();if($c -gt 0){L "window shadows and menu/tooltip animations turned off: $c settings"}else{L 'window shadows already off'}}catch{}}catch{$z=$false;L 'no window restore'}}
 if($z){foreach($x in $w){try{$h="$($x.MainWindowHandle)";if(-not $known.ContainsKey($h)){$known[$h]=1;$r=New-Object OE.W8+RECT;[void][OE.W8]::GetWindowRect($x.MainWindowHandle,[ref]$r);L "window $($x.ProcessName) at $($r.L),$($r.T) size $($r.R-$r.L)x$($r.B-$r.T)"}}catch{}
  try{if([OE.W8]::IsZoomed($x.MainWindowHandle)){[void][OE.W8]::ShowWindow($x.MainWindowHandle,9);$last.Remove("$($x.MainWindowHandle)");$r=New-Object OE.W8+RECT;[void][OE.W8]::GetWindowRect($x.MainWindowHandle,[ref]$r);L "restored $($x.ProcessName) to $($r.L),$($r.T) size $($r.R-$r.L)x$($r.B-$r.T)"}}catch{}}}
 # Windows' own title bar (and its frame) is taken off the app windows that have a standard one: Omarchy gives them
 # its own (floating windows) or none (tiled), as for Linux apps. Programs that draw their own title bar in the window
 # (Edge, Chrome, Office, the new Notepad...) and tool windows are left as they are; a program that puts it back is
 # left alone after 3 times. Off with APP_TITLE_BARS=windows (titlebars.txt).
 # Windows that cannot be resized (a title bar but no sizing border: dialogs such as PuTTY's configuration), seen
 # before their title bar is taken off: fixed.txt (window id, visible width and height) tells the launcher to keep
 # them floating at that size in Omarchy, as Linux fixed-size dialogs
 if($z){try{$fxs=@([OE.W8]::Fixed([uint32]$me.Id,$fseen))}catch{$fxs=@()}}
 if($z -and $frames){try{$c=@([OE.W8]::Frames([uint32]$me.Id,$tries));foreach($h in $c){$last.Remove("$h")};if($c.Count -gt 0){L "Windows title bar removed from $($c.Count) window(s)"}}catch{}}
 if($z){G;O
  # A dialog, menu or popup partly outside every monitor (opened at a position Windows remembers, or beside a window that
  # Omarchy moved) is moved fully inside the nearest monitor. The windows Omarchy places (geometry), maximized, tool
  # windows and windows larger than the monitor are left alone.
  try{$sk=New-Object 'System.Collections.Generic.HashSet[IntPtr]';foreach($k in $last.Keys){[void]$sk.Add([IntPtr][long]$k)}
   $c=[OE.W8]::Inside($sk,[uint32]$me.Id);if($c -gt 0){L "moved $c window(s) inside a monitor"}}catch{}}
 # fixed.txt for the launcher: window id, visible width and height, and what Omarchy does with it: fixed (cannot be
 # resized: always floating at that size), min (smaller than its minimum: floated at that size once), hidden (helper
 # windows of Windows - input, shell, start menu, rdpinit - or of no size: an empty tile or a grey layer in Omarchy,
 # moved to a hidden workspace). Written when it changes.
 if($z){try{$fx=@($fxs)+@($minw.Keys|%{('{0:X8}' -f $_)+"`t"+$minw[$_]+"`tmin"})+@([OE.W8]::Helpers([uint32]$me.Id,$helpers))+@([OE.W8]::Popups([uint32]$me.Id,$tries,$helpers))
  $fx=($fx -join "`n");if($fx -ne $script:fxl){$script:fxl=$fx;[IO.File]::WriteAllText("$q\fixed.txt",$fx+"`n");L "windows kept floating or hidden: $(@($fx -split "`n"|?{$_}).Count)"}}catch{}}
 # The list of programs is refreshed by itself once per connection (the Control Center shows the last one)
 if(-not $scanned -and ((Get-Date)-$t1).TotalSeconds -ge 20){$scanned=$true;S}
 if($w.Count -gt 0){$seen=$true;$idle=0}else{$idle++}
 if(($seen -and $idle -ge 240) -or (-not $seen -and ((Get-Date)-$start).TotalSeconds -ge 180)){
  L "end seen=$seen"
  try{Remove-Item -LiteralPath "$q\agent.alive" -Force;[IO.File]::WriteAllText("$q\agent.ended",'1')}catch{}
  logoff;break}
 Start-Sleep -Milliseconds 500}
