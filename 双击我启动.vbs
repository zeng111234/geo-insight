Option Explicit
Dim fso, ws, root, bat
Set fso = CreateObject("Scripting.FileSystemObject")
Set ws  = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
bat  = root & "\start.bat"

If Not fso.FileExists(bat) Then
    MsgBox "start.bat not found. Please extract ALL files into one folder first.", 16, "GEO Insight"
    WScript.Quit 1
End If

ws.CurrentDirectory = root
' Run through cmd.exe explicitly - bypasses the broken .bat file association.
ws.Run "cmd /c """ & bat & """", 1, True
