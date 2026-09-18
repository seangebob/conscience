# Sonder Memory Graph - System Architecture

1. Design principles
Three decisions shape every part of this architecture:

- Local-only. Every process binds to localhost. The API server binds to 127.0.0.1, not 0.0.0.0 — it shouldn't even be reachable from another device on your wifi.
- Separate the slow batch work from the fast interactive work. Parsing years of messages and building embeddings takes minutes; answering "tell me about my friendship with Sam" should take seconds. These are two different processes with a database between them, not one long script.
- Never let the model's claim be the last word. Anywhere text is generated about a person, the system independently checks the citations before that text is allowed to reach the UI.

