#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -z "${SAJILO_ANDROID_KEYSTORE_PASSWORD:-}" ]]; then
  echo "Add SAJILO_ANDROID_KEYSTORE_PASSWORD using Replit Secrets before signing." >&2
  exit 1
fi
key_dir="../../.local/signing"
mkdir -p "$key_dir"
chmod 700 "$key_dir"
if [[ ! -f "$key_dir/sajilo-upload.jks" ]]; then
  keytool -genkeypair -keystore "$key_dir/sajilo-upload.jks" \
    -storetype PKCS12 -alias sajilo-upload -keyalg RSA -keysize 3072 \
    -validity 10000 -dname "CN=Sajilo Upload Key, O=Sajilo, C=IN" \
    -storepass:env SAJILO_ANDROID_KEYSTORE_PASSWORD \
    -keypass:env SAJILO_ANDROID_KEYSTORE_PASSWORD
  chmod 600 "$key_dir/sajilo-upload.jks"
fi
gradle_bin="${SAJILO_GRADLE_BIN:-gradle}"
"$gradle_bin" --no-daemon :app:bundleRelease
mkdir -p ../../deliverables/sajilo-android
cp app/build/outputs/bundle/release/app-release.aab ../../deliverables/sajilo-android/Sajilo-1.1.0.aab
jarsigner -verify ../../deliverables/sajilo-android/Sajilo-1.1.0.aab
echo "Signed AAB created in deliverables/sajilo-android."