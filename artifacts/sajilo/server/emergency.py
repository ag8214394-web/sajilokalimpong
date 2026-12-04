"""Public emergency directory, checked against official sources, not dispatch."""

# This is a source-verification date, NOT an assertion that any call was tested.
VERIFIED_ON = "2026-12-04"
EMERGENCY_CONTACTS = (
    {
        "id": "police", "label": "Police", "number": "100", "display_number": "100",
        "source_url": "https://kalimpong.gov.in/",
        "source_title": "Kalimpong District — Helpline Contacts",
        "alternatives": [],
    },
    {
        "id": "fire", "label": "Fire Brigade",
        "number": "+913552255450", "display_number": "+91 3552 255450",
        "source_url": "https://kalimpong.gov.in/fire-station",
        "source_title": "Kalimpong District — Kalimpong Fire Station",
        "alternatives": [{"number": "+913552255101", "display_number": "+91 3552 255101"}],
    },
    {
        "id": "ambulance", "label": "Ambulance",
        "number": "102", "display_number": "102",
        "source_url": "https://kalimpong.gov.in/",
        "source_title": "Kalimpong District — Helpline Numbers",
        "alternatives": [{"number": "108", "display_number": "108"}],
    },
)
