# Advisory SEC-3: a `python3` file symlink is judged by its own location

- Finding: Directory links are resolved, but the `python3` file itself is not followed. After the Store shortcut, or a `python3` in an empty or relative entry, was passed over, such a link is refused, so the guard still asks as before PR #610.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): A link set up by the user can lead to an interpreter that would otherwise be refused.
- Reviewed SHA: `d7c25b6a57eebdbe590bb23533717e09e8666fd6`
- Status: tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
