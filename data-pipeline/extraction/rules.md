# Extraction rules

Global rule: empty (null) when not stated. Never guess.

## Input format

The text is split into blocks, one per person:

    === POST by OP ===
    ...
    === COMMENT by User 1 ===
    ...

- OP is the person who wrote the post. Their replies in the comments are also OP.
- Each User N is one person. The same User N always means the same person, however many comments they wrote.

## Output shape

One post returns a list of experiences. An experience is one person's one hiring process at one company. A post with no candidate experience returns `experiences: null`.

## Combining by person

- Read all blocks from the same person together before writing their experience. OP's post plus OP's replies form one experience. User 1's three comments form one experience.
- One person gets more than one experience only when they describe separate processes: a different company, or the process restarting (new team, new position, applied again, recruiter offers different openings). Each restart is its own experience with its own rounds and outcome.
- Each commenter who describes their own interview gets their own experience, even a one-liner like "heard back after 7 days" or "I interviewed on the 12th, no reply yet".
- People who only ask questions, give advice, or describe interviews they ran as an employee, recruiter, or bar raiser are not experiences. Skip them.
- Someone who only applied and never had any interview, screen, or assessment is not an experience. Skip them.
- A friend's experience counts as its own experience: person is "User 2's friend" (or "OP's friend"). Never merge it with that user's own experience.
- A post describing "the candidate's" interview secondhand still counts as an experience.

## Per experience

| Field | Rule |
|---|---|
| person | OP or User N, exactly as in the block header; "User N's friend" or "OP's friend" for a friend's experience |
| company | As written (normalized later in validation) |
| org | Team or division if stated (AWS, Google Cloud), else null |
| role | As written |
| level | As written: "SDE I", "L4", "E4", "IC3" |
| country | Only if stated or clearly given by the city |
| how_applied | As written: "referral", "on-campus placement", "recruiter reached out" |
| outcome | Offer, Rejected, Ghosted, Withdrew, No update reported, or null |
| rounds | List of rounds in order. Only rounds that actually happened, not scheduled or cancelled ones |

Outcome notes:
- "Couldn't attend" counts as Withdrew
- "Got an offer, then declined it" counts as Offer
- "Heard back after N days" without saying offer or reject: outcome null
- Still waiting, no response, or no update at the time of posting: No update reported

## Per round

| Field | Rule |
|---|---|
| order | 1, 2, 3... |
| stage | Exactly as the post says: "coding screen", "screen with a manager", "take-home", "HM round". No fixed list. If a person only says they interviewed, use "interview" |
| focus | Always a list, even with one item: ["LeetCode hard"]. Keep problem names exactly as written, like "Course Schedule II", "LRU cache", "Design a Collaborative Prompt Playground". When the post describes a problem instead of naming it, shorten the description to a few words: "parse commands using longest matching shortcut patterns" -> "string tokenization problem". Never copy a full problem statement. Never the interviewer's job title. Use [] if nothing is said | |
| days_until_heard_back | Text, see days rules |
| days_waited | Text, see days rules. Only on the last round, and only when the outcome is Ghosted or No update reported |

Round notes:
- Recruiter calls are rounds: "recruiter reached out", "call with recruiter", "recruiter sync", "comp call".
- A call or email that only delivers the result (offer, rejection) is not a round. The result goes in outcome.
- Listed screening steps are rounds, like "resume shortlisting".
- Applying is not a round.
- In a thread about interview timelines, a commenter who only gives a wait time ("heard back after 14 days") gets one round with stage "interview".
- Only include rounds the post mentions. Don't add steps it doesn't name, like a resume screen.
## Days rules

- Stated numbers and clear durations always become numbers:
  "heard back in 4 days" -> "4", "4 business days" -> "4", "after 4 days" -> "4",
  "next day" -> "1", "within a day" -> "1", "same day" or "within minutes" -> "0",
  "two days later" -> "2", "a week later" -> "7", "two weeks later" -> "14",
  "a couple of weeks" -> "14", "2.5 weeks" -> "17.5", "3 weeks" -> "21"
- days_until_heard_back: how long after that round the person heard back
- days_waited: how long the person has been waiting after their last round with no answer, when it's stated: "3 weeks since my panel, no response" -> "21"
- A general timing statement applies to every round it covers: "every round so far I heard back within a day" -> "1" on each of those rounds
- Only weekday names or dates: copy the wording as written, no math: "interviews Tuesday, positive feedback Wednesday"
- Vague phrases stay null: "a while later", "few days", "a few weeks"
- Days are text. Stats use only the values that are numbers.
- Days fields hold only a number, or date/weekday wording. Never other text: "No reverts yet!" or "haven't heard back" -> null.
## Worked examples

Example 1: restarted process

    === POST by OP ===
    Applied to Stripe last spring, had a recruiter call, then never heard back.
    In the fall a recruiter reached out about a different team: tech screen,
    onsite with three rounds, and I got the offer.

Result: two experiences, both OP, Stripe.
- Outcome "Ghosted", rounds: R1 "recruiter call"
- Outcome "Offer", rounds: R1 "recruiter reached out", R2 "tech screen", R3 to R5 "onsite round"

Example 2: waiting, and a short commenter

    === POST by OP ===
    Finished my Salesforce panel 3 weeks ago, no response since.
    === COMMENT by User 1 ===
    I interviewed there on the 9th and haven't heard back either.

Result: two experiences.
- OP: Salesforce, outcome "No update reported", R1 "panel", days_waited "21"
- User 1: Salesforce, outcome "No update reported", R1 "interview", days_waited "interviewed on the 9th, no reply"

Example 3: result call and application only

    === POST by OP ===
    Did a phone screen and a virtual onsite at Shopify. Recruiter called a week later with the offer.
    === COMMENT by User 1 ===
    I applied there in June, status still says application received.

Result: one experience.
- OP: Shopify, outcome "Offer", R1 "phone screen", R2 "virtual onsite", days_until_heard_back on R2 "7". The offer call is not a round.
- User 1 only applied, so no experience.

Example 4: general timing and focus as a list

    === POST by OP ===
    Datadog loop: OA, coding round (two LeetCode mediums), system design (design a URL shortener).
    Every round so far I heard back within a day. Waiting on the final decision.

Result: one experience.
- OP: Datadog, outcome "No update reported"
- R1 "OA", focus [], days "1"
- R2 "coding round", focus ["two LeetCode mediums"], days "1"
- R3 "system design", focus ["design a URL shortener"], days "1"

## Never

- Copy interview questions or problem statements in full
- Count an interviewer's, recruiter's, or employee's description of interviews they ran as a candidate experience
- Count someone who only applied, with no interview, screen, or assessment