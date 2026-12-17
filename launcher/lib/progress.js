// Progress for slow native commands (#498). A command that takes a while must
// say what it is doing, how long it has run and how long it may run.
//
// TTY: one status line on stderr, redrawn in place with a bare carriage return
// and space padding (no cursor or erase escape sequences, so legacy Windows
// consoles behave like Windows Terminal, WSL and macOS terminals). Each command
// overwrites the previous command's line at once; the line is never erased between
// commands, only by clear(), which the launcher calls before any other output, before
// a prompt and when it exits (#502: erasing per command made the line blink).
// Non-TTY (CI, pipes): no spinner and no control characters. A plain line is
// written only for a command still running after NOTE_AFTER_MS, then every
// NOTE_EVERY_MS. Fast runs print nothing.
import { stripControls } from './style.js';

export const NOTE_AFTER_MS = 10000;
export const NOTE_EVERY_MS = 30000;
const TICK_MS = 250;

const realTimers = { setInterval, clearInterval, now: () => Date.now() };

export function createProgress({ stream = process.stderr, isTTY = Boolean(stream?.isTTY), env = process.env,
  unicode = false, columns, timeoutMs, timers = realTimers } = {}) {
  const tty = Boolean(isTTY) && env.TERM !== 'dumb';
  const frames = unicode ? ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'] : ['|', '/', '-', '\\'];
  const limit = Math.round(timeoutMs / 1000);
  let active = null, drawn = 0;
  const write = text => { try { stream.write(text); } catch { /* progress is best effort */ } };
  // Read the width on every draw: the terminal may be resized during a long wait.
  const width = () => { const c = columns ?? stream?.columns; return Number.isInteger(c) && c > 1 ? c - 1 : 79; };
  const clear = () => {
    if (!drawn) return;
    write(`\r${' '.repeat(Math.min(drawn, width()))}\r`);
    drawn = 0;
  };
  const draw = () => {
    const secs = Math.floor((timers.now() - active.start) / 1000);
    let text = `${frames[active.frame++ % frames.length]} ${active.label}  ${secs}s (timeout ${limit}s)`;
    if (text.length > width()) text = text.slice(0, width());
    write(`\r${text}${' '.repeat(Math.max(0, Math.min(drawn, width()) - text.length))}`);
    drawn = text.length;
  };
  const tick = () => {
    if (!active) return;
    const elapsed = timers.now() - active.start;
    if (tty) { draw(); return; }
    if (elapsed >= active.nextNote) {
      write(`${active.label}: still running after ${Math.floor(elapsed / 1000)}s (timeout ${limit}s)\n`);
      active.nextNote += NOTE_EVERY_MS;
    }
  };
  return {
    tty,
    // Run fn() while showing `label`. Sequential use only: the launcher runs one
    // native command at a time.
    async track(label, fn) {
      active = { label: stripControls(label), start: timers.now(), frame: 0, nextNote: NOTE_AFTER_MS };
      if (tty) draw(); // overwrite the previous line now: no blank gap between commands
      const id = timers.setInterval(tick, TICK_MS);
      if (id && typeof id.unref === 'function') id.unref();
      try { return await fn(); } finally {
        // Stop animating but keep the line until the next frame or clear().
        timers.clearInterval(id);
        active = null;
      }
    },
    // Remove the status line before normal output or a prompt.
    clear,
  };
}
