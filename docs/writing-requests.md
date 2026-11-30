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

- **The first sentence is the title.** If you write no sentence, the first `- ` line is used. If you
  paste only a link, the title becomes "Build what the documentation at <site> describes". The
  whole message is still kept as the description, so extra detail after the first sentence is not
  lost.
- **Lines starting with `- `, `* ` or a number (`1.`, `2)`) are acceptance checks.** They are what
  AETHER must prove before it calls the work done. The chat keeps at most 12 of them, each cut
  at 500 characters.
- **Everything else is the request.** Messages must not be empty or longer than 8000 characters.
- **If you write no checks,** AETHER fills in generic default ones, so write your own when you
  can.

## Examples in a check are tested for real

If a check contains a quoted example such as `converts 'A B' to 'a_b'`, LEDGER (the verifier) turns
it into its own small test and runs it. It does not rely only on tests the builder wrote.

It recognises a pair of quoted values (single quotes, double quotes or backticks) joined by
`to`, `into`, `as`, `->`, `becomes`, `gives`, `yields`, `returns` or `produces`, or the
reverse form `returns 'a_b' for 'A B'`. Tips:

- Use a verb like "converts", "turns", "formats" or "returns" next to the examples. Words like
  `to` and `as` on their own are not enough.
- Put exact text in quotes, one example per pair (up to 8 per check).
- A check that says **not**, **never**, **no**, **without**, **rejects**, **raises** or
  **fails** is not turned into an example test. Write error cases as plain descriptions.
- If LEDGER cannot tell which function to call, that check is reported as unproven rather than
  passed.

## Pasting a documentation link

Paste a full `http://` or `https://` link anywhere in the message (up to 10). AETHER then:

- reads that site during research, read-only, and nothing else is opened up;
- trusts it **only for this request**, and only for 24 hours;
- ignores links it cannot use, such as IP addresses, `localhost` and single-word host names.

Only you can do this: agents cannot attach links to their own work. In the readable text, a link
appears as its host name.

## When research finds nothing

Sometimes the agents cannot find or read a usable approach.

- **You wrote checks:** AETHER builds from your request and your checks. The work still goes
  through security review, building and verification, just like an approach it found itself.
- **You wrote no checks:** there is nothing to build from. The builder waits, and after 10
  minutes AETHER raises an alert and the request may end up **blocked**.

A blocked or paused request shows **Resume** and **Cancel** buttons. Resume starts a fresh
10-minute wait. It does not add a source, so if nothing changed it blocks again. It is usually
better to cancel and send the request again with checks or a documentation link.

## Asking "any update?"

A short message such as "status?", "any update?" or "how is it going?" is answered straight away
from your earlier requests in the same conversation (the last five). It does not start a new
build. A message is treated as a request instead if it:

- is longer than 240 characters,
- contains a link or a `- ` line, or
- contains a build word such as build, create, add, make, write, fix or support.

So "any update on the parser?" is a status question, but "any update, and also add a flag" is a
new request.

## Examples

### Good

**1. One sentence plus checks that include examples**

```text
Write a function that converts a title to a URL slug.

- converts 'Hello, World!' to 'hello-world'
- keeps digits, so it turns 'Top 10 Tips' into 'top-10-tips'
```

*Why:* clear goal, and both checks have a concrete example LEDGER will test itself.

**2. A link plus checks**

```text
Build a helper that parses ISO 8601 dates, using
https://docs.python.org/3/library/datetime.html

- parses '2024-03-01' as March 1st, 2024
- rejects a date like '2024-13-45' with a clear error
```

*Why:* the link gives research a source and counts as a read-only permission for this request
only. The second check has no quoted pair, so it stays a plain description.

**3. Plain prose for something small**

```text
Build a function that counts words, lines and characters in a text.
```

*Why:* short and specific. With no checks, default ones are used, so this works best for
simple, well-known jobs.

### Weak

**1. Too vague**

```text
Make my code better.
```

*Why:* no target and nothing to verify. The title becomes this sentence, and the default checks
cannot say what "better" means.

**2. Examples with no verb, and no way to find them**

```text
Slugs.

- 'A B' 'a-b'
```

*Why:* the quoted values have no linking word, so LEDGER finds no example. The goal is a
single word, and a bullet starting with quotes does not say what should happen.
Write `converts 'A B' to 'a-b'` instead.
