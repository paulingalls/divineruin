Bump: patch

Scripted Expo runs skip the React Native DevTools download so stopping Metro cannot leave partial downloads on disk. The nightly super run removes clone artifacts and raw coverage folders older than seven days and keeps its run logs.

Release steps: Run `bash scripts/super-test-install.sh` from the updated checkout on the Mac Mini after merge, outside the 00:30 nightly run. This step is unpaid, makes no production writes, and is independent of deploy.
