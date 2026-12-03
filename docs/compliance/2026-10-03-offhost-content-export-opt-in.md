# Decision: off-host content export is fail closed, with an explicit opt-in

Decided 2026-09-27 (v0.2 plan § 5 Phase 2), implemented,
recorded 2026-10-03.

## Decision

When an OTLP trace destination is not loopback and content stamping is on,
startup raises `MisconfiguredEnvironmentError` unless
`SAMANTHA_ALLOW_OFFHOST_CONTENT` is set to an explicit truthy token
(`1`, `true`, `yes`, or `on`; anything else, including unset and empty,
is not an opt-in).

Content stamping means `gen_ai.prompt` or `gen_ai.completion`. Each has a
default-on switch: `SAMANTHA_STAMP_PROMPT` and `SAMANTHA_STAMP_COMPLETION`.

One policy covers every exporter. `configure_otel` checks the effective
destination (`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` wins over
`OTEL_EXPORTER_OTLP_ENDPOINT`) and passes it to the exporter explicitly.
The replay Langfuse exporter checks the endpoint derived from
`langfuse_base_url`, including a value passed directly to the function,
which bypasses the import-time check in `config.py`. Loopback detection
accepts only `localhost` and loopback IP literals, so a name such as
`127.example.com` or a schemeless `host:4318` counts as off-host.

## Why the lab sets the opt-in

The lab corpus is synthetic, and the tailnet Langfuse host is
operator-controlled. Prompt and completion text sent there contains no
real patient data. The lab therefore sets `SAMANTHA_ALLOW_OFFHOST_CONTENT=1`
when it exports to that host (the operator step in v0.2 step 2.3).

## What the opt-in covers

It permits `gen_ai.prompt` and `gen_ai.completion` to leave the host for a
non-loopback OTLP destination. It does not change what is hashed in the
signed receipt, and it does not relax the PHI-boundary decision: `order_id`
remains a pass-through (a synthetic LIS identifier, not a HIPAA Safe
Harbor element), while `patient_name` and `patient_sex` stay stripped and
`event_data_hash` stays hashed.

## Alternative to the opt-in

Disable both stamps (`SAMANTHA_STAMP_PROMPT=0` and
`SAMANTHA_STAMP_COMPLETION=0`). An off-host destination then starts without
the opt-in, since no content leaves.

## Operational behavior

- The opt-in is logged as a WARNING at every startup (and every replay
  export run), naming which attributes will leave the host.
- A real-data deployment that points at an off-host destination without the
  opt-in fails closed at startup. The error names the variable that
  supplied the endpoint, never the URL (it can carry credentials).
- Production use of the opt-in with real data is not endorsed by this note.

## References

- v0.2 plan § 5 Phase 2 (decision 2026-09-27, F21)
- R1 in [production-hardening-recommendations.md](production-hardening-recommendations.md)
