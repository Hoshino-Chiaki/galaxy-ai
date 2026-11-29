$ErrorActionPreference = 'Stop'
$appDirectory = 'C:\Dev\galaxy-ai'
$executable = Join-Path $appDirectory 'GalaxyAI.exe'
if (-not (Test-Path -LiteralPath $executable)) { throw 'Application executable is missing' }
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $desktop '挚 AI.lnk'))
$shortcut.TargetPath = $executable
$shortcut.WorkingDirectory = $appDirectory
$shortcut.IconLocation = "$executable,0"
$shortcut.Description = '挚 AI'
$shortcut.Save()
Remove-Item -LiteralPath (Join-Path $desktop 'galaxy ai.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path $desktop 'Xingxu AI.lnk') -Force -ErrorAction SilentlyContinue
Write-Output 'Desktop shortcut created: 挚 AI'
