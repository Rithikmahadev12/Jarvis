# Snow in the cat

Say "turn on the snow" and "turn off the snow".

1. Push .github/workflows/snowy-build.yml and snowy-desktop/ to GitHub main.
2. GitHub -> Actions -> "Snowy Desktop - Build exe" -> Run workflow. About 5 to 10 minutes.
3. Start the cat and say "turn on the snow". The first time it downloads snowystarr.exe from the
   snowy-latest release and starts it. After you re-run the workflow, the next "turn on the snow"
   fetches the new build by itself.

Added to the real Snowy Desktop in this copy:
- Snow settles on the top edge of ordinary windows (not maximized or fullscreen ones) and follows them
  when you move them. Not used in the "behind windows" mode.
- Hold Ctrl and sweep the pointer through the drift to scoop a snowball. Keep Ctrl held and the ball follows
  the pointer and grows as it rolls along the snow. Let go and it drops. Drop a ball on a bigger one to stack
  it. Three stacked, biggest at the bottom, make a snowman.
