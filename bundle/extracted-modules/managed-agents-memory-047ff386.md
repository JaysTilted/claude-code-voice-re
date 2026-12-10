# Managed Agents - Multiagent Sessions

A coordinator agent can delegate to other agents within one session. All agents **share the container and filesystem**; each runs in its own **thread** - a context-isolated event stream with its own conversation history, model, system prompt, tools, MCP servers, and skills (from that agent's own config). Threads are persistent: the coordinator can send a follow-up to a subagent it called earlier and that subagent retains its prior turns.

The SDK sets the `managed-agents-2026-04-01` beta header automatically on all `client.beta.{agents,sessions}.*` calls; no additional header is required for multiagent.

---

## When to use it - start with `self`, then add cheaper workers

**If the agent's work splits into independent pieces** - several sources to research, many files or records to process, anything shaped like "look into N things, then summarize" - or one piece would fill its context with reading, **use a multiagent session instead of one long single-threaded loop.** Each delegated piece runs in its own thread with a fresh context window, threads run in parallel in the same container, and only each subagent's report comes back, so the coordinator's context stays small. There is no orchestration code to write: the coordinator is given delegation tools automatically and decides when to use them, and your client still creates one session and reads one stream. Give every such agent dynamic workflows as well, with a `system` prompt line saying when to start a workflow run: a run handles work with many pieces, such as hundreds of documents, better than a roster - see § Dynamic workflows below.

**Not for one question at a time.** An agent that answers questions or solves problems one at a time (Q&A over documents, a tutoring solver, a support agent) works out each answer itself: no roster of extra solvers, checkers, voters or auditors that redo or grade the same answer, and no client-side second pass - a re-check loop, another session or another model call - that checks it, votes on it or asks for another answer. This holds however strongly the request stresses accuracy; each extra pass multiplies the cost of every answer. A check in your own code that calls no model - such as confirming each cited quote appears word for word in the source - is fine, and so is sending an answer that fails it back to the same session a few times at most. For accuracy, give the agent the documents and tools it needs, tell it in its `system` prompt to check its own work before it replies, and raise its effort above the model's default (`model: {"id": ..., "effort": ...}` - `shared/managed-agents-core.md` § Effort on the agent model); on {{FABLE_NAME}} and {{MYTHOS_NAME}}, go above `high` only where a gain is measured. An advisor the agent consults mid-turn (§ Advisor) is a separate choice, not an extra pass. If the user explicitly asks for a checker, build it and say what it adds to the cost of every answer. A roster or a workflow run is for a question whose work splits into independent pieces: if one question needs many sources or files read, delegating that reading to copies of the agent is still fine (Step 1, but with `workflows: {"type": "disabled"}` and without Step 1's run sentence in the `system` prompt). Only a question that spans hundreds of documents keeps workflows on. This exception is for one agent delegating a question's reading to itself: a team of helpers or specialists that the user asks for is a team, with workflows on, even when it works on one item at a time.

**Step 1 - the smallest useful roster is the agent itself.** Add a `multiagent` block whose only roster entry is `{"type": "self"}`. The coordinator can then hand self-contained sub-tasks to copies of itself - same model, system prompt, and tools, minus the ability to delegate further - and combine what they report. Workflows stay on, so its `system` prompt also says when to start a workflow run (§ Dynamic workflows).

```python
agent = client.beta.agents.create(
    name="Research assistant",
    description="Researches a question end to end. A copy can be spawned to own one well-scoped sub-question.",
    model="{{OPUS_ID}}",
    system="You are a research assistant. When a request splits into independent sub-questions, delegate each to a copy of yourself, one self-contained task per copy, then verify and combine their reports. When a request needs dozens of sources read, start a workflow run that reads them in parallel and combines the findings.",
    tools=[{"type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": True} for n in ("web_fetch", "web_search")]}],  # research needs the web
    multiagent={"type": "multiagent_20261001",
                "subagents": {"type": "enabled", "predefined_agents": [{"type": "self"}]},
                "workflows": {"type": "enabled"}},
)

session = client.beta.sessions.create(
    agent=agent.id, environment_id=env.id,
    budget={"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}},  # $25.00 cap, runs included
)
```

