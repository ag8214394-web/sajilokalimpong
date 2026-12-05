#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -z "${SAJILO_ANDROID_KEYSTORE_PASSWORD:-}" ]]; then
  echo "Add SAJILO_ANDROID_KEYSTORE_PASSWORD using Replit Secrets before signing." >&2
  exit 1
fi
key_dir="../../.local/signing"
if [[ ! -f "$key_dir/sajilo-upload.jks" ]]; then
  echo "Existing Sajilo upload key is missing; refusing to generate a replacement key." >&2
  exit 1
fi
gradle_bin="${SAJILO_GRADLE_BIN:-gradle}"
"$gradle_bin" --no-daemon :app:bundleRelease
version_name="$(sed -n "s/.*versionName '\\([^']*\\)'.*/\\1/p" app/build.gradle)"
if [[ -z "$version_name" ]]; then
  echo "Could not read Android versionName from app/build.gradle." >&2
  exit 1
fi
output_dir="../../generated-artifacts/sajilo-android"
output_file="$output_dir/Sajilo-${version_name}.aab"
mkdir -p "$output_dir"
cp app/build/outputs/bundle/release/app-release.aab "$output_file"
jarsigner -verify "$output_file"
echo "Signed AAB created at $output_file."