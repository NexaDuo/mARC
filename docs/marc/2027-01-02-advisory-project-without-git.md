# Advisory SEC-2: a project without `.git` is protected only at its start directory

- Finding: Without `.git`, only the start directories themselves are refused, not what is below them.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): An interpreter in a subdirectory of such a project can be selected if PATH already points at it. With the Store shortcut, or a `python3` in an empty or relative entry, earlier on PATH, the guard used to ask and now selects it.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: accepted by design in [#609](https://github.com/NexaDuo/mARC/issues/609), noted in [#611](https://github.com/NexaDuo/mARC/issues/611).
