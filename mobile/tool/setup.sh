#!/bin/bash
# First run after cloning: creates the Android and iOS folders, downloads the
# packages and runs the same checks as CI. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."

command -v flutter >/dev/null || { echo "Flutter is not installed or not in PATH"; exit 1; }

flutter create --project-name diados --org kz.diados --platforms=android,ios .

# Release builds need internet access. Backups are off, because encrypted
# storage cannot be read after it is restored on another phone.
manifest=android/app/src/main/AndroidManifest.xml
grep -q 'android.permission.INTERNET' "$manifest" ||
  perl -0pi -e 's/(<manifest[^>]*>)/$1\n    <uses-permission android:name="android.permission.INTERNET"\/>/' "$manifest"
grep -q 'android:allowBackup' "$manifest" ||
  perl -0pi -e 's/<application/<application\n        android:allowBackup="false"/' "$manifest"

flutter pub get
flutter gen-l10n
flutter analyze
flutter test
