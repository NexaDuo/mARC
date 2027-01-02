# Advisory SEC-11: a wrapper script or another checkout is not recognised

- Finding: After the shortcut, a script outside the checkout that starts its Python is accepted, and so is a Python in another checkout.
- File: `core/scripts/find-python.sh` (PR #610)
- Risk (low): The user must have put that script or checkout on PATH. The guard used to ask.
- Reviewed SHA: `6c2e9605dd538618c012380a36a4f808040ae515`
- Status: accepted for PR #610, tracked in [#611](https://github.com/NexaDuo/mARC/issues/611).
