# OpenTelemetry Tracing for the Claude API

The Claude SDKs and the Claude API can emit [OpenTelemetry](https://opentelemetry.io/) spans for Messages API requests, tool uses, and Claude Managed Agents sessions, so they show up in the observability backend the user already runs (Datadog, Honeycomb, Grafana Cloud, Langfuse, LangSmith, Braintrust, Arize, Sentry, Splunk, New Relic, PostHog, Databricks, or any OTLP backend). Use it to debug failed or slow requests, track token spend and latency, build evals from real traffic, and see each Claude request inside the application's own traces. Attributes follow the OpenTelemetry GenAI semantic conventions (`gen_ai.*`), so backends that understand them need no extra mapping.

> **Beta.** OpenTelemetry export is in beta. Span names, attributes, SDK options and environment variables can change during the beta, so pin the SDK version to choose when to adopt changes. For current install commands and option names, fetch the pages under "OpenTelemetry" in `shared/live-sources.md`.

**Not this file:** tracing Claude Code itself, the Claude Agent SDK, or Cowork - those have their own monitoring docs on code.claude.com and support.claude.com.

## Contents

| Section | Use it for |
|---|---|
| SDK tracing vs API tracing | Which half the user needs, and what each one can see |
| Content modes and content limits | Whether prompts and responses are exported, and how large a span may be |
| SDK tracing | Install, register a tracer provider, export, configure, streams, self-hosted sandboxes, troubleshooting |
| API tracing | Adding a destination through the Admin API (per-backend values) or the Console, workspaces, connecting API spans to your own traces (`traceparent`), identifying end users (`baggage`), delivery rules, troubleshooting |
| Reading a trace | The span tree of a Messages request and of a Managed Agents session; how to group a session's spans |
| Counting tokens from spans | Which spans to sum so each token is counted once |
| Span reference | Every span with its parent and children, the attributes on every span, token usage attributes; where to look up the rest |

## SDK tracing vs API tracing

Two independent sources. Each works alone; together the API's spans nest under the SDK's span of the same request, in one trace.

- **SDK tracing** - the SDK emits spans **in the application's process**, and the application's own OpenTelemetry exporter sends them. Set up in code. Needs no special permission. Works with every cloud platform's client (Claude API, Claude Platform on AWS, Amazon Bedrock, Google Cloud, Microsoft Foundry).
- **API tracing** - the API emits spans **server-side** and delivers them to a *destination* (an OTLP/HTTP endpoint) that an organization admin adds through the Admin API or the Claude Console. No code change. Covers any client, SDK or not. Claude API and Claude Platform on AWS only: Claude Models on Google Cloud (Anthropic managed) has SDK tracing only.

| What you get | SDK tracing | API tracing |
|---|---|---|
| Messages API and Message Batches API requests (the requests inside a batch get no spans) | Yes | Yes |
| Sessions API (Managed Agents) requests | Yes | Yes |
| Token usage | Yes | Yes |
| Each model request inside one API request | No | Yes |
| Managed Agents turns | No | Yes |
| Server tools and MCP connector tools the API runs | No | Yes |
| Client tools run by a tool runner | Yes | No |
| Tools in a Managed Agents self-hosted sandbox | Yes | No |
| Other API requests (file uploads, model list, ...) | Yes | No |

Both need a backend that receives OTLP: one the user already runs, a vendor they sign up for, or a local one such as Jaeger. For a Managed Agents user who has none, the Console session viewer (`shared/managed-agents-events.md`) shows each session's transcript, tool calls, tokens and cost with no setup; suggest it first, and OpenTelemetry once they want traces in their own backend.

Recommend both, since together they give the full picture. A request that names neither half ("add OpenTelemetry", "trace the Claude API") means both, unless a case below applies: set up SDK tracing and, in the same reply, offer setting up Claude API tracing, saying what it adds and what you need from the user ("What it needs" under API tracing). Recommend SDK tracing alone when the user can't get an organization admin to add a destination, or when they run on Amazon Bedrock, Vertex AI, Claude Models on Google Cloud (Anthropic managed) or Foundry; API tracing alone when they cannot change the client (raw HTTP, another language's client, third-party tools). When you report back, say which of the two is set up and which isn't.

Before setting up each half, check what the user already has, read-only: for the SDK, "0. Check what the application already has"; for the API, whether an `ant` profile is signed in to the application's organization with the `org:admin` scope, and if one is, which destinations that organization already has (step 3's list, run with that profile).

## Content modes and content limits

Each SDK client and each destination has a **content mode**:

- **Metadata only** (`metadata_only`; the default) - identifiers, timing, status, token counts, and text the developer chose (agent and tool names and descriptions, MCP server names).
- **Full content** (`content`) - everything above plus model prompts and responses. Needed to read conversations from spans, see why a run failed, or build evals from traces. The Span reference page (`shared/live-sources.md` -> OpenTelemetry) marks which attributes exist only in this mode.

Things to tell the user before they turn Full content on:

- The backend stores that content under **its own** access and retention settings. Check they meet the organization's requirements.
- If the organization has a HIPAA, FERPA, or K-12 data-handling restriction with Anthropic, destinations export metadata only, whatever their content mode. SDK spans are not affected by that restriction.
- Zero data retention does not limit the content mode. For Messages API requests the API holds exported content only in memory while delivering it. (API tracing is ZDR-eligible only for features that are themselves ZDR-eligible - the Messages API, not Managed Agents - and not for Covered Models.)
- An image or document in a prompt or response is exported as its type only, never its data.
- If Anthropic's safeguards withhold content from a response, the API's spans don't include that content either.
- A conversation ID (`conversation_id` option) is exported in **both** modes - never put personal data or secrets in it.

**Content limits.** Each span has a content limit. Over it, the SDK or the API shortens the content and sets `anthropic.content.truncated` to `true`. On a request's span the system prompt and the **earliest** messages are removed first, so the latest messages are kept; on a tool span, whole blocks are removed from the end of the result.

- Default: 0.75 MB per span, in the SDK and for a **Custom** destination in the Console. That fits a request filling a 200k-token context window with English text while staying under the 1 MB request limits common in backends and proxies. A request that fills a 1M-token window is about 4 MB, so the default truncates it.
- For a listed backend, the Console pre-fills **Maximum content size** with a size that backend accepts. Over the Admin API nothing is pre-filled, so set `traces.max_content_bytes` from the table in "Add a destination with the Admin API". With no value, the API sends up to 8 MiB per span.
- Raise or remove the limit when the backend accepts larger payloads and whole prompts matter; lower it when the backend or a proxy in front of it rejects large requests.

## SDK tracing

### 0. Check what the application already has

- An OpenTelemetry setup that already registers a tracer provider (`TracerProvider`, `NodeTracerProvider` or `@opentelemetry/sdk-node`, `SdkTracerProvider`, `sdktrace.NewTracerProvider` or `otel.SetTracerProvider`, `OpenTelemetry::SDK.configure`, `Sdk.CreateTracerProviderBuilder`, `Sdk::builder`, an auto-instrumentation launcher, or a vendor agent). If there is one, reuse it: skip installing the OpenTelemetry SDK and console exporter, don't register a second provider, and in C# add `com.anthropic.sdk.csharp*` to its sources. The Claude SDK uses the registered provider, so the SDK calls stay the same.
- An instrumentation package that patches the Claude SDK to trace its calls (an OpenTelemetry or vendor instrumentation for Anthropic). With one installed, each request would appear twice, so turn the SDK's own tracing off (its OpenTelemetry option, such as `open_telemetry=False` in Python, or `ANTHROPIC_OPEN_TELEMETRY=false` for the clients that read 