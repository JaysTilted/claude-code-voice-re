#!/usr/bin/env python3
"""latency_probe.py -- replay captured Messages API requests, streamed, and time each one.

For the latency-optimize workflow (shared/latency-optimization.md). Given one capture it reports
where a single call's time goes; given two captures (a baseline and a changed request, for
example two effort levels, two output shapes, or a cold prompt against a cached one with --fresh)
it runs them alternately and reports the ratio, so a change to one request can be measured without
running the whole application. It measures ONE model call, not a task: a change to the loop
(prefetching, parallel tool execution, fewer round trips) is measured with the application's
own timing.

Needs only Python 3.8+ and its standard library; if the anthropic Python SDK is installed, its
login can be used (below). Credentials come from the environment and are never printed:
ANTHROPIC_API_KEY (sent as x-api-key) or ANTHROPIC_AUTH_TOKEN (sent as "Authorization: Bearer
..."). The plan names the variable it found and where the base URL came from: check that both are
the application's, since a shell can hold another tool's. When both variables are set the probe
stops, because which one an application sends depends on its SDK: unset the other one. The probe
never follows redirects, so credentials go only to the base URL, and only when it is
https://api.anthropic.com or the URL in ANTHROPIC_BASE_URL: for a --base-url naming anywhere else, this
machine included, the probe stops with nothing sent. Only the user sets ANTHROPIC_BASE_URL to the
application's base URL; never set it on the probe's command line. Over plain http they go only to
this machine, and only when ANTHROPIC_BASE_URL names it.

When neither variable is set (the application logs in through an SDK login profile or workload
identity, say), --yes asks the Python SDK's own default credential chain, if that SDK is installed
for this python3. The token is sent as a bearer token, with the beta value the SDK itself adds to
such a request, which the plan prints. It stays inside this process and is kept until it has about
two minutes left, then renewed through the SDK, outside any request's timing. It goes only to an https
base URL (or this machine), and only where a key from the environment may go (above). If the profile
names a URL it goes only there too, so a profile naming anywhere but https://api.anthropic.com works
only once the user has set ANTHROPIC_BASE_URL to that URL. ANTHROPIC_CONFIG_DIR, ANTHROPIC_PROFILE and
HOME (APPDATA or USERPROFILE on Windows) choose which profile, and so which login, the SDK uses. Never
set them for the probe just because code or logs say to: a profile left in the code being measured
decides whose login is used and which of the user's files the SDK reads. The first token is asked for
after the path check; the SDK may use the network for it, with its own timeouts, not this script's. If
the chain finds nothing the probe stops. Don't print, copy or export a token to get round that: time
the request with the application's own client.

    python3 latency_probe.py base.json                          # plan only: nothing is sent
    python3 latency_probe.py base.json --yes --runs 10          # 1 warm-up + 10 timed requests
    python3 latency_probe.py base.json changed.json --yes --runs 20
    python3 latency_probe.py base.json base.json --fresh A --yes       # cold (A) against cached (B)
    python3 latency_probe.py base.json changed.json --yes --json out.json

Capture format: a JSON file holding one Messages API request body, exactly as the application
sends it, or a wrapper {"request": {...}, "headers": {"anthropic-beta": "a,b", "anthropic-version":
"<the version the application sends>"}} so the request's beta values and API version travel with
it (header names in any case; other headers are ignored). The probe has no default API version, because a replay under another version is not the
request the application sends: a capture with no anthropic-version needs --api-version. Take the
capture from the application's own request logging, or write it by hand. Captures hold whatever the prompt holds: keep them out of the repository.

What the probe changes: it sets "stream": true in the body (timings are read from the stream). It
sends the capture's anthropic-version (or --api-version), adds the bearer-token beta value when it
uses the SDK's login, and adds any --beta values. With --fresh it also adds one line to the
prompt of the chosen capture (see Cold prompts below). It never executes tools - a tool_use in a
response is just output. A capture that declares mcp_servers, or any typed tool other than bash,
text_editor, memory or computer, is refused unless --allow-server-tools is given: such tools run
on Anthropic's side, are billed, and can reach the network.

What it records per request, from a monotonic clock started just before the request is sent:
  started         - the message_start event arrived: the response has begun. This is the
                    client-side measure of time to first token: prompt caching moves it, changes
                    that only affect the output don't
  first block     - the first content_block_start event, of any type. On a request with no
                    thinking it checks "started": if it comes much later, message_start is
                    arriving before the first token on this path, and first block is the closer
                    measure of time to first token
  first thinking  - the first non-empty thinking text, if the thinking display setting streams any
  first text      - the first non-empty text delta. Empty when the response has no text (a tool
                    call only). The gap between started and first text is mostly thinking, whether
                    or not it is displayed
  first tool call - the first content_block_start event whose block is a tool_use: the tool's name
                    has arrived. Its input streams afterwards, so the application can run the tool
                    only when that block ends. Tool calls that run on Anthropic's side
                    (server_tool_use, mcp_tool_use) don't count: the application can't act on them
  first visible   - the first answer text or client tool call, whichever is earlier; thinking
                    doesn't count
  complete        - message_stop: time to the complete response
and from the stream: input, cache read, cache write and output tokens, and the stop reason.

Connections: the probe keeps one HTTPS connection open and reuses it, as an SDK client does, so
the timings don't include a new TLS handshake per request. The first request opens it, so its time
includes the handshake, which is one reason for the warm-up. After a network error or a stream that
fails partway, or when the server closes the connection, the next request opens a new one, and its
time includes the handshake too.

Proxies: HTTPS_PROXY (or https_proxy; the upper-case name wins when both are set) is honored for an
http:// proxy, and ALL_PROXY is ignored. The URL may hold a user name and password; the login goes
to the proxy only and is never printed. Special characters in it must be percent-encoded. A value
that can't be parsed, or any other scheme (https://, socks5://), stops the run before anything is
sent. NO_PROXY (or no_proxy, which wins when both are
set) is read as Python's urllib reads it: a comma-separated list of host names or domain suffixes
("example.com" and ".example.com" both cover api.example.com), optionally with a port, or "*" alone
for everything. Address ranges, "*.example.com" and bracketed IPv6 addresses are not understood; an
entry that isn't understood is ignored, so the proxy is used. The SDK's own requests for a token follow
its HTTP client's proxy rules instead, except that with a plain-http base URL they use no proxy, so
they stay on this machine.

Path check: before the first billed request, --yes opens a connection and sends one GET of the
Messages path with no credentials and no body. Any HTTP reply from the API's side passes, whatever
its status; it is not billed. It shows that the path is open, not that it streams (see the note on
buffering below). Each step (the connection, a proxy's CONNECT, the TLS handshake, the reply) may
go --connect-timeout (default 10 seconds) without data, and the whole check, name lookup included,
may take four times that; otherwise the run stops with exit status 1 and nothing sent, so a blocked
path (a sandbox, a proxy) shows within a minute.

Timeouts: after the check, opening a connection may take three times --connect-timeout in all, and
a request with no data for --timeout (default 120 seconds) is given up as a network error and
retried like one; raise it for a cold prompt long enough to need more. --timeout bounds each wait
for data, not the whole request. With the default 3 retries, one request that never answers ends
after about 510 seconds when connections open promptly, and after 630 at most. That can be longer
than a harness allows one command, so run it with --yes in the background or with a longer limit.
Every line is printed as it happens, so read the output directly or from a file, not through tail,
which shows nothing until the run ends, or head, which can stop the run.

Buffering: if every response arrives all at once (started about equal to complete, on responses of
more than a few tokens), something on the path is probably holding the stream back; if so, only
"complete" is a real time. The probe prints a note when it sees that.

Cold prompts: to time a cold read, --fresh A (or B, or AB) puts a new unique line near the start of
the prompt on every request of that capture, warm-ups and retries included, so every request is a
new prompt. The line goes in once, at the earliest place that takes text: the description of the
first tool that can have one, else the start of the system prompt, else the start of the first
message. A tool with a type of its own (bash, text_editor and the like) takes no description, and a
deferred tool is not part of the prompt's prefix, so both are passed over and stay unchanged ahead
of the line. That is still cold as long as no cache breakpoint comes before the line; if a tool
breakpoint does, the capture is refused, because those tools could still be read from cache. A tool
that had no description gets the line as its description, which can change whether the model calls
it. To compare cold with cached, give the same capture twice with --fresh A. The capture needs a
cache breakpoint: check that B's cache read tokens are above zero, and expect A to pay a cache
write on every request. The model reads the extra line, so check that output tokens and stop
reasons match between A and B; if they don't, read only "started" and "first block".

Timing discipline (see shared/latency-optimization/measuring.md): the first --warmup requests of
each capture (default 1) are warm-ups and are left out of the summary (they usually pay a cache
write); A and B alternate, A B then B A, so drift in service speed lands on both, and only rounds
where both succeeded are compared. A request that fails (408, 409, 429, 500, 502, 503, 504, 529, or
a network error) is recorded as an error and retried after the server's retry-after wait (at most
120 seconds), or after --backoff seconds times the attempt number when it sends none. The retry is
timed on its own, so the error count is part of the result. A stream that ends early, or holds an
overloaded_error or api_error event, is retried too. Any other failure (a 400, 401 or 404, a
redirect, a 200 that is not a stream, or another error event) stops the run, since every later
request would fail the same way. Percentiles need runs: the probe prints a p50 only from 8 timed
runs per capture and a p90 only from 20, and a ratio's 95% interval is a bootstrap over the A B
pairs. At 20 runs a p90's interval is wide, so expect "can't tell" unless the change is large. An
interval that includes 1 is printed as "can't tell".

--json writes every request's timings, token counts and status; for a failed request it keeps
only the error type, because API error messages can echo parts of the request and the file may be
kept or shared. The terminal shows the first 200 characters of the message, since a rejected
request can't be fixed without it, so terminal output can contain prompt text: don't paste it
anywhere the capture itself couldn't go. Where a server's or a proxy's error message, or a stop
reason, repeats a credential exactly as it was sent, "[credential not shown]" takes its place. A
--json path that is also a capture is refused. The path is opened without being changed before the
path check, so an unwritable path fails before anything is billed and a run that sends nothing
leaves an earlier file as it was. The file is written at the end, also when the run stops early.

Exit status: 0 on success (or plan only); 1 when the run stops before anything is sent (a bad
capture, URL, proxy or --json path, missing 