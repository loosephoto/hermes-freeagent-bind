' Hermes Agent - hermes-freeagent-bind resident MCP server over HTTP (StreamableHTTP)
' Serves the hermes-freeagent-bind MCP server on 127.0.0.1:8791 so every Hermes process
' (gateway, interactive sessions, KANBAN workers) shares ONE server process.
' Skips when the server is already running, so a second logon or a watchdog tick
' never duplicates it. A process that exists but does not answer /healthz on two
' ticks in a row is terminated through WMI and restarted.
'
' NO CONSOLE PROCESS IS EVER SPAWNED HERE (Windows 11 hands cmd consoles to Windows
' Terminal and flashes a black window): liveness = WMI Win32_Process, responsiveness =
' WinHttp GET with "Connection: close", logs = FileSystemObject append, server =
' pythonw.exe (GUI subsystem).
' ASCII only: Windows Script Host reads a .vbs without a UTF-16 BOM as ANSI.
Option Explicit
Dim sh, fso, hermesHome, repo, logDir, logFile, watchLog, running, py, pyw, bestName, bestKey, tools, f
Dim lf, ts, svc, procs, p, cl, nm, hit, key, wmiOk, probeUrl, strikeFile, strikes, killed
Dim runner, lockFile, lockHandle, marker

Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

hermesHome = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\hermes"
repo = "@@REPO@@"
logDir = hermesHome & "\logs"
logFile = logDir & "\freeagent-autostart.log"
watchLog = logDir & "\freeagent-watchdog.log"
probeUrl = "http://127.0.0.1:8791/healthz"
strikeFile = fso.GetParentFolderName(WScript.ScriptFullName) & "\unresponsive-8791.count"
lockFile = fso.GetParentFolderName(WScript.ScriptFullName) & "\worker-8791.lock"
runner = repo & "\scripts\windows\run_server.pyw"
marker = "hermes-freeagent-bind-resident-8791"
ts = Now

If Not fso.FileExists(repo & "\src\freeagent\__main__.py") Then WScript.Quit 0
If Not fso.FileExists(runner) Then WScript.Quit 0
If Not fso.FolderExists(logDir) Then fso.CreateFolder(logDir)

' Serialize concurrent Startup + Watchdog ticks so logon never double-spawns.
On Error Resume Next
Set lockHandle = fso.OpenTextFile(lockFile, 2, True)
If Err.Number <> 0 Then
  Err.Clear
  WScript.Quit 0
End If
On Error GoTo 0

' Liveness: WMI on the server's own command line. Pure COM - no child process.
' Each value is assigned before it is tested: under "On Error Resume Next" a failing
' If-condition runs the If-body (measured), which would mark a dead server as running.
running = False
wmiOk = False
On Error Resume Next
Set svc = GetObject("winmgmts:\\.\root\cimv2")
If Err.Number = 0 And IsObject(svc) Then
  Set procs = svc.ExecQuery("SELECT ProcessId, Name, CommandLine FROM Win32_Process")
  If Err.Number = 0 And IsObject(procs) Then
    wmiOk = True
    For Each p In procs
      nm = ""
      cl = Null
      nm = p.Name
      cl = p.CommandLine
      hit = False
      If Not IsNull(cl) Then hit = IsServer(nm, cl)
      If hit = True Then running = True
    Next
  End If
  Err.Clear
End If
On Error GoTo 0

If Not wmiOk Then
  ' WMI unavailable -> the port itself is the only evidence (still no console window).
  If ProbePort(probeUrl) = 1 Then WScript.Quit 0
ElseIf running Then
  ' The process exists. Make sure it also answers; a hung server is otherwise never
  ' restarted, because the liveness check above only looks at the process list.
  If ProbePort(probeUrl) <> 0 Then
    ClearStrikes strikeFile
    WScript.Quit 0
  End If
  strikes = ReadStrikes(strikeFile) + 1
  If strikes < 2 Then
    WriteStrikes strikeFile, strikes
    AppendLog watchLog, "server process is alive but " & probeUrl & " did not answer (" & strikes & "/2); it is restarted if the next tick fails too"
    WScript.Quit 0
  End If
  killed = KillServers()
  AppendLog watchLog, probeUrl & " did not answer on 2 ticks in a row; terminated " & killed & " process(es)"
  ' Nothing was terminated (WMI failed, or only a legacy-shaped process exists): do not
  ' start a second server. The strike count is kept, so the next tick tries again.
  If killed = 0 Then WScript.Quit 0
  ClearStrikes strikeFile
  WScript.Sleep 2000
End If

' The bundled python lives in a folder whose name changes per install (version plus
' build number), so enumerate the tools folder instead of hardcoding a path.
py = ""
pyw = ""
bestName = ""
bestKey = ""
tools = hermesHome & "\tools"
If fso.FolderExists(tools) Then
  For Each f In fso.GetFolder(tools).SubFolders
    If Left(f.Name, 7) = "python-" Then
      ' Pick the NEWEST usable python-* folder by VERSION ORDER (NatKey), skipping
      ' folders that lost their standard library.
      If fso.FileExists(f.Path & "\python.exe") And HasStdlib(f) Then
        key = NatKey(f.Name)
        If StrComp(key, bestKey, vbBinaryCompare) > 0 Then
          bestKey = key
          bestName = f.Name
          py = f.Path & "\python.exe"
          pyw = ""
          If fso.FileExists(f.Path & "\pythonw.exe") Then pyw = f.Path & "\pythonw.exe"
        End If
      End If
    End If
  Next
