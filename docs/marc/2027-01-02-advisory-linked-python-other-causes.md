# Advisory SEC-10 and REV-9: the file link refusal has gaps

- Finding: After the shortcut or a skipped relative entry, a linked `python3` is refused. An exported `python3` function, a literal `~/` entry for the shortcut, or a failing Python in the checkout does not turn that on.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): A link into the checkout can be selected where the guard used to ask.
- Reviewed SHA: `6c2e9605dd538618c012380a36a4f808040ae515`
- Status: accepted for PR #610, tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
