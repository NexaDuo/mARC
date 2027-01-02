# Advisory SEC-9: a hard link to a Python of the checkout is not recognised

- Finding: A hard link or bind mount outside the checkout is the same file with an ordinary path, so the location checks accept it. With the Store shortcut, or a `python3` in an empty or relative entry, first on PATH, the guard used to ask.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): The user must have created the link or mount and put it on PATH.
- Reviewed SHA: `50d7101626d38efa9bc3ea5da941f7a682a8d536`
- Status: tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
