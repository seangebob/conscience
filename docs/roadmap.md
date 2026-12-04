> **The original plan, written before any code.** It is kept as written. The project followed its order but not every detail; where they differ, the code and [milestone.md](milestone.md) are right:
>
> - **`attributedBody`** is never an NSKeyedArchiver plist on the Mac this was built on. It is the older NSArchiver "typedstream" format, decoded with `pytypedstream` and a byte-level fallback.
> - **Timestamps** come in two units, seconds on older macOS and nanoseconds on newer, sometimes in one database. The unit is read from the size of the number.
> - **Event nodes were not built.** 60% of the dates in messages are words like "tomorrow" with no calendar anchor. The edge types are `messaged`, `co_present` (both posted in a group chat) and `mentions` (a message named a place).
> - **Shapes:** five, not four: steady, faded, new, reawakened and seasonal.
> - **Embeddings** use all-MiniLM-L6-v2 run with ONNX Runtime, not sentence-transformers.
> - **Generation** uses Qwen3.5 9B in Ollama. Qwen2.5 7B was tried first and wrote nothing usable.
> - **The citation check** is not similarity first. Similarity alone caught 0 of 39 planted false sentences, so it can only reject a sentence, and a yes/no question to the local model decides the rest.
> - **The page** is written from scratch, with no D3 or other downloaded library, so it works offline.

A fully local personal memory graph with citation-grounded narration. Nothing leaves the device. Everything asserted is cited.
- turns it into two things: (1) a graph of people, places, and recurring events, and (2) a narrated summary of your relationships and life patterns — where every sentence in that narrative points back to the exact messages that justify it.
- Nothing leaves your machine. That last constraint isn't incidental — it's the whole reason the project is interesting, because it forces you to solve "how do I get an LLM to write something insightful" without the easy crutch of a huge cloud model and unlimited context.

---

1. **Ingestion — reading chat.db**

On macOS, all your iMessage history lives in a SQLite file at ~/Library/Messages/chat.db. The relevant tables:

