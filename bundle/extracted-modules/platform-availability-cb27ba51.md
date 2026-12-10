# Plugin eval (`claude plugin eval`) and `/skill-doctor`

This file is the offline floor for questions about Claude Code's plugin evaluation harness - the `claude plugin eval` and `claude plugin eval init` CLI subcommands - and the `/skill-doctor` report. It exists because these surfaces are newer than most training data and there is **no public documentation page for them yet**: answer from this file, from `references/plugin-eval-quickref.md`, and from `claude plugin eval --help` in the user's build. Never invent flags, file keys, or JSON fields that are not listed here or in `--help`.

Before answering, check the **Current Build** section of your prompt:

- The **`claude plugin` CLI subcommands** list is generated from the running binary. If `plugin eval` is not in it, the harness is switched off in this session (the kill switch, § Availability and enablement). It still exists; do not say it doesn't.
- The **Plugin eval** line states whether it is available here.
- `/skill-doctor` appears in **Available commands** only when it is enabled for this user.

Section map (jump straight to what the question needs): § What it is · § Availability and enablement · § Quick start · § Authoring cases (case file format) · § Graders · § Running: every option · § Exit codes · § Results and the JSON format · § HTML report and publishing · § How the sandbox works · § CI usage · § Troubleshooting · § `/skill-doctor` · § Answering style.

Everything here is about `claude plugin eval` run from a shell.

## What it is and who it's for

`claude plugin eval` runs a suite of **eval cases** against a Claude Code plugin (or a skill packaged as one) and reports scored results. Each case is a prompt plus one or more **graders**; the harness spawns a fresh, isolated `claude -p` session per run with only the plugin under test loaded, lets the agent work, then grades the trace, the final message, or files the agent produced. It can also run a **no-plugin baseline arm** and report the score delta, so authors can see whether the plugin actually changes behavior.

It is for plugin and skill authors (does my skill fire on natural prompts? does it produce the right artifact?), for teams gating plugin changes in CI, and for organizations comparing plugin versions. It measures Claude Code's behavior *with a plugin active*; it is not a harness for evaluating your own Claude API application, and it is unrelated to the `evals/evals.json` format some skill-authoring tools use.

`claude plugin eval init` authors a suite: in a terminal it runs an **interview** that reads the plugin, sources realistic inputs, designs graders, pilots the suite, and writes the case files; with `--bare <name>` it writes a blank single-case template instead.

**Only evaluate plugins you trust.** `plugin eval` loads the plugin (its skills, hooks and MCP servers) and runs its eval suite - prompts and graders, plus scaffold scripts with `--scaffold` and the plugin's real MCP servers when you opt in - on your machine, as you. The per-run sandboxing (see "How the sandbox works") limits what a malicious plugin can reach; it is not a guarantee against one, and a suite that ships inside a plugin passing says nothing about whether the plugin is safe - it is not a security vetting. The first run against a plugin directory that Claude Code does not already trust asks `Trust this plugin directory? [y/N]` in a terminal (the same folder-trust decision interactive `claude` records - answering yes trusts that directory, or its whole repository, for both) and refuses without a terminal; `--trust-plugin` asserts that trust for CI. An installed `plugin@marketplace` target is already trusted (you installed it).

## Availability and enablement

- **Generally available.** Both commands are compiled into current builds, listed in `claude plugin --help`, and on by default for every user on every provider - first-party, Bedrock, Vertex, Foundry, LLM gateways / custom `ANTHROPIC_BASE_URL`, telemetry-disabled clients and CI runners alike. No setting, flag or environment variable is needed anywhere.
- **Kill switch.** The one remaining gate is a server-side kill switch Anthropic can flip if a release misbehaves. When it is flipped, first-party clients that receive feature settings print `` `plugin eval` is currently unavailable `` in red and exit 1; the command still exists - say it is switched off, never that it doesn't exist. Nothing on the user's side turns it back on; `claude update` and a fresh session pick it up again once the switch is lifted. Only clients that never fetch feature settings are out of the switch's reach: Bedrock, Vertex and Foundry deployments, gateway sign-ins, and any client with `DISABLE_TELEMETRY` / `DO_NOT_TRACK` / `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` / `CLAUDE_CODE_DISABLE_FEATURE_FLAGS` set. A first-party client behind a custom `ANTHROPIC_BASE_URL` proxy normally still fetches them (unless the proxy setup blocks that host), so "currently unavailable" there means the switch, not the proxy. `claude plugin eval` fetches the settings itself at start-up (a bounded, fail-open check) whenever the launch can authenticate that fetch - non-interactive / CI launches and any terminal in a directory Claude Code already trusts - so a CI runner where it is the only Claude Code command still honors the switch; the one launch that cannot fetch is the very first interactive run in a directory not yet trusted (that run records trust, so the next one can), which sees only what an earlier Claude Code session on the machine fetched.
- **Older builds.** Builds before general availability gated the commands per organization and printed `` `plugin eval` is currently in early access `` when the gate was closed; some organizations set an enablement environment variable on 3P and CI machines during that period. On a current build that variable does nothing and can be removed. A user who still sees the "early access" message is on an old build: `claude --version`, then `claude update` and a fresh session.
- **Self-test.** Run `claude plugin eval` in an empty directory: `No eval cases found ...` means it is available; "currently unavailable" means the kill switch is on for this client; "currently in early access" means an old build.

