Set shell = CreateObject("WScript.Shell")
Set fileSystem = CreateObject("Scripting.FileSystemObject")

scriptPath = fileSystem.GetParentFolderName(WScript.ScriptFullName) & "\PreparednessFlowTest.ps1"
command = "powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File """ & scriptPath & """"

shell.Run command, 0, False
