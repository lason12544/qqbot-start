' QQBot silent launcher: starts Start-QQBot.ps1 fully hidden (no console flash).
' Usage: double-click, or: wscript.exe Start-QQBot-Silent.vbs -StartDsh
Option Explicit
Dim shell, fso, root, extra, i, cmd
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
extra = ""
For i = 0 To WScript.Arguments.Count - 1
  extra = extra & " " & WScript.Arguments(i)
Next
cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & root & "\Start-QQBot.ps1""" & extra
shell.Run cmd, 0, False
