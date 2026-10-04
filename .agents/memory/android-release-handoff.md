---
name: Android release handoff
description: Owner's chosen Google Play distribution workflow for Sajilo.
---

Provide an actual release-signed `.aab` file for the owner to upload manually to Google Play Developer. Do not substitute a source ZIP, APK or Play Console connection prompt.

**Why:** The user explicitly requested manual upload and repeated that they want the AAB file.

**How to apply:** For Sajilo Android release requests, build and validate the bundle, deliver it as a downloadable file, and distinguish upload readiness from Google's testing/review requirements. Request signing passwords only through the secure Secrets form.