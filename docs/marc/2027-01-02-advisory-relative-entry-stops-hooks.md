# Advisory REV-10: a local `python3` can stop the other hooks

- Finding: If an empty or relative PATH entry with a `python3` comes before a system Python that is a file link, and no other acceptable Python follows, the hooks that are not guards do not run.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): Token guard and telemetry stop without a message. The read guard still asks.
- Reviewed SHA: `6c2e9605dd538618c012380a36a4f808040ae515`
- Status: accepted for PR #610, tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
