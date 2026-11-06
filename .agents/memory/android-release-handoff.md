---
name: Android release handoff
description: Owner's chosen Google Play distribution workflow for Sajilo.
---

Provide an actual release-signed `.aab` file for the owner to upload manually to Google Play Developer. Do not substitute a source ZIP, APK or Play Console connection prompt.

**Why:** The user explicitly requested manual upload and repeated that they want the AAB file.

**How to apply:** For Sajilo Android release requests, build and validate the bundle, deliver it as a downloadable file, and distinguish upload readiness from Google's testing/review requirements. Request signing passwords only through the secure Secrets form.

Preserve the original release signing identity for subsequent bundles; never silently generate a replacement upload key while preparing an update.

**Why:** Google Play updates are tied to the registered signing/upload identity. A replacement key can prevent normal uploads and require an explicit reset process.

**How to apply:** Verify that the existing private signing material is available before building an update. If it is missing, stop and recover it or use the approved Play key-reset process rather than creating a fresh identity. Never publish signing material through the Library.

The owner-provided public Sajilo helpline is **+91 3552-355627**; its international tap-to-call form is `tel:+913552355627`.

**Why:** The owner explicitly replaced the product's previous public help-line number.

**How to apply:** Keep Sajilo website, privacy policy, support links, and Android dialer/offline screen in sync with this number. Rebuild and revalidate the signed AAB when changing the native Android help-line display.