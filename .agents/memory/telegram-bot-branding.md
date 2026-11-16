---
name: No-logo UI preference
description: User requires the web app and Telegram bot screens to remain free of logos and promotional banner imagery, including deposit flows.
---

Do not display unapproved brand logos or promotional banners in regular app screens or Telegram bot screens. The user's supplied Telegram dashboard banner already contains the correct red crown logo; do not add a separate blue sniper logo. The user also approved a separate image for closed-trade P/L cards. Keep functional interface icons that communicate actions or status; do not use them as brand marks.

Do not include the trailing internal-close note in automatic TP/SL P/L notifications; the user requested the concise format without that sentence.

**Why:** The user clarified that the red crown mark embedded in the supplied dashboard banner is the intended logo; a separate blue sniper mark was incorrect.

**How to apply:**
- Keep global web navigation free of brand marks, not just the dashboard.
- Regular Telegram screens should remain text-only except the supplied main-dashboard image and P/L close-card image.
- Use the supplied dashboard banner as-is, including its red crown logo, on `/start`, `/menu`, and main-menu navigation/refresh.
- Compress the dashboard image and reuse its Telegram file ID after the first upload.
- Use a baseline JPEG with an explicit Telegram filename; on media API network/500 errors, pause uploads briefly and fall back to the fast text menu.
- Do not let a failed callback acknowledgement prevent the requested screen or action from running.
- Keep TP/SL notification captions limited to the requested trade details; omit the trailing internal-close note.
- Screen transitions from legacy photo messages should replace and remove the old photo when possible.
- Preserve functional menu buttons, deposit instructions, and action icons.
- Reusing the dashboard file ID avoids uploading the image on every menu visit.
- Telegram returned 500s for both photo and document uploads while text messages worked; avoid repeated media calls that make the bot feel frozen. Try document only after a photo-specific BadRequest.
