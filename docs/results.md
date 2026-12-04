Measured 2026-11-29 on the owner's own message history.

**Method.** The local model narrated all 25 relationships. It wrote 151 lines. 18 of them (12%) were refused before any check, because they cited nothing or cited a message the model was never shown. That left 130 sentences. The owner labelled 129 of them by hand with one question: *do the messages this sentence cites show that it is true?* The labelling screen shows the sentence and its cited messages exactly as the model saw them, dates included, and nothing the automatic checker thought.

**Result: 0 of 129 sentences are not shown by the messages they cite (95% interval 0–3%).** The first pass of labelling marked 7 as "not shown". On re-reading, the owner judged every one a fair summary of its messages. The citation rule throws away the worst lines before any check, and of what got through, the owner found nothing unsupported.

**A made-up sentence, on made-up data.** The demo history shows what a failure looks like, with nothing private in it. Narrating "Maya Chen" in one run (2026-11-29), the model was shown 23 messages: her signing up for a climbing gym, a long weekend in Montreal, a new job, holiday plans. It wrote only this:

> You and Maya Chen planned a hiking trip for the long weekend. [3, 5]
> Maya Chen asked you to bring the tent. [6]

The messages it cites are "intro class is thursday at 7, come with me", "I will absolutely laugh" and "I finally sent the V3 on the overhang". No message mentions hiking or a tent. Both sentences cite messages the model really was shown, so the citation rule couldn't stop them, and the checker flagged both. The model's wording varies from run to run; later runs wrote more about Maya, and still sent her on a hiking trip.

**The automatic checker does not work on the owner's sentences, and the report says so.** It has two tiers. Embedding similarity between a sentence and its sources can reject a sentence that is about something else. Every other sentence goes to a yes/no question asked of the same local model. The similarity cut was fitted on half the owner's labels and scored on the other half (re-run 2026-11-30, after similarity stopped being able to accept a sentence on its own):

| | |
|---|---|
| Agreement with the owner, held-out half | 69% (95% interval 57–79%) |
| Calling every sentence supported would score | 100% |
| Sentences wrongly flagged, held-out half | 20 of 64 |
| Made-up sentences caught | untested: there were none |

With every label "shown", any similarity cut could only reject sentences the owner accepted, so the fit switched similarity off and the judge decides every sentence. Under the old rule, the same labels scored 97% with 2 of 64 flagged. That was not a better checker: high similarity was calling sentences supported before the judge could object, the same rule that let 30 of 36 planted falsehoods through (below).

The yes/no judge on its own rejects 36 of the 129 sentences the owner accepts (28%). The rejections follow how far a sentence goes beyond its sources. Among sentences with a quarter to half of their words absent from the messages they cite, it rejects 13%; among those with over three quarters absent, 52%. Rejected sentences cite one message where accepted ones cite two. Direct and group chats are rejected alike, as are sentences with and without dates. So the judge reads a fair summary as unsupported where the owner reads it as shown, the same strictness that made it reject 3 of the 14 planted true sentences (each adds a small inference, such as "your talk" for "the talk"). Rewording it to accept a fair summary didn't help (38 of 129). Letting it reason before answering didn't either: on a sample of 35 it rejected 12, and 5 of its answers weren't a plain yes or no. So `conscience ground` reports the owner's labels as the result and gives the checker's flags as a count, not a rate.

**On sentences with known answers, the judge works.** With no made-up sentences among the owner's labels, there was nothing to catch. So `scripts/planted.py` plants them on the demo history: 14 true sentences and 39 false ones, each wrong in one way (an added detail, the wrong person, the wrong time, the opposite, or a swapped fact). Each is checked exactly as `ground` checks a narrated sentence:

| How it decides | False sentences caught | True sentences rejected |
|---|---|---|
| Similarity alone | 0 of 39 | 0 of 14 |
| The yes/no judge alone | 36 of 39 (92%) | 3 of 14 |
| Both tiers, as first built | 6 of 39 (15%) | 0 of 14 |
| Both tiers, as `ground` decides now | 36 of 39 (92%) | 3 of 14 |

Similarity measures whether a sentence is about the same thing as its sources, not whether it's true, and every planted falsehood is on topic. As first built, high similarity marked a sentence supported before the judge's answer counted, which threw away most of what the judge caught. Now similarity can only reject a sentence, and the judge decides every sentence that similarity doesn't reject. Planted falsehoods are cleaner than the model's own mistakes, and on the owner's real sentences the judge rejects more true ones (28%). So this shows the judge can catch made-up sentences, not how often it would catch the narrator's.

**Limits.** This is one person's history, labelled by one person, who also built the tool. With no made-up sentences among 129, the owner's labels can't show whether a checker would catch one; the planted sentences can, but only for simpler mistakes than the model's own. The numbers will move if the labels are revised. The full record, including the judge trials, is in [milestone.md](milestone.md) (M7).