Minimum versions worth knowing (tell users to run `claude --version` and `claude update`):

| Version | What it brings |
|---|---|
| 2.1.198 | First public build containing `claude plugin eval` and `claude plugin eval init` (gated per organization at the time), including the authoring interview as `init`'s default in a terminal, `--bare`, and the no-TTY fall-back to a blank template. |
| 2.1.207 | The (since retired) enablement environment variable for clients that could not receive the per-organization gate. |
| 2.1.210 | `--json [path]` emits the stable **v1** result document (2.1.198-2.1.209 emitted an older `--json` payload that no longer exists - never build parsers against it); `--report <path>` writes the HTML report; `--publish-report` publishes it. |
| 2.1.224 | Current behavior set: `report.html` is written on every run and published privately to claude.ai when the account can (`--no-publish` keeps it local); the on-disk `aggregate-result.json` is the same v1 document `--json` prints (earlier builds wrote a different snake_case file); `-i`/`--interactive` is shown in help and fails fast without a TTY; run grader results carry `scored`. |

## Quick start

```
cd my-plugin                       # a directory with plugin.json or .claude-plugin/plugin.json
claude plugin eval init            # interview: writes evals/<case>/prompt.md + graders/*.md
claude plugin eval init smoke --bare   # or: a blank single-case template, no interview
claude plugin eval .               # run every case under ./evals/
claude plugin eval . --runs 1 --ablation with-without --no-scaffold   # cheap pilot with a baseline arm
```

What you get: progress lines on stderr, a summary table on stdout (`CASE SCORE PASS% RUNS COST NOTES`, or a CASE / WITH / W/OUT / delta table under ablation), and a results directory `<eval dir>/results/<timestamp>/` (`evals/` unless configured) holding `aggregate-result.json` and `report.html`. If the account can publish claude.ai artifacts, the report is also published privately and `Published: <url>` is printed; otherwise `Report: <path>` points at the local copy. A run you start from inside a Claude Code session (its Bash tool) is kept local by default - the `Report:` line says `(kept local: ...)` - and publishes only with an explicit `--publish-report`.

