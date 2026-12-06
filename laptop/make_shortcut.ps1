# Creates "Lecture Notes" shortcuts on the Desktop and in the Start menu.
# Run by "Create desktop icon (run once).bat" – you don't need to open this yourself.
$folder = Split-Path -Parent $MyInvocation.MyCommand.Path
$shell  = New-Object -ComObject WScript.Shell
$places = @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs')
)
foreach ($place in $places) {
    $link = $shell.CreateShortcut((Join-Path $place 'Lecture Notes.lnk'))
    $link.TargetPath       = Join-Path $folder 'Start Lecture App.bat'
    $link.WorkingDirectory = $folder
    $link.IconLocation     = (Join-Path $folder 'lecture_notes.ico') + ',0'
    $link.WindowStyle      = 7          # start minimized, so no black window pops up
    $link.Description      = 'Record and summarize lectures'
    $link.Save()
    Write-Host "  Created: $place\Lecture Notes"
}