**Step 2 - move the reading-heavy work to a cheaper model.** Delegated research work is mostly searching, reading, and extracting: many input tokens, little hard reasoning. Create a second agent on a smaller current-generation model ({{HAIKU_NAME}}, or {{SONNET_NAME}} when the worker needs more judgment) with a narrow `system` prompt and only the tools it needs, and list it next to `self`. A roster entry is only a reference: the worker runs on its own `model`, `system`, and `tools`, and its tokens are billed at its own model's rates. The large model spends its tokens on planning, checking, and synthesis; the small model does the bulk reading.

```python
worker = client.beta.agents.create(
    name="Web researcher",
    description="Fast, low-cost, read-only researcher. Give it one well-scoped question; it searches, reads, and reports findings with sources.",
    model="{{HAIKU_ID}}",
    system="Answer exactly the question you are given. Search and read as much as you need, then report concise findings with a source URL or file path for every claim.",
    tools=[{
        "type": "agent_toolset_20260401",
        "default_config": {"enabled": False, "permission_policy": {"type": "auto"}},
        "configs": [{"name": n, "enabled": True} for n in ("read", "glob", "grep", "web_fetch", "web_search")],
    }],
)

lead = client.beta.agents.create(
    name="Research lead",
    description="Plans and synthesizes research. A copy can be spawned to own one large sub-analysis.",
    model="{{OPUS_ID}}",
    system="Plan the work. Delegate each independent, reading-heavy question to Web researcher, one self-contained task per spawn, several in parallel. When there are more questions than a few spawns can cover, start a workflow run that gives each to Web researcher. Keep verification and the final synthesis for yourself; spawn a copy of yourself only for a sub-analysis that needs your full capability.",
    tools=[{"type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": True} for n in ("web_fetch", "web_search")]}],  # the lead verifies sources itself
    multiagent={"type": "multiagent_20261001",  # reading goes to the cheaper worker, in threads and in runs
                "subagents": {"type": "enabled", "predefined_agents": [worker.id, {"type": "self"}],
                              "inline_agents": {"type": "disabled"}},
                "workflows": {"type": "enabled", "predefined_agents": [worker.id],
                              "inline_agents": {"type": "disabled"}}},
)
```

**Step 3 - add dedicated specialists.** When the sub-tasks call for different skills, give each its own agent - its own model, a narrow `system` prompt, and only the tools it needs - and roster them by ID next to `self`. Here the lead makes a change itself, sends the same review brief to several read-only reviewer threads for independent passes (one rostered agent can be spawned many times), and hands a test writer a self-contained brief; it then de-duplicates the findings, checks each against the code, and keeps the fix and the summary for itself.

```python
reviewer = client.beta.agents.create(
    name="Concurrency reviewer",
    description="Read-only reviewer for race conditions, deadlocks, lost updates, and retry/idempotency bugs. Give it the changed file paths and the invariants that must hold; it reports findings with file:line evidence. Spawn several on the same change for independent reviews.",
    model="{{SONNET_ID}}",
    system="Review only the files you are pointed at. Look for concurrency bugs: unsynchronized shared state, lock ordering, non-atomic read-modify-write, retries without idempotency. Report each finding as file:line, the interleaving that triggers it, and a suggested fix; say plainly if you found none.",
    tools=[{"type": "agent_toolset_20260401", "default_config": {"enabled": False, "permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": True} for n in ("read", "glob", "grep")]}],
)
test_writer = client.beta.agents.create(
    name="Test writer",
    description="Writes and runs tests. Give it the module path, the behavior to pin down, and the test command; it adds test files, runs them, and reports results with output.",
    model="{{SONNET_ID}}",
    system="Write focused tests for the behavior you are given, run them with the command you are given, and report pass/fail, the relevant output, and the paths of files you added. Do not edit non-test code; if the code under test looks wrong, report that instead.",
    tools=[{"type": "agent_toolset_20260401", "default_config": {"enabled": True, "permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": False} for n in ("web_fetch", "web_search")]}],
)
lead = client.beta.agents.create(
    name="Engineering lead",
    description="Plans and makes code changes and integrates specialist reports. A copy can be spawned to own one independent change.",
    model="{{OPUS_ID}}",
    system="Make the change yourself. Then, in parallel, send the changed paths and invariants to three Concurrency reviewers and the module path and test command to Test writer. When the change touches more files than three reviewers can cover, start a workflow run that gives each file to a Concurrency reviewer instead. Merge and de-duplicate the reviewers' findings, check each against the code before acting on it, fix, and have Test writer re-run. Keep design decisions and the final summary for yourself.",
    tools=[{"type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": False} for n in ("web_fetch", "web_search")]}],
    multiagent={"type": "multiagent_20261001",  # only the listed agents, no inline ones
                "subagents": {"type": "enabled", "predefined_agents": [reviewer.id, test_writer.id, {"type": "self"}],
                              "inline_agents": {"type": "disabled"}},
                "workflows": {"type": "enabled", "predefined_agents": [reviewer.id],
                              "inline_agents": {"type": "disabled"}}},
)
```

