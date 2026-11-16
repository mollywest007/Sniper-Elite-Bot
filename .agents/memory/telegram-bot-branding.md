---
name: No-logo UI preference
description: User requires the web app and Telegram bot screens to remain free of logos and promotional banner imagery, including deposit flows.
---

Do not display unapproved brand logos or promotional banners in regular app screens or Telegram bot screens. The user has explicitly approved one supplied image for the Telegram main dashboard and another for closed-trade P/L cards. Keep functional interface icons that communicate actions or status; do not use them as brand marks.

Do not include the trailing internal-close note in automatic TP/SL P/L notifications; the user requested the concise format without that sentence.

**Why:** The user explicitly requested no unapproved brand imagery and supplied two approved images; repeated dashboard uploads also slow menu responses.

**How to apply:**
- Keep global web navigation free of brand marks, not just the dashboard.
- Regular Telegram screens should remain text-only except the supplied main-dashboard image and P/L close-card image.
- Show the dashboard image on `/start`, `/menu`, and main-menu navigation/refresh.
- Compress the dashboard image and reuse its Telegram file ID after the first upload.
- Keep TP/SL notification captions limited to the requested trade details; omit the trailing internal-close note.
- Screen transitions from legacy photo messages should replace and remove the old photo when possible.
- Preserve functional menu buttons, deposit instructions, and action icons.
- Reusing the dashboard file ID avoids uploading the image on every menu visit.
