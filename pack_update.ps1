# pack_update.ps1 — build a patch zip of task mode, then print the lines to apply it.
#   powershell -File pack_update.ps1
#   powershell -File pack_update.ps1 -Revert
param([switch]$Revert)

$Repo = "C:\Users\Rithik\Jarvis"
$Out  = Join-Path $HOME "Downloads\taskmode.zip"

if ($Revert) {
  Write-Host "Reverting the last task-mode run:" -ForegroundColor Yellow
  Write-Host 'cd C:\Users\Rithik\Jarvis; git reset --hard HEAD~1; git push --force-with-lease'
  exit 0
}

if (Test-Path $Out) { Remove-Item $Out -Force }
$items = @('taskmode.py','survey.py','hold.py','overlay.py','pilot_uia.py','selftest.py','_delete.txt','adapters','tools','profiles','routes','fixtures')
$items = $items | ? { Test-Path $_ }
Compress-Archive -Path $items -DestinationPath $Out -Force
Write-Host "zip: $Out"
Write-Host ""
Write-Host "Apply it (single line):" -ForegroundColor Green
Write-Host ('cd ' + $Repo + '; Expand-Archive "$HOME\Downloads\taskmode.zip" -DestinationPath . -Force; ' +
           'if (Test-Path _delete.txt) { Get-Content _delete.txt | ? { $_ -and -not $_.StartsWith("#") } | % { Remove-Item $_ -Force -EA 0 }; Remove-Item _delete.txt }; ' +
           'git status --porcelain')
