# How to write a good Build request

The Build chat turns what you type into a job for AETHER. A clear request gives the agents
something specific to build and something specific to check. This page shows what the chat
pays attention to.

## The short version

1. Say **what to build** in one sentence.
2. Add **checks** as lines starting with `- `.
3. If a documentation page explains it, **paste the link**.

```text
Build a function that turns a file name into a safe snake_case name.

- converts 'My Report 2024.PDF' to 'my_report_2024.pdf'
- returns an empty string for an empty input

Docs: https://docs.python.org/3/library/re.html
```

## What the chat does with your message

- **The first sentence is the title.** It ends at the first `.`, `!` or `?` followed by a space
  or new line, and is cut at 120 characters. Your lines are joined, so if the first line has no
  full stop, the title runs on into the next line. If you write no sentence, the first `- ` line
  is used. If you paste only a link, the title becomes "Build what the documentation at <site>
  describes". The whole message is also kept as the description.
- **Lines starting with `- `, `* ` or a number (`1.`, `2)`) are always checks.** They are what
  AETHER must prove before it calls the work done, and they are not part of the request text. So
  do not put numbered *instructions* in a list; write them as sentences. The chat keeps at most
  12 checks, each cut at 500 characters. Extra ones are dropped without a warning.
- **Everything else is the request.** Messages must not be empty or longer than 8000 characters.
- **If you write no checks,** AETHER adds one general check ("The capability is implemented and
  verified against its acceptance criteria", or similar). It says nothing specific, so LEDGER (the
  verifier) only has the builder's own tests to go on. Write your own when you can.

## Examples in a check

If a check contains a quoted example such as `converts 'A B' to 'a_b'`, LEDGER tries to test it
itself, not only through the builder's tests. This works for a function that takes one piece of
text and returns text: LEDGER calls it with the first quoted value and expects exactly the
second. It uses the function the builder's tests call with that input, or the only function
they call.

What it recognises:

- Two quoted values (single quotes, double quotes or backticks) joined by `->`, `=>`, `→`,
  `becomes`, `gives`, `yields`, `returns`, `produces` or `outputs`, or the reverse form
  `returns 'a_b' for 'A B'`.
- Joined by `to`, `into` or `as`, it also needs a word such as "convert", "turn", "format",
  "normalize", "map", "transform", "rewrite", "encode", "decode", "change" or "return"
  somewhere in the check.
- Up to 8 examples per check.

What stops a check from becoming an example test:

- Negative words anywhere in it: **not**, **never**, **no**, **without**, **cannot**,
  **rejects**, **raises**, **fails**, or anything ending in "n't" such as "don't". Write error
  cases as plain descriptions.
- Quotes that do not pair up, for example an apostrophe inside single-quoted text. Use double
  quotes around that text.

If LEDGER finds an example but cannot tell which function to call, it reports that check as
**unproven**, and an unproven check stops the request from being marked done. Checks without
a quoted pair are fine; they are just described and judged by the builder's tests.

## Pasting a documentation link

Paste a full `http://` or `https://` link anywhere in the message (up to 10). AETHER then:

- allows reading the **whole site** the link points to (for example all of `docs.python.org`,
  not just that page, but not other sites or sub-sites), read-only. Nothing else is opened up;
- gives that permission **only for this request**, for 24 hours from when you send it.
  Resume does not renew it. It is permission to read, not trust in what the site says;
- ignores links it cannot use, such as IP addresses, `localhost` and single-word host names.

Only you can do this: agents cannot attach links to their own work. In the title and checks, a
link is shortened to its site name; the full link is kept.

## When research finds nothing

Sometimes the agents cannot find or read a usable approach.

- **You wrote checks of your own:** AETHER builds from your request and your checks. This
  starts only after research has finished reporting back, and the approach is marked low
  confidence. It still goes through security review, building and verification, and your
  checks must pass.
- **You wrote no checks:** there is nothing to build from. The builder waits, and when the wait
  ends (10 minutes by default) AETHER raises an alert and the request is **blocked**.

A blocked or paused request shows **Resume** and **Cancel** buttons. Resume starts a fresh
10-minute wait. It does not add a source, so if nothing changed it blocks again. Resume can also
be refused when AETHER already has the maximum number of active requests. It is usually better
to cancel and send the request again with checks or a documentation link.

## Asking "any update?"

A short question about progress, such as "status?", "any update?" or "how is it going?", gets an
instant answer from your earlier requests in the same conversation (the last five). It does not
start a new build. A request to build or change something is built, not answered. Links and
long messages (over 240 characters) are always treated as requests.

To be safe, start requests with a clear action, like "Build…" or "Add…", and keep questions
about progress short and separate.

## Examples

### Good

**1. One sentence plus checks that include examples**

```text
Write a function that converts a title to a URL slug.

- converts 'Hello, World!' to 'hello-world'
- keeps digits, so it turns 'Top 10 Tips' into 'top-10-tips'
```

*Why:* clear goal, and both checks have a quoted pair with a linking verb. LEDGER tries to
test them itself; they suit a function that takes text and returns text.

**2. A link plus checks**

```text
Build a helper that parses ISO 8601 dates, using
https://docs.python.org/3/library/datetime.html

- parses the text '2024-03-01' into March 1st, 2024
- rejects a date like '2024-13-45' with a clear error
```

*Why:* the link gives research a source, and permission to read that site for this request
only. Neither check has a quoted pair, so both are plain descriptions. That is deliberate: a date
parser returns a date, not text, so LEDGER's text-to-text example test would not fit.
Your checks still give the build something to be judged against.

**3. Your own checks, with no link**

```text
Add a function that counts the words in a text.

- counts "a b c" as three words
- returns zero for an empty string
```

*Why:* short and specific. If research finds nothing, your checks mean AETHER can still build
from them instead of getting stuck.

### Weak

**1. Too vague**

```text
Make my code better.
```

*Why:* no target and no checks. The only check is the general default, which cannot say what
"better" means. If research finds nothing, this request ends up blocked.

**2. Examples that LEDGER cannot read**

```text
Slugs.

- 'A B' 'a-b'
```

*Why:* the quoted values have no linking word, so LEDGER finds no example, and the check does
not say what should happen. The goal is also a single word, so the builder has to guess. Write `converts 'A B' to 'a-b'` instead.
