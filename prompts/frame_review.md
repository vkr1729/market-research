# Frame review: {DESK}

Look at `{CONTACT_SHEET}`. It shows the middle and the end of every scene of one video, with scene ids. The narration is in `reports/{WEEK}/desks/{DESK}.json`, under `video.beats`.

Report only what a viewer would notice: text that is cut off, overlapping or too small to read on a phone; an empty chart; a label, number or sign that differs from the narration; a highlight on the wrong item; a scene that looks unfinished.

Ignore matters of taste. Never suggest a change to the narration: it has already been recorded.

Return JSON: `{"pass": true, "faults": [{"scene_id": "id", "problem": "one sentence", "fix": "which storyboard field to change, and to what"}]}`
