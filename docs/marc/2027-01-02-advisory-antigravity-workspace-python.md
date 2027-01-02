# Advisory SEC-8: Antigravity hooks cannot recognise a Python inside the workspace

- Finding: Antigravity sends the workspace only on stdin, so the shell cannot refuse a Python inside it. With the Store shortcut first on PATH, the hooks used to fail and now continue to the next Python.
- File: `core/hooks/agy-hook.sh` (PR #610)
- Risk (low): An interpreter in the workspace can run if PATH already points at it. No permission decision is involved.
- Reviewed SHA: `50d7101626d38efa9bc3ea5da941f7a682a8d536`
- Status: tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
