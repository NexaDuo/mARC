# Advisory SEC-1: HOME inside a checkout lifts the checkout refusal

- Finding: A directory at or above `$HOME` is never a checkout root, even when `$HOME` is inside the repository.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): An interpreter inside that repository can be selected if PATH already points at it. With the Store shortcut, or a `python3` in an empty or relative entry, earlier on PATH, the guard used to ask and now selects it.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: accepted by design in [#609](https://github.com/NexaDuo/mARC/issues/609), noted in [#611](https://github.com/NexaDuo/mARC/issues/611).
