Project: a fully local personal memory graph with citation-grounded narration. Nothing leaves the device. Everything asserted is cited.
Implementation:
Ingest: parse the macOS iMessage store directly — it's a SQLite database at ~/Library/Messages/chat.db, with a documented-enough schema and a genuinely annoying attributedBody field for newer messages. Handle it. Use your own data.
Entity resolution: the same person appears as a phone number, an email, a nickname, and a contact card. Merge them. This is unglamorous and it's most of the work.
Extract relationship and event nodes: who did you meet when, what recurring places and rituals show up, how does message frequency with each person change over time. Frequency-over-time is a surprisingly powerful signal — friendships have visible shapes.
Everything local. Embeddings via a small sentence-transformer running on-device; generation via Ollama with a 7–8B model. The README should lead with "no network calls," and you should be able to demonstrate that with the wifi off.
Citation discipline: every generated sentence in the narrative carries pointers to the specific messages supporting it, rendered as clickable links to the source. Measure and report the ungrounded-claim rate — sample 100 generated sentences and manually check how many are supported. That number is the honest quality metric for this entire product category.
Visualization: a force-directed graph (D3 or Cosmograph) of people and shared memories, with a timeline scrubber.
Privacy engineering worth writing about: a redaction pass before anything is displayed in a demo, and a clear data-flow diagram in the README.