End If
If py = "" Then
  AppendLog watchLog, "no usable python-* folder under " & tools & "; the server was not started"
  WScript.Quit 0
End If

' A strike left by an earlier server must not count against the one started now.
ClearStrikes strikeFile

' Log the start with a plain file append ("cmd /c echo" would spawn a console too).
On Error Resume Next
Set lf = fso.OpenTextFile(logFile, 8, True)
lf.WriteLine "[" & ts & "] starting hermes-freeagent-bind http with " & py
lf.Close
On Error GoTo 0

' Launch console-free through run_server.pyw (even on python.exe fallback so env/logs apply).
sh.CurrentDirectory = repo
If pyw = "" Then pyw = py
sh.Run """" & pyw & """ """ & runner & """ " & marker, 0, False
WScript.Sleep 500

' --- helpers ---------------------------------------------------------------

' True for the resident server only. The marker token keeps a shell whose own command
' line merely mentions the script name (a search, an editor) from counting as the server.
Function IsServer(name, cmdLine)
  Dim norm
  IsServer = False
  If LCase(Left(name, 6)) <> "python" Then Exit Function
  norm = " " & Replace(cmdLine, Chr(34), " ") & " "
  If InStr(cmdLine, "run_server.pyw") > 0 And InStr(norm, " " & marker & " ") > 0 Then IsServer = True
End Function

Function KillServers()
  Dim q, x, c, n, count, hit
  count = 0
  On Error Resume Next
  Set q = svc.ExecQuery("SELECT ProcessId, Name, CommandLine FROM Win32_Process")
  For Each x In q
    n = ""
    c = Null
    n = x.Name
    c = x.CommandLine
    hit = False
    If Not IsNull(c) Then hit = IsServer(n, c)
    If hit = True Then
      AppendLog watchLog, "terminating unresponsive server pid=" & x.ProcessId
      x.Terminate
      count = count + 1
    End If
  Next
  Err.Clear
  KillServers = count
End Function

' Natural-order key: every digit run is zero-padded, so "3.14.10" sorts above "3.14.9".
Function NatKey(s)
  Dim i, ch, num, out
  out = ""
  num = ""
  For i = 1 To Len(s)
    ch = Mid(s, i, 1)
    If ch >= "0" And ch <= "9" Then
      num = num & ch
    Else
      If num <> "" Then
        out = out & Right(String(20, "0") & num, 20)
        num = ""
      End If
      out = out & LCase(ch)
    End If
  Next
  If num <> "" Then out = out & Right(String(20, "0") & num, 20)
  NatKey = out
End Function

' A python-* folder without its standard library starts and dies at once.
Function HasStdlib(folder)
  Dim z
  HasStdlib = False
  If fso.FileExists(folder.Path & "\Lib\os.py") Then
    HasStdlib = True
    Exit Function
  End If
  For Each z In folder.Files
    If LCase(Left(z.Name, 6)) = "python" And LCase(Right(z.Name, 4)) = ".zip" Then HasStdlib = True
  Next
End Function

' 1 = the URL answered HTTP (any status), 0 = no answer, -1 = the probe is unavailable.
' "Connection: close" matters: without it the server logs one ConnectionResetError per probe.
Function ProbePort(url)
  Dim rq
  ProbePort = -1
  On Error Resume Next
  Set rq = CreateObject("WinHttp.WinHttpRequest.5.1")
  If Err.Number <> 0 Then
    Err.Clear
    Exit Function
  End If
  rq.SetTimeouts 2000, 2000, 5000, 10000
  rq.Open "GET", url, False
  rq.SetRequestHeader "Connection", "close"
  rq.Send
  If Err.Number = 0 Then
    ProbePort = 1
  Else
    ProbePort = 0
  End If
  Err.Clear
End Function

' The watchdog writes to its own file: the server keeps its log open, and a second
' writer from Windows Script Host fails with "permission denied" (measured).
Sub AppendLog(path, msg)
  Dim h
  On Error Resume Next
  Set h = fso.OpenTextFile(path, 8, True)
  h.WriteLine "[" & Now & "] " & msg
  h.Close
  Err.Clear
End Sub

Function ReadStrikes(path)
  Dim h, v
  ReadStrikes = 0
  On Error Resume Next
  If fso.FileExists(path) Then
    Set h = fso.OpenTextFile(path, 1, False)
    v = Trim(h.ReadLine)
    h.Close
    If IsNumeric(v) Then ReadStrikes = CLng(v)
  End If
  Err.Clear
End Function

Sub WriteStrikes(path, n)
  Dim h
  On Error Resume Next
  Set h = fso.OpenTextFile(path, 2, True)
  h.WriteLine CStr(n)
  h.Close
  Err.Clear
End Sub

Sub ClearStrikes(path)
  On Error Resume Next
  If fso.FileExists(path) Then fso.DeleteFile path, True
  Err.Clear
End Sub
