' 双击直接打开自动化界面，不出现任何控制台窗口
Option Explicit
Dim fso, sh, base, py, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")

base = fso.GetParentFolderName(WScript.ScriptFullName)
py = base & "\.venv\Scripts\pythonw.exe"
If Not fso.FileExists(py) Then py = "D:\python\pythonw.exe"
If Not fso.FileExists(py) Then py = "pythonw.exe"

If Not fso.FileExists(base & "\gui.py") Then
    MsgBox "没找到 gui.py，请把本文件放回 苹果手机自动化 目录。", 48, "苹果手机自动化"
    WScript.Quit 1
End If

sh.CurrentDirectory = base
cmd = """" & py & """ """ & base & "\gui.py"""
On Error Resume Next
sh.Run cmd, 1, False
If Err.Number <> 0 Then
    MsgBox "启动失败：" & Err.Description & vbCrLf & "确认 pythonw.exe 路径是否正确。", 48, "苹果手机自动化"
End If