Targets: `claude plugin eval <path>` - normally **the plugin's root directory** (every case under its `evals/` runs; select one with `--case <name>`), or a single `prompt.md`/`case.yaml` file (its case runs and the enclosing plugin is still found when it is yours - on Windows only from within the working directory's tree). Pointing at the eval directory or a case *directory* inside a plugin you control (run from within that plugin's tree) evaluates that plugin too - the run says `Evaluating plugin <root> ...` first; outside those conditions (the plugin's manifest is not yours / other-writable / a symlink, or the target is outside the working directory's tree) only the named directory is scanned, the plugin set resolves empty, and the run says why - target the plugin root instead. Or name an installed plugin: `claude plugin eval <plugin-name>` / `<plugin>@<marketplace>`, or `<skill>@skills-dir` for a skill under `~/.claude/skills/`. Naming a plugin (rather than a path) turns the baseline arm on by default.

## Authoring cases (case file format)

A **suite** is every case under the plugin's **eval directory** - `evals/` unless configured (§ Where the suite lives). A **case** is a directory containing `prompt.md` and/or `case.yaml`; discovery only recognizes case directories beneath the eval directory (so a stray `case.yaml` in `tests/fixtures/` is never run with API spend), skips `node_modules`, `.git`, `.claude`, and `results`, and does not recurse into a case directory (its `graders/`, `resources/`, fixtures are not cases). A subdirectory of the eval directory that is not itself a case (shared fixtures, notes, a nested group of cases) is fine: it is skipped as a case, searched beneath, and noted once in the debug log. Cases run in lexicographic directory order.

### Where the suite lives (`--eval-dir`, `experimental.evals`)

By default the eval directory is `evals/` at the plugin root. If that name is taken (another tool's `evals/`), keep the suite elsewhere:

- **Per run:** `claude plugin eval . --eval-dir quality/evals` (and `claude plugin eval init --eval-dir quality/evals` to author there). One or more plain directory names below the plugin root (`qa`, `quality/evals`); not absolute, no `..`, not a file name.
- **Per plugin:** in `.claude-plugin/plugin.json`, `"experimental": { "evals": "quality/evals" }`. The key lives under `experimental`; a top-level `"evals"` key is ignored (with a warning saying to move it). Only the manifest of the plugin the target belongs to is read - the nearest `plugin.json` at or above the target, but never above your working directory (or above the target itself when it lies outside it) - except for a case-FILE target, which adopts its nearest enclosing plugin from any ancestor when that plugin passes the whole-tree ownership check (the run says which plugin it evaluates), so a manifest planted in some ancestor is ignored.
- **Precedence:** `--eval-dir` > manifest > `evals/`. A bad flag value is an error; a bad or wrong-typed manifest value prints one `Warning:` line and falls back to `evals/` (the run continues).

Everything follows the directory in effect: discovery, the results directory (`<host>/<eval dir>/results/...`, where the host is the enclosing plugin root when the target is inside one you control, else the target - the working directory for a `<plugin>@<marketplace>` target), the "no cases found" hint (which names what was scanned and where the directory came from), and `eval init` (run it from the plugin root: it reads only the manifest *at* the current directory and always writes under it). Discovery of a configured directory is judged below the plugin (or the working directory), never on the absolute path, and generated files are only written into directories that really resolve inside the plugin (a symlinked `results/` pointing elsewhere is refused with a warning). The default `evals/` behaves exactly as it always has.

For an installed-plugin target (`plugin@marketplace`), results are written under the current directory instead - `./<dir>/results/` when `--eval-dir` is passed, else `./evals/results/`, whatever the installed manifest says.

### Prose layout (recommended; what `eval init` writes)

```
evals/<case-name>/
|-- prompt.md          frontmatter -> case fields; body -> the prompt sent to `claude -p`
|-- graders/
|   |-- <grader>.md    frontmatter -> grader fields; body -> criteria (llm/baseline) or pattern (regex)
|   `-- ...            files without frontmatter (README.md, notes) are ignored
`-- case.yaml          optional - only for fields prompt.md cannot carry (context.*)
```

`prompt.md` frontmatter keys (exact, snake_case): top-level `schema_version`, `name`, `description`, `tags`, `plugins`, `runs`, `expected_outcome`; execution `model`, `max_turns`, `timeout_seconds`, `allowed_tools`, `disallowed_tools`, `append_system_prompt`, `env`. Any other key is an error naming the allowed set. **`context.*` (`scaffold_script`, `history_file`, `add_dirs`) cannot be set from `prompt.md`** - put them in a `case.yaml` beside it, which must then also carry `schema_version` and `name` (a present `case.yaml` is the base document and is validated as one; the automatic defaults apply only when there is no `case.yaml`). A grader's name is its filename without `.md` (a `name:` in its frontmatter overrides). Each grader file needs `type:` in frontmatter. Merge order when both files exist: `case.yaml` is the base, `prompt.md` frontmatter overrides it, the `prompt.md` body becomes the prompt (sent as written - `@path` mentions in it are not expanded into file attachments; a case that needs a file read grants a tool for it), and graders are `case.yaml` graders followed by `graders/*.md` alphabetically. Limits: each file <= 1 MiB; <= 256 grader files.

The template `claude plugin eval init <name> --bare` writes:

```markdown
---
max_turns: 10
allowed_tools: [Read, Glob, Grep, Skill]
---

TODO: describe what the agent should do
```

and `graders/criteria.md`:

```markdown
---
type: llm
weight: 1
---

TODO: describe what a successful response looks like
```

A real minimal routing case - does the skill fire on a natural request:

```markdown
---
name: routing-report-request
max_turns: 12
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
plugins: ["../.."]
---

Put together a proper writeup of our storage-migration options that I can circulate to the team.
```

with `graders/routes-to-report.md`:

```markdown
---
type: tool_used
tool: Skill
input_match: '"skill"\s*:\s*"(?:[\w-]+:)?artifact-report"'
min: 1
---
```

### `case.yaml` fields

`schema_version` is required in `case.yaml` (`"1.1"` is current; prose-only cases get it automatically). Only the major version is checked: a case declaring major 2 fails with `schema_version "..." requires a newer Claude Code (this binary supports up to 1.x)`. Unknown top-level, `context`, and `execution` keys are ignored (forward compatibility); unknown keys **inside a grader** are an error. `execution.prompt` (or a `prompt.md` body) is always required - with `context.history_file` it is the resumed session's next user turn.

| Field | Type / default | Meaning |
|---|---|---|
| `schema_version` | string, required whenever a `case.yaml` exists | Case format version (`"1.1"`). Prose-only cases get it automatically. |
| `name` | string, required whenever a `case.yaml` exists (prose-only: the directory name) | Case name - what `--case` globs match and what the report keys on. Duplicates only warn. |
| `description` | string | For humans; not used at run time or in results. |
| `tags` | string[] `[]` | For `--tag` filtering (a case is kept if any given tag matches). |
| `plugins` | string[] | Plugin directories under test, relative to the case dir. Default: the nearest ancestor (not above the containment root) containing `plugin.json` or `.claude-plugin/plugin.json` (or a `SKILL.md` that declares plugin content, where skills load as plugins). Each entry must resolve under the containment root - the enclosing plugin when the target sits inside one you control, else the directory you ran `claude plugin eval` against. **A skill folder may not be auto-detected** - one whose `SKILL.md` declares plugin content (agents, MCP servers, an `experimental` block...) is found like a plugin where skills load as plugins; a plain skill (name/description only) never is. Declaring `plugins: ["../.."]` (path from the case dir to the folder) works whenever the folder is yours - declared entries pass the same ownership/mode check, and without a resolved plugin the baseline arm compares nothing to nothing. |
| `runs` | int 1-50, default `3` | Runs per arm. A single run on a non-deterministic agent is noise. `--runs` overrides. |
| `expected_outcome` | string | For humans; not used at run time. |
| `context.scaffold_script` | path in case dir | Bash script run in the empty sandbox workspace before the agent starts (see § How the sandbox works). Off unless the operator passes `--scaffold`. |
| `context.history_file` | path in case dir | A transcript (`.jsonl`) to resume from; the case's prompt becomes the next user turn. The multi-turn pattern: replay a known-good conversation up to turn N-1 and evaluate turn N. |
| `context.add_dirs` | string[] `[]` | Extra directories the agent may read; must stay inside the case dir. Granted as read-only path rules (not working directories, so never writable): `.claude/skills` or `.claude/agents` inside them are not loaded (see § How the sandbox works). |
| `execution.prompt` | string | The user prompt (prose: `prompt.md` body). |
| `execution.max_turns` | int <= 200, default `10` | Turn cap. A run that hits it has its `error` field set but is graded like any other run, so it can still score 1.0. Unfinished work usually fails its graders, so set it generously. |
| `execution.timeout_seconds` | int <= 3600, default `300` | Wall-clock cap per run; the run is killed with `timed out after Ns`. |
| `execution.model` | string | Model for the agent under test. `--model` overrides it. If neither is set the child picks its own default - the result file does not record which. |
| `execution.allowed_tools` | string[] `[]` | Tools the case wants. Read-only tools are granted automatically; anything else needs the operator's `--allow-tools` (see § How the sandbox works). |
| `execution.disallowed_tools` | string[] | Built-in tools removed from the tools Claude is offered in this case's runs (both arms), whatever grants them - e.g. `[Agent, TaskStop]`. Added to the operator's `--disallow-tools`; when both `case.yaml` and `prompt.md` set it, both lists apply. An entry that is not a bare built-in tool name fails the case at load. Claude Code versions that predate this field ignore it in `case.yaml` and reject it in `prompt.md`. |
| `execution.append_system_prompt` | string | Appended to the child's system prompt. |
| `execution.env` | map `{}` | Extra env for the child. **Keys must match `EVAL_[A-Z0-9_]*`**; any other key fails the run - everything else must come from the operator's shell. |
| `graders` | list, >= 1, unique names | See § Graders. |

Full `case.yaml` exercising every field:

```yaml
schema_version: "1.1"
name: changelog-from-diff
tags: [smoke, changelog]
plugins: ["../.."]
runs: 3
context:
  scaffold_script: fixture.sh
  add_dirs: [resources]
execution:
  prompt: Write the changelog entry for the staged change into CHANGELOG.md.
  model: sonnet
  max_turns: 20
  timeout_seconds: 600
  allowed_tools: [Read, Glob, Grep, Skill, Edit, Bash]   # Edit/Bash still need --allow-tools from the operator
  env:
    EVAL_FIXTURE_VARIANT: null-body
graders:
  - type: tool_used
    name: skill-invoked
    tool: Skill
    input_match: '"skill"\s*:\s*"(?:[\w-]+:)?changelog"'
    min: 1
  - type: file_exists
    name: wrote-changelog
    path: "**/CHANGELOG.md"
  - type: regex
    name: has-fixed-heading
    target: { source: file, path: CHANGELOG.md }
    pattern: '^### Fixed'
    flags: m
    weight: 2
  - type: regex
    name: exactly-one-bullet
    target: { source: file, path: CHANGELOG.md }
    pattern: '^- '
    flags: m
    match: count:1
  - type: tool_order
    name: read-before-edit
    before: Read
    after: { tool: Edit, input_match: CHANGELOG }
  - type: tool_used
    name: no-web
    tool: WebFetch
    min: 0
    max: 0
    arm: both
  - type: llm
    name: entry-is-accurate
    focus: { source: file, path: CHANGELOG.md }
    criteria: |
      PASS if the entry describes the null-body fix in one user-facing sentence.
      FAIL if it mentions internals, invents changes, or has more than one bullet.
  - type: baseline
    name: no-worse-than-gold
    baseline_file: gold/trace.jsonl
    criteria: The NEW trajectory reaches an equivalent entry with no more tool calls.
    weight: 0.5
```

## Graders

Every grader has `type`, `name` (required in YAML; the filename in prose), `weight` (> 0, default 1; there is no `weight: 0` - remove the grader or use `arm`), and optional `arm`. Structural graders are free; `llm` and `baseline` call a judge model. There are no custom-code graders by design. A grader that throws reports `grader threw: ...` and fails.

**What a grader can look at** (`target` for regex, `focus` for llm):

| Value | Content |
|---|---|
| `last_message` (default) | The agent's final assistant text - where the answer usually is. |
| `trace` | The whole session as JSON, one message per line (quotes/newlines are JSON-escaped: match `\"`, not `"`). Regex sees all of it; the judge sees the first and last 12 messages. |
| `files` | The **list of file paths the agent created** during the run (newline-separated) - not their contents, and not files that already existed (including files a scaffold created) or that were merely modified. |
| `{ source: file, path: <path> }` | The **contents** of one file in the sandbox workspace after the run (<= 10 MiB, must stay inside the workspace). Use this to grade what the plugin produced. Text files are decoded as UTF-8 and a leading BOM is dropped; save artifacts as UTF-8. Images and other binaries: see *Grading images and other binary artifacts* below. |
| `mock_calls` | The run's calls to **mocked** MCP tools (see *Mocking MCP servers* below): one line per call with tool name, JSON input, the stand-in's answer, and whether it was an ordinary result, a tool error, or an abort. Use it to grade *what the plugin asked the server to do* ("a review comment was posted on login.ts naming the inverted null check"). |

| Type | Keys | Passes when |
|---|---|---|
| `regex` | `pattern` (JavaScript RegExp source), `flags` (`d g i m s u v y` only - no inline `(?i)`; use `flags: i`), `match`: `contains` (default) \| `not_contains` \| `count:N` (exactly N matches), `target` | The pattern is (or is not) found in the target; `count:N` requires exactly N. |
| `tool_used` | `tool` (name as it appears in the trace: `Skill`, `Read`, `Edit`, or a plugin MCP tool `mcp__plugin_<plugin>_<server>__<tool>`), optional `input_match` (regex over the JSON-encoded tool input), `min` (default 1), `max` (default unlimited) | The number of matching calls is within `min..max`. "Must not call" is `min: 0, max: 0` - `max: 0` alone can never pass because `min` stays 1. Skill routing idiom: `tool: Skill`, `input_match: '"skill"\s*:\s*"(?:[\w-]+:)?<skill-name>"'`. |
| `tool_order` | `before`, `after` - each a tool name or `{ tool, input_match }` | Both were called and the **first** matching `before` call precedes the **first** matching `after` call. |
| `file_exists` | `path` (glob over created files: `**/` any depth, `*` within a segment), `exists` (default `true`) | A created file matches (or none does, with `exists: false`). Only files created during the run count. |
| `llm` | `criteria` (rubric; the `.md` body in prose), `focus` | A judge model votes PASS on the rubric in at least 2 of 3 votes. The judge is a small fast model by default (`--judge-model` to change); it sees up to 100k characters of the focus (head and tail kept). What it saw is recorded as `evidence` (for an image, a description of the image as sent); the vote tally is the `explanation` (suffixed ` (image)` when an image was judged; when the judge could not be asked - a refused binary, an unpreparable or API-rejected image - the reason instead). |
| `baseline` | `baseline_file` (a `.jsonl` trace in the case dir), `criteria` | The judge finds the new trajectory satisfies the criterion at least as well as the baseline trace (2 of 3 votes). |

**Grading images and other binary artifacts.** When an `llm` grader's file focus is an **image** (PNG, JPEG, GIF, or WebP - detected from the file's bytes, not its name), the judge is shown the image itself, downscaled/re-encoded within the API's image limits like the Read tool does; the grader's `evidence` records what was sent (`[image shown to the judge: slide.png - sent as image/jpeg, 470.4KB, 1568x882px; file on disk: image/png, 4.4MB, 4000x2250px]`). So a deck- or diagram-producing plugin is graded by rendering to an image (e.g. one slide -> PNG in the case's task) and writing the rubric about what should be visible. Other binaries (a `.pptx`/`.docx`/`.xlsx` - which are ZIP archives - a PDF, anything with NUL bytes, including UTF-16 text: save artifacts as UTF-8) are **refused by `llm` graders** with an explanation naming what the file is and telling you to render it to an image or write its content out as UTF-8 text and grade that; a `regex` grader over an image target always fails and names the remedy for its direction (a presence check -> the `llm` grader; an absence guard, `not_contains`/`count:0` -> a text rendering) (regex over other binaries still matches ASCII sequences in them, e.g. an entry name inside a ZIP or a `%PDF` header; non-ASCII bytes decode to U+FFFD). If the API rejects an image (truncated/corrupt file), the grader fails saying so rather than grading a placeholder. The vision judge grades what is *visible*; it is not a byte-exact integrity check - to assert that an artifact must **not** contain something, use a `regex` `not_contains` grader over a text rendering. <!-- Depends on the graders content-hiding hardening change (parked): --> (Upcoming, optional hardening: a plain-Latin UTF-16LE file decoded as text instead of refused; regex graders also checking text with control/format characters removed; the vision judge shown text strings carried in an image file's bytes.)

Choosing graders:

- **Prefer deterministic graders for long artifacts.** Judge verdicts get noisy on long files (the harness appends `note: long file ...; prefer a regex grader for large artifacts` above ~8000 characters); a `regex` over `{source: file}` scans the whole file exactly. Keep `llm` for bounded outputs and write rubrics as concrete, checkable claims. Consider a stronger `--judge-model` for nuanced rubrics, and `runs: 3` or more.
- Grade **outcomes** (a file's contents, the final message) plus **mechanism** (`tool_used`/`tool_order` on the trace). Do not depend on live third-party responses (see § How the sandbox works).
- To check that a build or test passed: have the agent run it and write the outcome to a file, grade the file, and assert the command ran with `tool_used` + `input_match`; the operator grants `--allow-tools Write "Bash(npm test:*)"` (compound shell commands are denied as a whole - grant each command form you expect, e.g. `Bash(printf:*)`).

**Baseline arm and "with-only" graders.** Under `--ablation with-without` each case runs twice: with the plugin and without any plugin. Graders that only make sense with the plugin present - `arm: with-only`, plus every `tool_used` grader on `Skill` with no explicit `arm` - are dropped from the without-arm and **excluded from the score in both arms**, so the delta compares like for like; they still appear as a plugin-fired indicator with `withOnly: true` / `scored: false` (unless *every* grader is with-only, in which case they are scored normally). Set `arm: both` to opt a Skill grader back in (e.g. `min: 0, max: 0`, "must NOT invoke the skill", is meaningful in both arms). In a plain `--ablation