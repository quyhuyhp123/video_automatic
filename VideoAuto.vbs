' Mo Video Auto Studio chay ngam, khong hien cua so den.
' - App dang chay roi: chi mo trinh duyet.
' - Lan dau (chua co .venv): chay run.bat co cua so de thay qua trinh cai dat.
' - Tat app: nut "Tat app" o thanh ben trai trong app.
Option Explicit
Dim sh, fso, dir, url, py, i
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
url = "http://localhost:8501"
py = dir & "\.venv\Scripts\python.exe"

If AppRunning() Then
  sh.Run url
  WScript.Quit
End If

If Not fso.FileExists(py) Then
  sh.Run "cmd /c """ & dir & "\run.bat""", 1, False
  WScript.Quit
End If

sh.Run """" & py & """ -m streamlit run app.py", 0, False

For i = 1 To 90
  WScript.Sleep 1000
  If AppRunning() Then
    sh.Run url
    WScript.Quit
  End If
Next
MsgBox "Khong mo duoc Video Auto Studio sau 90 giay." & vbCrLf & _
       "Hay chay run.bat de xem loi trong cua so den.", vbExclamation, "Video Auto Studio"

Function AppRunning()
  Dim h
  AppRunning = False
  On Error Resume Next
  Set h = CreateObject("MSXML2.ServerXMLHTTP.6.0")
  h.setTimeouts 1000, 1000, 1000, 1000
  h.Open "GET", url & "/_stcore/health", False
  h.Send
  If Err.Number = 0 Then AppRunning = (h.Status = 200)
  Err.Clear
End Function