The same shape fits a pipeline of different specialists: a fast document extractor (for example on {{HAIKU_NAME}}) that writes one JSON file per input document, a verifier that checks each file against its source, and a lead that applies the corrections and writes the final table to `/mnt/session/outputs/`. Put the input and output paths in every task: threads share the container's filesystem, not each other's conversation.

- **Good fits:** parallel research across sources; reading large amounts of material without filling the coordinator's context; specialists with narrow prompts and tool sets rather than one agent carrying every tool. **Poor fit:** a small single-step task - every delegation costs a round-trip and a re-briefing.
- **Write `name` and `description` for the coordinator to read.** The coordinator chooses whom to spawn from each roster entry's name and description (the `self` entry is listed under the coordinator's own name), so say what each agent is good at and what to hand it. Names must be unique across the roster; don't name an agent `self`.
- **Say how to delegate in the coordinator's `system` prompt** - what to hand off and to whom, how many at once, what to keep for itself, and what is too small to be worth delegating (the *Delegating to subagents* sample prompt in `shared/model-migration.md` is a starting point). Subagents see none of the coordinator's conversation, so each task must carry the paths, constraints, and report format it needs. Spawning returns immediately; the subagent's report arrives in a later coordinator turn.
- **Web tool domain lists layer, never widen.** A roster agent's `web_search` / `web_fetch` calls are bound by its own `allowed_domains` / `blocked_domains`, by those of every agent that called it, and by the coordinator's current lists (allow-lists intersect, block-lists union). Keep each roster agent's allow-list inside the coordinator's - disjoint lists leave the tool present but every call fails `url_not_allowed`. See `shared/managed-agents-tools.md` § Web search & web fetch settings.
- **Dynamic workflows on every team.** Workflows are on by default on this type; keep them on and say in the `system` prompt which tasks start a workflow run, for work like reviewing hundreds of documents, cross-checking many sources, or repeating the same step across many items - see § Dynamic workflows below.
- **Limits:** up to 20 roster entries (at most one `self`; each rostered agent can be spawned many times), one level of delegation (a roster member must not have its own `multiagent`), and at most 25 child threads per session, idle ones included - archive finished threads if a long session needs more (see *Interrupting and archiving threads* below).

The sections below are the reference for rosters, threads, events, and client-side handling; the platform guide is `https://platform.claude.com/docs/en/managed-agents/multiagent-orchestration.md`.

---

## Declare the roster on the coordinator

`multiagent` is a **top-level field** on `agents.create()` / `agents.update()` - **not** a `tools[]` entry. Its type is `multiagent_20261001`; `subagents.predefined_agents` lists up to 20 roster entries. Dynamic workflows are on unless `workflows` is `{"type": "disabled"}`; write `{"type": "enabled"}` and add the `system` prompt line that says when to start a run, unless the user has said not to use workflows or asked to keep the agent's cost down (§ Dynamic workflows). The roster is resolved from the coordinator's config, so `sessions.create()` needs nothing for it; with workflows on, give the session a budget (`shared/managed-agents-core.md` § Session budgets).

