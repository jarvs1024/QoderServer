Set-Location "d:\Code\QoderServer"

# Step 1: Clean old temp files (NOT this script)
Remove-Item ".git-push*.ps1",".git-commit*.ps1",".push-*.tmp",".git-push-check.ps1",".do-push.ps1",".git-check.ps1",".git-output.tmp" -ErrorAction SilentlyContinue

# Step 2: Reset, add, commit via Start-Process
$p1 = Start-Process -FilePath "git" -ArgumentList "reset","HEAD" -NoNewWindow -Wait -PassThru
$p2 = Start-Process -FilePath "git" -ArgumentList "add","-A" -NoNewWindow -Wait -PassThru
$p3 = Start-Process -FilePath "git" -ArgumentList "commit","-m","chore: update .gitignore, clean temp files" -NoNewWindow -Wait -RedirectStandardOutput "d:\Code\QoderServer\.commit-out.tmp" -RedirectStandardError "d:\Code\QoderServer\.commit-err.tmp" -PassThru

# Step 3: Push
$p4 = Start-Process -FilePath "git" -ArgumentList "push","origin","main" -NoNewWindow -Wait -RedirectStandardOutput "d:\Code\QoderServer\.push-out.tmp" -RedirectStandardError "d:\Code\QoderServer\.push-err.tmp" -PassThru

# Write results
@"
reset: $($p1.ExitCode)
add: $($p2.ExitCode)
commit: $($p3.ExitCode)
push: $($p4.ExitCode)
"@ | Set-Content "d:\Code\QoderServer\.result.tmp"
