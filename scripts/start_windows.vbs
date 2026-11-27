Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
projDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
pyw = projDir & "\.venv\Scripts\pythonw.exe"
entry = projDir & "\run_hud.py"
sh.Run """" & pyw & """ """ & entry & """", 0, False