```python
orchestrator = client.beta.agents.create(
    name="Engineering lead",
    model="{{OPUS_ID}}",
    system="You coordinate engineering work. Delegate code review to the reviewer and test writing to the test agent. For a change across many files, start a workflow run that reviews them in parallel.",
    tools=[{"type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "auto"}},
            "configs": [{"name": n, "enabled": False} for n in ("web_fetch", "web_search")]}],
    multiagent={
        "type": "multiagent_20261001",
        "subagents": {
            "type": "enabled",
            "predefined_agents": [
                reviewer.id,                                            # bare string - latest version
                {"type": "agent", "id": test_writer.id, "version": 4},  # pinned version
                {"type": "self"},                                       # the coordinator itself
            ],
            "inline_agents": {"type": "disabled"},                      # only the listed agents
        },
        "workflows": {"type": "enabled", "predefined_agents": [reviewer.id],
                      "inline_agents": {"type": "disabled"}},           # runs use the reviewer too
    },
)

session = client.beta.sessions.create(
    agent=orchestrator.id, environment_id=env.id,
    budget={"type": "limit", "max_list_cost": {"amount": "2500", "currency": "USD"}},
)
```

| Roster entry | Shape | Notes |
|---|---|---|
| String shorthand | `"agent_abc123"` | References the latest version of a stored agent. |
| Agent reference | `{type: "agent", id, version?}` | Omit `version` to pin the latest at coordinator save time. |
| Self | `{type: "self"}` | The coordinator can spawn copies of itself. |

An advisor is not a roster entry: it is the `advisor` member (§ Advisor). `subagents.inline_agents` (on by default) also lets the agent delegate to agents it defines itself, which run on the coordinator's model with all its tools. When the roster is there to pin cheaper workers or narrow tool sets, set it to `{"type": "disabled"}` to keep the agent to the listed ones, and, when workflows are on, do the same under `workflows`, listing those workers in `workflows.predefined_agents`.

If the session was created with `agent_with_overrides` (see `shared/managed-agents-core.md` -> Override agent configuration for a session), those overrides apply to the **coordinator and its `self` copies**. Roster agents referenced by ID always use their own as-created configuration - overrides do not propagate to them.

The coordinator's thread receives delegation tools for working the roster: `list_agents` (see the roster) and `send_to_agent` (task or message a member). Up to **20 unique agents** in the roster; the coordinator may spawn **multiple copies** of each. **One level of delegation only** - and it is enforced rather than silently flattened: rostering an agent that itself has `multiagent` set (`multiagent_20261001` or the older `coordinator`) fails the create or update with a validation error.

**Inference geo pins must be roster-uniform.** When agents pin an inference geography (`model.inference_geo` - see `shared/managed-agents-core.md` § Pinning inference geography), the coordinator's pin and every roster member's must all be the same value or all be unset. A mismatched roster is a 400 validation error, both when the agent is saved and when a session-create `model` override changes any of the pins.

**Moving off the `coordinator` type.** The older `coordinator` type (`{"type": "coordinator", "agents": [...]}`) delegates only to the agents it lists and can't start workflow runs. To move an agent off it, send the whole block in one `agents.update()`:
- the `multiagent_20261001` type, with the `agents` entries as `subagents.predefined_agents` (same forms), an advisor entry as `advisor: {"type": "enabled", "model": ...}`, and `workflows: {"type": "enabled"}`, unless the user has said not to use workflows or asked to keep the agent's cost down (send the `system` prompt line that says when to start a run in the same update, and tell the user as § Dynamic workflows says);
- `subagents.inline_agents: {"type": "disabled"}`, to keep it to the listed agents as before, and, when workflows are on, the same under `workflows`, listing those agents in `workflows.predefined_agents`;
- if the advisor was the only entry, `subagents` and `workflows` both `{"type": "disabled"}` instead: that agent does its own work.

A change of type replaces the whole block, so a member you leave out takes its default; existing sessions keep the old block.

**If creating or updating an agent fails with 400 `multiagent.type: must be "coordinator"`**, the beta header the code sends doesn't accept the newer type (research-preview and frontier headers don't). **If it fails with `Extra inputs are not permitted` on the `multiagent` field itself** (not on an entry inside it), the organization doesn't have the newer type yet. In either case, don't drop or swap a beta header the code sends: a frontier header can't be swapped for the standard one, and a research-preview header turns 