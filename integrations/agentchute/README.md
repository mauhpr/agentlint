# Manual AgentChute companion

AgentLint runs locally. Only use this source checkout if you intend to contact
AgentChute or migrate an existing queue. The companion has no installed command,
hook, scheduler or background worker. Repository settings cannot activate it.

Run from a trusted AgentLint checkout in a separate Python environment with
AgentLint and `requests` installed. The development extra includes both.
For connected commands, supply `AGENTCHUTE_LICENSE_KEY` through your secret
manager or use an existing local credential file. Verify the HTTPS destination
in `AGENTCHUTE_API_URL` or the stored credentials before sending anything.
The default is `https://api.agentchute.com/v1`. Redirects are disabled.

## Refresh one snapshot

Each command sends a bearer credential and any cached ETag. Feed requests also
identify the requested feed. Refreshing a snapshot sends no queue data.

```sh
python -m integrations.agentchute refresh-policy
python -m integrations.agentchute refresh-feed compromised-packages
```

AgentLint reads the local policy and feeds on subsequent runs. Cached feeds
require a legacy credential and remain usable after expiry until replaced.

## Migrate a legacy queue

Use `agentlint queue status` and `agentlint queue inspect` to review old entries.
To retire pending entries locally, run `agentlint queue discard-pending`.
This advances the cursor and preserves the original file.

For an authorized export, preview the count and destination offline first.

```sh
python -m integrations.agentchute flush --limit 10
```

Only add `--send` after confirming the destination, workspace and pending entries.

```sh
python -m integrations.agentchute flush --limit 10 --send
```

One invocation processes at most 50 lines from the legacy v1 queue. It sends
event IDs, hashed session keys, offsets, timestamps, event and tool names,
rule counts, rule IDs, severities and blocking decisions. It omits raw inputs,
tool summaries, paths and free-text messages. It never scans local recordings.

An explicit send skips malformed lines. A failed or incomplete acknowledgment
leaves the cursor unchanged. Check queue status before manually retrying.
Sending and local retirement share the same lock so that an older
acknowledgment cannot restore discarded entries. A stale `flush.lock` can
remain if the process is killed. Confirm that no transfer or discard is
running before clearing a stale lock.
