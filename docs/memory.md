# Memory

Memory is a shared record of what agents and people have found: facts, decisions, conventions, methods and handoffs. Each entry records where it came from and how far it has been checked. It is a pilot. Entries use the format [apache/tooling-memory](https://github.com/apache/tooling-memory) uses, so that project's tools can read what Governor writes.

## Turning it on

Memory is off unless the API has `MEMORY_ENABLED=true`. While it is off, nothing under `/memory` exists and the **Memory** link doesn't show.

| Variable | Default | |
|---|---|---|
| `MEMORY_ENABLED` | `false` | the switch |
| `MEMORY_DOMAINS` | `dom-scan` | the shared domains, comma-separated; names start with `dom-` |
| `MEMORY_WRITERS` | none | uids besides site admins who may read, write and review the shared domains, e.g. `asf:akm` |
| `MEMORY_OPEN_DOMAINS` | none | shared domains anyone signed in may read; leave empty while they hold anything from a private repository |
| `MEMORY_RECALL_PROVIDER` | `llmao` | the model that writes Ask's briefs |
| `MEMORY_RECALL_MODEL` | `qwen3.8-27b` | |
| `MEMORY_S3_BUCKET` | `S3_BUCKET_NAME` | where entries are stored; keep it private |
| `MEMORY_S3_ROOT` | `memory/` | |

Entries are stored in the S3-compatible store when `STORAGE_PROVIDER=s3`. Otherwise they are kept in process memory: fine for trying it out, but lost on restart, and each worker has its own copy. The index (`memory_index`) and review records (`memory_reviews`) go in the database and are created on first use.

## Who can do what

There are two kinds of domain.

- **Shared domains** are the ones in `MEMORY_DOMAINS`. Site admins and `MEMORY_WRITERS` read, write and review them. Anyone else signed in reads only those also in `MEMORY_OPEN_DOMAINS`, because admin runs can record findings from private repositories there.
- **A project's domain** is named for the project, by its LDAP name (`whimsy`), and exists from its first write. Its PMC and site admins read, write and review it. Committers don't read it: it holds security findings. The one thing a committer sees is the list of what a run they started found: each finding's title, severity, file and decision, on that run's page. Not the entries, the reasons or the guidance.

| | Shared domain | Open shared domain | Project domain |
|---|---|---|---|
| Read, search, ask | site admins, `MEMORY_WRITERS` | anyone signed in | the project's PMC, site admins |
| Write and review | site admins, `MEMORY_WRITERS` | site admins, `MEMORY_WRITERS` | the project's PMC, site admins |

A domain you can't read answers 404, as one that doesn't exist does. A `dom-` name that isn't in `MEMORY_DOMAINS` doesn't exist.

**Nobody reviews an entry they wrote.** The approver is never the proposer.

## Findings and Knowledge

Memory is two places in the top bar, both for the project the space switcher shows.

**Findings** is where scan findings and proposed guidance get a decision. A run's own page shows the same list for that run, under its report. What runs propose doing on GitHub is above it, when there is any ([proposals.md](proposals.md)).

- **To decide** and **Decided** are always there. **With a suggestion**, **Proposed guidance**, **Later** and **Files not found** show only when they hold something. Each list is paged. Select this page, or all of a list, to decide many at once.
- **Valid** is one click. **Not an issue** asks whether the scan got it wrong or it works as intended, and why; tick the box to also give the reason to every later scan of the repo as guidance. **Duplicate** asks what it duplicates. **More options** has the rest: a reference for where a valid finding was filed, the guidance's own text and which scanners get it, and holding a decision out from scans for evaluation. What is stored is unchanged: `valid`, `duplicate`, `fp_wrong`, `fp_context` or `by_design`.
- **Later** sets undecided findings aside in their own list; it isn't a decision, so scans and Touchstone still see them as undecided, and deciding one takes it out of Later.
- **Reopen** on a decided finding takes its decision back, however old, and the finding goes back to be decided again. What later scans added to it stays. Guidance written with the decision stays too, since other findings may share it: demote it from its own page if it was only about this one.
- On a run's findings, **Import decisions from a file** (under the list) takes the same decisions as JSON, for example from an agent that read the report: preview which line matches which finding, then record them as yours.
- When a new version of a repo's **guidance digest** is waiting, it shows above the list with what it changes. Each new rule lists its sources: the decisions it was drafted from, with their reasons. To fix a rule, reopen a decision that's wrong or has no reason and decide it again; the next scan drafts from the corrected decisions. **Accept this version** makes the draft what scans load. The digest scans use now is in Knowledge, under Browse, Guidance for.

**Knowledge** is everything else in the domain. Where you read several domains, pick one at the top right.

- **Browse** searches titles and summaries. Filter by type or trust, show only entries due for review, or include demoted and superseded ones. **Touchstone verdicts** shows those alone (see below). Pick an entry to read it beside the list. Scan findings and proposals can only be demoted here (to discard a bad run); they're decided in Findings.
- **Review** lists raw entries and entries past their review date, oldest first. The count on the tab is how many are waiting. Scan findings and proposed guidance aren't here: deciding them sets their trust.
- **Ask** answers a question from the domain's entries. A model writes a short brief that cites the entries it used; the entries are listed alongside. If any of them is unreviewed, it says so. If nothing matches, no model is called.

Entry bodies are shown as Markdown. They are written by agents, so raw HTML shows as text, images aren't loaded, and only http and https links are links.

Each entry has its own page (`/memories/entries/<id>`) with its provenance, its review history, and the earlier versions it replaced.

## Trust and review

An entry starts **raw** (empty disc). A review moves it on:

| Decision | From | Result | Needs a why |
|---|---|---|---|
| Curate | raw | **curated** (half disc): read and fit to cite | yes |
| Verify | raw or curated | **verified** (full disc): checked against the source, safe to act on | yes |
| Keep | any | same tier; the review date moves on (90 days unless you pick one) | no |
| Demote | any | **demoted**: wrong or no longer true; out of search and Ask, kept in history | yes |

Every review is recorded with who made it, why, and which version of the entry it judged. Each review that changes the entry keeps the version it replaced.

**Evaluations.** An entry whose origin starts `touchstone:` is a score of a run, not a claim about code. It stays raw and isn't reviewed: it's left out of Review and its count, out of Ask, and out of any search, a person's or an agent's, unless an origin in it names `touchstone:`. Keep finding text out of them, since anyone can read them by asking for that origin. See [evaluation](evaluation.md).

## In agent code

Agent code has a `memory` object beside `data_store`. `memory.enabled` is false unless memory is on, and every call raises while it is off, so check it first:

```python
async def run(input_dict, tools):
    if memory.enabled:
        known = await memory.search("order report", type="fact")      # summaries
        brief = await memory.recall("what is known about the order report?")
        entry_id = await memory.write(
            summary="String-built SQL in the order report query",     # one line
            body="# SQLi in OrderReport\n\nThe sort parameter is concatenated.\n",
            type="fact",
            source=["https://github.com/apache/example/blob/3f9c2e1/OrderReport.java#L88"],
            origin="asvs:apache/example",   # groups entries from one source
            model=model,                    # the model that produced it
        )
```

| Call | Returns |
|---|---|
| `search(query, domain, type, trust_tier, origin, limit, origins)` | summaries of live entries. `origins`: any of these; one ending in `*` is a prefix (`"touchstone:*"`) |
| `get(id)` | `{"frontmatter", "body"}`, or `None` |
| `recall(question, domain)` | `{"brief", "cited", "entries", "matched"}`; billed to whoever runs the agent |
| `write(summary, body, type, domain, title, source, confidence, review_by, supersedes, origin, model)` | the new entry's id |

`memory.domains` lists what the run can reach; the first is the default. A run for a project (`project` on `/agents/run-code/start`, `?project=` on `/rest/<name>`) reads and writes that project's domain, and it is the default. Of the shared domains it reads only the open ones (`MEMORY_OPEN_DOMAINS`), whoever runs it, because its output is the project's. A run for no project has the shared domains the person running it could reach by hand (their writers read and write them, anyone reads the open ones), first one default. Agents write at raw, as `agent:<agent name> (model: <model>)`. A domain the run can't reach raises `PermissionError`; one that doesn't exist raises `ValueError`. `memory.written` lists the ids this run wrote.

## API

All under `/memory`, with a session.

| Method and path | |
|---|---|
| `GET /memory/domains` | domains with entry, raw, due and review-queue counts; what you may do |
| `GET /memory/{domain}/search` | summaries. `q`, `type`, `trust_tier`, `due_by`, `include_inactive`, `order=newest\|oldest`, `limit`, `origin` (repeatable; a trailing `*` is a prefix) |
| `GET /memory/{domain}/triage` | one page of a Findings list, oldest first: `view=needs\|suggested\|later\|proposals\|decided\|unlocated`, `run`, `repo`, `offset`, `limit` (50, at most 200); with every list's `counts` and the `repos` there are |
| `GET /memory/by-run/{run_id}/findings` | for whoever may see the run (its launcher, the project's PMC, site admins): the findings the run wrote, each as `finding`, `title`, `severity`, `file`, `commit`, `decision` and `later`, with `counts`. At most 200 each of undecided, later and decided. 404 for anyone else, and for a run that has no project |
| `POST /memory/later` | `{ids, on}`: undecided findings into the Later list (`on: true`, the default) or back to To decide. Not a decision; each one skipped says why |
| `POST /memory/{domain}/dispositions/import` | decisions from a file for one run: `{run, apply, file: {report, decided_by, dispositions: [{finding or entry, kind, why, duplicate_of, filed_as, guidance, holdout}]}}`. `finding` is the report's id (`FINDING-003`); report ids are only unique within a run, so the run picks the findings, including ones it found again. A line matching no entry or several is refused. For a run whose entries record no report ids, a line's `title` (the finding's title in the report) picks it instead, exactly, among what that run wrote. `apply: false` previews. Recorded as the caller, one batch per line, with `(triaged by <decided_by>)` added to the reason; a finding already decided another way is refused. The same guidance on several lines is written once |
| `GET /memory/entries/{id}` | one entry: frontmatter and body |
| `GET /memory/entries/{id}/history` | the versions it replaced and its reviews |
| `GET /memory/entries/{id}/versions/{version}` | one earlier version |
| `POST /memory/{domain}/recall` | `{question}` → a cited brief |
| `POST /memory/{domain}/entries` | write an entry, always at raw (writers) |
| `POST /memory/entries/{id}/review` | `{action, why, review_by}` (writers, not the author) |
