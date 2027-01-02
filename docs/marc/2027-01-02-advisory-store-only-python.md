# Advisory REV-3: Store-only Python users lose the non-guard hooks

- Finding: The Microsoft Store shortcut directory is always refused, including when its shortcut would start a working interpreter.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): Where it is the only Python, the other hooks do not run. The guard already refused it.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: accepted by design in [#609](https://github.com/NexaDuo/mARC/issues/609).
