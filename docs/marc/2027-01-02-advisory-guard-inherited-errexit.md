# Advisory SEC-5: an inherited shell option can skip the `ask`

- Finding: An exported `errexit` option ends the guard early when Python fails.
- File: `core/scripts/read-guard.sh` (PR #610)
- Risk (low): The guard then returns no decision. It takes control of the environment.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
