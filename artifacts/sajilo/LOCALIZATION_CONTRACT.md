# Sajilo interface languages

The interface supports English (`en`), Hindi (`hi`) and Nepali (`ne`) using
manually authored, feature-specific catalogs. This is interface localization,
not translation of customers' or providers' private content.

## Data and security boundaries

- Keep canonical API field names, role/status values, booking references,
  monetary amounts, date values and identifiers unchanged. Translate their
  **display labels**, not the values sent to the server.
- API security errors remain canonical English. In particular, the client
  identifies the CSRF-expiry response before translating its displayed message.
- Names, notes, addresses, reviews, provider descriptions and owner-authored
  terms remain original content. Escape them normally and explicitly distinguish
  them from translated interface text. Matching a catalog phrase does not make
  a user's text a translation key.
- No user content is sent to an external translation service. Do not add a
  blanket DOM translator or text-matching observer.
- Language changes must preserve entered field values, selected files,
  checkboxes and explicit booking/payment consent. They must not submit forms,
  reserve credits or create payments. Only the language preference may be
  persisted; never put passwords or form snapshots in browser storage.
- Missing system translations must identify their original-English fallback.
  Do not claim complete translation of a screen that silently leaves UI text
  untranslated.

## Formatting

Money remains INR and server-authoritative integer paise. Display formatting
does not recalculate prices, credits or gateway amounts. Appointment displays
use Asia/Kolkata and Gregorian dates; input/API timestamps retain their
existing canonical representation.

## Referral policy

Customer rewards, signup-invitation metadata and booking-payment quotes expose
`config` containing the published rule version and settings. Use those
structured values to localize the **system-generated** policy accurately,
including qualifying milestone, minimum, reward, expiry, limits and redemption
conditions. Keep `config.terms` as the original additional owner text.

The owner's editor must continue to read raw `config.terms`, never the
generated full `terms` response. Changing language must not change the accepted
program version, reward eligibility or payment opt-in.

## Public emergency directory

The standalone `/emergency` page is public and has server-rendered direct-dial
numbers without requiring scripts, sign-in or account-database lookup. Use
ordinary links to this page, not the authenticated SPA route handler.

See [EMERGENCY_SOURCES.md](EMERGENCY_SOURCES.md) for verified official listings
and the actual source-check date. Language changes must not change telephone
targets, initiate calls or share location. Sajilo support is not emergency
dispatch.
