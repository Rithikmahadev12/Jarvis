# Snow in the cat

Say "turn on the snow" and "turn off the snow".

1. Push these files to GitHub main: .github/workflows/snowy-build.yml and snowy-desktop/.
2. GitHub -> Actions -> "Snowy Desktop - Build exe" -> Run workflow. About 5 to 10 minutes.
3. Start the cat and say "turn on the snow". The first time, it downloads snowystarr.exe from the
   snowy-latest release into %LOCALAPPDATA%\jarvis-cat\snowy and starts it.

To fetch a newer build after re-running the workflow, delete %LOCALAPPDATA%\jarvis-cat\snowy.
