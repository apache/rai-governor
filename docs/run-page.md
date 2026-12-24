# The run page

Every run has one page, `/run/<id>`: a workload started by a person or a schedule, or a run from the sandbox. Whoever may see the run may open it.

## Report

The first tab is what the run says and what it found.

- **The report** is the run's own text, shown as Markdown. A workload gets one by returning it: `{"report": "<Markdown>"}`, or `outputText`, the older name. A result that is only a string is the report. Raw HTML in it shows as text, images aren't loaded, and only http and https links are links.
- **Findings** the run wrote to the project's memory are listed under the report, to decide there: the same list as Findings in the top bar, limited to this run ([memory.md](memory.md)). A committer, who can't read the project's findings, sees the list of what a run they started found, with each finding's title, severity, file and decision, and decides nothing.
- **Proposed actions**, for a run that suggests something on GitHub, are between the two: the PMC approves and posts them, or skips them ([proposals.md](proposals.md)).
- While the run is going, and when it failed, the tab shows its log.
- A Touchstone verdict other than `ok` shows here too ([evaluation.md](evaluation.md)).

A workload that only reports needs nothing else: return the report, and put it on a schedule ([workload-schedules.md](workload-schedules.md)).

## Details

The second tab is how the run got there: its inputs, its log, everything it returned as JSON, every step (each agent, model call and tool call), what it read and wrote in the data store, and its Touchstone card. A PMC member can discard a bad run's findings from here.

Links to the old tabs still work: `?tab=summary` opens Report, `?tab=trace` and `?tab=data` open Details.

## Ask

**Ask about this run**, on a finished run, opens a conversation about its result beside the page. Closing the panel keeps the conversation until you leave the page. `?tab=discuss` and `/run/<id>/discuss` open it.