message — one row per message: text, date, is_from_me, handle_id (who it's from/to), and a nasty binary column called attributedBody.
handle — maps an internal ID to a phone number or email.
chat — a conversation thread (1:1 or group).
chat_message_join / chat_handle_join — link tables tying messages and people to chats.

Two real gotchas here, both worth documenting in your README because they're the actual engineering:

Timestamps are stored as nanoseconds since Jan 1, 2001 (not Unix epoch). You need datetime(date/1000000000 + 978307200, 'unixepoch') in your SQL, or the equivalent in Python.
attributedBody: on newer macOS versions, plain text messages often show up empty in the text column, with the actual content buried inside an NSKeyedArchiver-serialized binary blob in attributedBody. You'll need a small parser for this — there are known approaches using pytypedstream or a regex that hunts for the string payload between known byte markers. Budget real time for this; it's the single most annoying part of the whole project, and getting it right is also the first thing that makes the project look like more than a tutorial.
sql
SELECT m.ROWID, m.text, m.attributedBody, m.date, m.is_from_me, h.id AS contact
FROM message m
LEFT JOIN handle h ON m.handle_id = h.ROWID
ORDER BY m.date;

Copy the whole chat.db file somewhere else before you touch it — don't query it live.



2. **Entity resolution**

The same human shows up in your data as a phone number, an email, sometimes both, plus possibly a different display name per group chat. If you don't merge these, your graph thinks your friend is three different people.

Approach:

Pull your Contacts app data too (~/Library/Application Support/AddressBook/, also SQLite) — it already maps multiple phone numbers/emails to one person with a name.
Build a lookup: handle_id → contact_id using that join.
For unknown numbers (no contact match — spam, one-off codes, etc.), either drop them or keep them as anonymous nodes labeled by number.

This step is unglamorous but it's genuinely most of the correctness of the whole project — get it wrong and every downstream stat (message frequency, "who do you talk to most") is corrupted.


3. **The graph schema**

Keep it boring and inspectable — SQLite tables are honestly fine, you don't need a graph database for this scale:

Nodes:

person(id, name, first_contact_date, last_contact_date, total_messages)
place(id, name, mention_count)          -- extracted, see below
event(id, description, date, participants[])

Edges (as a table, not objects):

edge(source_id, target_id, type, weight, evidence_message_ids[])

where type is something like co_occurs_with, mentions, attended_together.

Extracting places/events: run a lightweight NER pass (spaCy's small English model is enough, fully local, no API) over message text to pull out location and event mentions. Don't overreach here — you're not trying to build a perfect knowledge graph, you're trying to get enough structure to hang a narrative on.


4. **The interesting signal: frequency shape**

This is the part I'd actually spend the most creative energy on, because it's cheap to compute and genuinely reveals something.

For each contact, bucket message counts by week, and you get a time series. Different relationship types have visibly different shapes:

Steady friendship: roughly flat line for years.
Burned-hot-then-faded: a spike (maybe when you met, or dated) that decays toward zero.
Reawakened: flat, then a gap, then it picks back up.
Seasonal: spikes around the same time every year (a friend from a summer program, say).

You can detect these programmatically with something as simple as a rolling average plus a changepoint detection library (ruptures is easy to use and fully local) to flag where a relationship's pace shifted. This is the single most "wow, it actually noticed something true" feature you can build, and it requires no LLM at all — just time series math.


5. **Local retrieval — the RAG-lite layer**

You don't feed the whole message history to the LLM (context limits, and it's wasteful). Instead:

Embed every message (or every few-message window, to preserve conversational context) with a small local model — sentence-transformers/all-MiniLM-L6-v2 runs fine on CPU, no GPU required.
Store embeddings in a simple local vector index — even a flat NumPy array with cosine similarity is plenty at this scale (tens of thousands of messages, not millions); faiss or chromadb if you want something more polished, but neither is necessary.
When you want to generate a narrative about "you and Sarah," retrieve the top-k most relevant/representative messages for that relationship — the earliest few, the highest-frequency period, and any that mention notable extracted events — rather than dumping everything.
6. **Citation-grounded generation — the actual hard part**

This is where the project earns its keep. The naive approach — "here are 20 messages, write a paragraph about this friendship" — will produce prose that sounds grounded but drifts into invented detail. You need to force the model to show its work.

The trick: structure the prompt so the model can't generate a sentence without attaching a message ID to it.

Given these messages (each with an ID):
[103] "just landed in Lisbon!!"
[104] "wait you're in Lisbon RIGHT NOW"
[105] "yes lol come visit"

Write 2-3 sentences about this exchange. After each sentence,
output the message IDs that support it, like: [sentence] {103,104}

Then — and this is the part that makes it a real project rather than a prompt-engineering exercise — you verify the citations yourself, in code, rather than trusting the model's claim. For each generated sentence, pull the message IDs it cited, check that those messages actually exist and actually say something consistent with the sentence (a simple embedding-similarity check between the sentence and the cited messages works as a first pass; a stricter version asks a second local LLM call "does message X support claim Y, yes/no").

Run this over, say, 100 generated sentences and report: what fraction had at least one citation, what fraction had citations that actually checked out, and show 3–5 examples of ungrounded ones you caught. That number is the actual deliverable of this project. It's more interesting than the narrative itself, because it's an honest measurement of how much you can trust the system — which is exactly the question a product like Sonder lives or dies on.

7. **Running it fully local**
Embeddings: sentence-transformers, CPU is fine.
Generation: Ollama running something like Llama 3.1 8B or Qwen2.5 7B — both run acceptably on a decent laptop, no GPU strictly required (slower on CPU, but workable at this data scale).
Proof of "no network calls": turn off wifi, run the whole pipeline start to finish, screen-record it. This is a five-minute effort that makes your README's privacy claim credible instead of asserted.


8. **Visualization**

A force-directed graph (D3.js, or the simpler Cosmograph library) with:

Nodes sized by total message count.
Edges weighted by co-occurrence (e.g., who's mentioned together often).
A timeline scrubber that fades nodes/edges in and out as you drag through time — this is what makes the "shape" of relationships (from step 4) visually obvious rather than just a number in a table.

Clicking a node should show the generated, citation-grounded blurb for that person, with the citations rendered as small linked message previews.

Suggested build order
Get the chat.db parser working end to end for your own data (including the attributedBody mess) — nothing else matters until this is solid.
Entity resolution against Contacts.
Frequency-shape analysis per contact — this alone is demoable and interesting before you write a line of LLM code.
Embedding + retrieval.
Citation-grounded generation + your own verification pass, with the ungrounded-claim-rate measurement.
Visualization layer last — it's the least intellectually interesting part, but it's what makes the demo land in 30 seconds.