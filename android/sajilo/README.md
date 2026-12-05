# Sajilo Android release

This is a native Android WebView container for the existing, real Sajilo web app. It is not a rewritten offline app. Booking, login, provider approvals and tracking continue to run on the published Sajilo server.

## Release identity
- App: Sajilo
- Package: `com.sajilokalimpong`
- Version: 1.2.3 (versionCode 6)
- Minimum Android: 7.0 / API 24
- Target Android: 16 / API 36
- Server: the published URL obtained from Replit's deployment service

The package name becomes permanent after the first Play upload. If replacing an existing listing, change it to that listing's package name **and use its existing upload key** before building.

## Signing and updates
Set `SAJILO_ANDROID_KEYSTORE_PASSWORD` in Replit Secrets. The build script reads it directly without printing it or saving plaintext passwords. The original upload key must exist at `.local/signing/sajilo-upload.jks`; the build intentionally stops rather than generating a replacement key.

Run `bash android/sajilo/build-release.sh` from the workspace root.

Keep a private backup of the upload key and its password. Use Play App Signing. Do not publish the key in the Library or source ZIP. Increment versionCode for every subsequent upload.

## Output
- `generated-artifacts/sajilo-android/Sajilo-1.2.3.aab`: upload this file to Play Console.

The file exists only after a successful release build. Source code or an unsigned bundle is not an upload-ready substitute.

## Before a production release
1. Test on a real Android phone: customer and provider sign-in, new booking, map pin, location permission refusal, booking tracking, helpline, Android back button and offline/retry.
2. The current web app must remain publicly reachable over HTTPS. Web/backend changes still need to be published separately. Android users must install this updated AAB to receive the new native help-line number in the offline screen.
3. Add an accurate public privacy policy, required Data Safety answers, and account deletion in-app and via a public web page because the service creates accounts. Review actual handling of names, emails, phone numbers, job descriptions, addresses, precise location, provider profiles and booking records. Do not claim that the app collects no data.
4. Provide Play reviewers with permitted app-access/test-account instructions. Do not publish actual account passwords in source.
5. Complete the content rating, target audience, store listing, support email and developer verification in Play Console.
6. For personal accounts created after 13 November 2023: at least 12 testers opted into a closed test continuously for 14 days, then apply for production access. Internal testing alone does not satisfy this requirement.
7. Google independently reviews the app. A signed valid AAB does not guarantee listing approval or immediate public availability.

No ads, payment SDK, background location tracking, native analytics or unnecessary phone-call permission is added. Location permission is requested only when the website requests geolocation; manual map-pin selection remains possible.