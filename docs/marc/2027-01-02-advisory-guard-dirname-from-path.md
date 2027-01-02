# Advisory SEC-4: the guard locates itself with `dirname` from PATH

- Finding: The guard finds its own directory with an external command before any check.
- File: `core/scripts/read-guard.sh` (PR #610)
- Risk (low): The Python refusal does not contain an untrusted PATH entry set by the user's environment.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
