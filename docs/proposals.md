# Proposals

A workload's run can suggest actions on GitHub instead of taking them. Governor keeps them for the project, someone on its PMC approves or skips each, and Governor posts the approved ones. The run never holds a token that can write.

They show as **Proposed actions** in two places: under the report on the run's page, and on the project's Findings page. Someone who started the run but isn't on the PMC can read what it proposed.

## What a run returns

A run of a workload, for a project, returns `proposals` in its result. Any agent can.

```json
{
  "outputText": "# Report, as Markdown",
  "source": {"skill": "issue-triage"},
  "proposals": [
    {"op": "comment", "repo": "apache/example", "number": 12, "body": "Which version is this on?",
     "key": "apache/example#12:comment", "group": "NEEDS-INFO", "why": "No version given.",
     "checks": [], "item_updated_at": "2026-12-01T10:00:00Z"}
  ]
}
```

| `op` | Needs | What Governor does when approved |
|---|---|---|
| `comment` | `number`, `body` | Comments on the issue or pull request |
| `add_labels`, `remove_labels` | `number`, `labels` | Adds labels the repository already has; removes labels |
| `close` | `number`; optional `body`, `close_reason` | Comments if there is a body, then closes |
| `review` | `number` of a pull request, `body`; optional `review_event`: `comment` (default) or `request_changes` | Leaves a review. Never an approving one: that can satisfy a branch's merge rules |
| `convert_to_draft` | `number` of a pull request | Converts it to a draft |
| `request_review`, `assign` | `number`, `reviewers` | Requests reviews on a pull request; assigns an issue |
| `new_issue` | `issue_title`, `body`; optional `labels` | Opens an issue |
| `text` | `body` | Nothing: it is text for a person to copy |

Other fields: `key` identifies the proposal across runs (default: repository, number and op). `source.skill`, or the agent's name, and `group` say where it came from. `why` is shown to the approver. `checks` are things to look at before approving. `item_updated_at` is the issue's `updated_at` when the run read it.

A proposal is dropped if its `op` isn't in the table, a field is missing or malformed, or its repository isn't one the project may use through that workload (the workload's repository list for the project, or else `apache/<project>` and `apache/<project>-*`). At most 200 are kept per run.

## Runs that repeat

One proposal is kept per project, workload, source and key, so a nightly run updates what is waiting and adds no copies.

- **Waiting, or set aside with Later:** the newer draft replaces the older, unless a person edited the text and the run still drafts the same thing.
- **Posted or skipped:** it isn't proposed again for 30 days, however the run words it and whether or not the issue changed (Governor's own comment changes it). Different labels or people make it a new proposal. The run's page still shows it, under Decided. **Bring back** undoes a skip.

## Posting

Before a write Governor reads the item again.

- If it changed since `item_updated_at`, nothing is posted and the proposal says so; the approver can post it anyway.
- If it is closed, nothing is posted.
- A label is added only if the repository has it, since GitHub would otherwise create it.
- Text ends with a line saying that an AI agent drafted it, which one, and who approved it.
- If Governor stops midway or GitHub doesn't answer, the proposal shows as failed, with a warning that it may be on GitHub.

## The tokens

The site admin who publishes the workload ticks **Its runs propose actions on GitHub**. Each project's PMC then saves its own: Workloads, **Set up posting to GitHub** on the workload. Give each repository its own fine-grained token, limited to that repository, with read and write access to issues and pull requests. What is posted shows as the account the token belongs to.

A token can be replaced or removed, and is never sent back or given to a run. It is kept on the project's entry for the workload (`posting_tokens` in `project_workloads`), used for that project only, and deleted when the workload is taken off the project's page.

A site admin can also save tokens on the workload, for a repository or for any (fixed inputs called `postingToken:<owner>/<name>` and `postingToken`, which `workload_service.resolve_inputs` leaves out of every run). They are used where the project has saved none.

Without a token, proposals still show, and approving one says what is missing.

## API

| Route | Who | Does |
|---|---|---|
| `GET /proposals?project=&run=` | The PMC and site admins; with `run`, whoever may see that run | `open`, `decided` (the latest 200) and `counts` |
| `POST /proposals/apply` | The PMC and site admins | Posts up to 50, in order. `force` posts although the item changed |
| `POST /proposals/dismiss`, `/later`, `/restore` | ″ | Skips, sets aside, brings back |
| `PUT /proposals/{id}` | ″ | Changes a waiting proposal's text |
| `PUT`, `DELETE /workloads/{id}/posting-token` | ″ | Saves or removes the project's token for one repository |

Code: `services/proposal_service.py`, `services/github_writer.py`, `routes_proposals.py`; recorded from `RunRegistry._record_proposals`.
