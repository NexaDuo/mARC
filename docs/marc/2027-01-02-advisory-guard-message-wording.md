# Advisory REV-11: the guard message assumes a shortcut

- Finding: The advice for a linked Python says "before the shortcut" even when there is none.
- File: `core/scripts/read-guard.sh` (PR #610)
- Risk (low): Misleading text only; the decision is not affected.
- Reviewed SHA: `6c2e9605dd538618c012380a36a4f808040ae515`
- Status: accepted for PR #610, tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
