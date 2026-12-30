import { mkdtemp, rm, lstat, stat, readdir, readFile } from 'node:fs/promises';
import os from 'node:os';
import { readFileSync, realpathSync, statSync } from 'node:fs';
import path from 'node:path';
import { createInterface } from 'node:readline/promises';
import { createRunner, resolveExecutable, safeValue, COMMAND_TIMEOUT_MS } from './process.js';
import { createProgress } from './progress.js';
import { tagToNpm } from './version.js';
import { createStyle, stripControls } from './style.js';
import { safeVersion, parsePlugins, describeSource, parseMarketplaces, marketplaceWarnings, marketplaceMatches, sourceHasPointer, readCatalogSource,
  classifyMarketplace, sourceParts, looksLocal, redactSource, enrichMarketplaces } from './lists.js';

export const HARNESSES = ['claude', 'copilot', 'codex', 'agy'];
const SCOPES = ['user', 'project', 'local'];
const SLUG = 'NexaDuo/mARC';
const ID = 'marc@nexaduo';
const HELP = `Usage: marc install|doctor|uninstall [--yes] [--dry-run]
  [--harness claude|copilot|codex|agy]... [--scope user|project|local]
  [--version <embedded-tag>] [--force] [--all-scopes]
No --harness: use every harness found on PATH. Node >=20 required.
install converges: it installs when missing, updates a stale install (requested scope only, default user)
and does nothing when current. It reads the native plugin and marketplace lists (read-only) before the plan
and consent, also in --dry-run, and again after installing. update is a deprecated alias for install.
--scope applies to Claude only. Non-TTY install/uninstall requires --yes
(doctor and --dry-run never change anything and need no --yes).
--force (install): re-register a mismatched nexaduo marketplace. The plan shows the registration it
removes, then runs: marketplace remove nexaduo, marketplace add NexaDuo/mARC, reinstall marc@nexaduo.
Only nexaduo is touched. A local or unverifiable source (a possible dev clone) also needs you to type
replace in a terminal; --yes or no terminal refuses it. Without --force a mismatch is refused with a manual remedy.
--all-scopes (install, Claude): also update every stale project/local-scope install whose directory still
exists, running the native plugin update with that project as the working directory. Without it a terminal
run offers a multi-select, and a --yes or non-terminal run only prints hints. Entries whose directory is gone
are listed as missing and never touched. From WSL, projects on a Windows drive are reported but not
updated. No other project is written.
The package release selects the tag; another tag prints its npx command.`;

export function parseArgs(argv) {
  const opts = { command: argv[0], harnesses: [], yes: false, dryRun: false };
  const given = argv[0];
  if (argv.length === 1 && argv[0] === '--help') return { help: true };
  if (!['install', 'update', 'doctor', 'uninstall'].includes(opts.command)) throw new Error(HELP);
  for (let i = 1; i < argv.length; i++) {
    const flag = argv[i];
    if (flag === '--yes') opts.yes = true;
    else if (flag === '--force') opts.force = true;
    else if (flag === '--force-local') { opts.force = true; opts.deprecatedForceLocal = true; } // hidden alias: grants nothing extra
    else if (flag === '--dry-run') opts.dryRun = true;
    else if (flag === '--all-scopes') opts.allScopes = true;
    else if (['--harness', '--scope', '--version'].includes(flag)) {
      const value = argv[++i];
      if (typeof value !== 'string') throw new Error(`Missing value for ${flag}`);
      safeValue(value);
      if (flag === '--harness') {
        if (!HARNESSES.includes(value)) throw new Error(`Unknown harness: ${value}`);
        if (!opts.harnesses.includes(value)) opts.harnesses.push(value);
      } else {
        const key = flag.slice(2);
        if (opts[key]) throw new Error(`Repeated ${flag}`);
        opts[key] = value;
      }
    } else throw new Error(`Unknown option: ${flag}`);
  }
  if (opts.force && !['install', 'update'].includes(given)) throw new Error('--force applies to install only');
  if (opts.allScopes && !['install', 'update'].includes(given)) throw new Error('--all-scopes applies to install only');
  if (opts.allScopes && opts.scope) throw new Error('--all-scopes cannot be combined with --scope');
  if (given === 'update') { opts.command = 'install'; opts.deprecatedUpdate = true; }
  if (opts.scope && !SCOPES.includes(opts.scope)) throw new Error('Unknown Claude scope');
  if (opts.scope && opts.harnesses.length && !opts.harnesses.includes('claude')) throw new Error('--scope requires Claude');
  return opts;
}

// Without the filter, Codex also queries its remote plugin catalog, which can
// hang until COMMAND_TIMEOUT_MS. mARC only ever needs its own marketplace.
const listArgs = h => ['plugin', 'list', ...(h === 'codex' ? ['--marketplace', 'nexaduo'] : []), '--json'];
const scopeArgs = scope => ['--scope', scope];

// A plan has no side effects. Claude update (including dry-run) reads its
// installed scopes and resolves project paths before interactive consent.
export function plan(opts) {
  const plans = [];
  for (const h of opts.harnesses) {
    const commands = [];
    if (opts.command === 'doctor') {
      commands.push(listArgs(h));
      if (h !== 'agy') commands.push(['plugin', 'marketplace', 'list', '--json']);
    }
    else if (h === 'agy' && opts.command !== 'uninstall') commands.push(['plugin', 'list', '--json'], ['<verified shallow tag clone and reinstall; preserve enablement>']);
    else if (opts.command === 'install') {
      commands.push(listArgs(h), ['plugin', 'marketplace', 'list', '--json'], ['plugin', 'marketplace', 'add', SLUG]);
      commands.push(['plugin', h === 'codex' ? 'add' : 'install', ID, ...(h === 'claude' ? scopeArgs(opts.scope || 'user') : [])]);
      commands.push(listArgs(h)); // re-list after install to confirm the version
    } else commands.push(['plugin', h === 'codex' ? 'remove' : 'uninstall', h === 'agy' ? 'marc' : ID,
      ...(h === 'claude' ? scopeArgs(opts.scope || 'user') : [])]);
    plans.push({ harness: h, commands });
  }
  return plans;
}

async function checkTree(root, top = true) {
  // Fail on all symlinks, including parent components and nested plugin files.
  if (!(await lstat(root)).isDirectory() || (await lstat(root)).isSymbolicLink()) throw new Error('Unsafe clone directory');
  for (const entry of await readdir(root, { withFileTypes: true })) {
    const target = path.join(root, entry.name);
    const stat = await lstat(target);
    if (stat.isSymbolicLink()) throw new Error('Symlink in release clone');
    if (top && entry.name === '.git' && stat.isDirectory()) continue;
    if (stat.isDirectory()) await checkTree(target, false);
    else if (!stat.isFile()) throw new Error('Special file in release clone');
  }
}

export function tempRoots(tmpRoot, { platform = process.platform, env = process.env, realpath = realpathSync.native,
  stat = statSync, home = os.homedir(), uid = process.getuid?.() } = {}) {
  const candidates = tmpRoot ? [tmpRoot] : [os.tmpdir(), env.TMP, env.TEMP];
  const roots = [...new Set(candidates.filter(Boolean).flatMap(p => { try { return [realpath(p)]; } catch { return []; } }))];
  const safe = roots.filter(root => {
    try {
      if (platform === 'win32') {
        // Node cannot verify Windows ACL ownership. Only accept canonical
        // paths inside the user's profile, never a system/shared fallback.
        const relative = path.win32.relative(realpath(home), root);
        return !/\s/.test(root) && relative !== '' && relative !== '..' &&
          !relative.startsWith('..\\') && !path.win32.isAbsolute(relative);
      }
      const info = stat(root);
      // Shared POSIX temp is safe only under a root-owned sticky directory.
      // The mkdtemp child is private and checked separately before use.
      return info.isDirectory() && ((info.uid === uid && (info.mode & 0o022) === 0) ||
        (info.uid === 0 && (info.mode & 0o1002) === 0o1002));
    } catch { return false; }
  });
  if (!safe.length) throw new Error('No private temp root available; set TMP/TEMP to a user-owned writable directory without spaces');
  return safe;
}

export async function installAgy({ run, release, tmpRoot, platform = process.platform }) {
  if (typeof release.sha !== 'string' || release.sha.length !== 40 || !/^[a-f0-9]{40}$/.test(release.sha)) throw new Error('Release SHA is absent; use a published launcher');
  const installed = parsePlugins('agy', await run('agy', listArgs('agy')));
  if (installed.length > 1 || (installed.length && typeof installed[0].enabled !== 'boolean')) throw new Error('Cannot determine Antigravity enabled state');
  const enable = !installed.length || installed[0].enabled;
  let temp;
  for (const root of tempRoots(tmpRoot)) {
    try { temp = await mkdtemp(path.join(root, 'marc-')); break; } catch { /* Try the next existing root. */ }
  }
  if (!temp) throw new Error('Cannot create release directory; set TMP/TEMP to a writable directory without spaces');
  const clone = path.join(temp, 'release');
  // Git config and git's cwd are isolated before clone/checkout: no workspace
  // hooks, URL rewrites, templates or environment-selected repositories.
  const gitOptions = { cwd: temp, isolatedGit: true };
  const cliPath = p => process.platform === 'win32' ? p.replaceAll('\\', '/') : p;
  try {
    if (process.platform !== 'win32') {
      const info = await lstat(temp);
      if (!info.isDirectory() || info.isSymbolicLink() || info.uid !== process.getuid() ||
          (info.mode & 0o777) !== 0o700) throw new Error('Unsafe private release directory');
    }
    await run('git', ['clone', '--depth', '1', '--branch', release.tag, '--no-checkout',
      'https://github.com/NexaDuo/mARC.git', cliPath(clone)], { ...gitOptions, generatedPaths: [7] });
    const options = { ...gitOptions, cwd: clone };
    const sha = (await run('git', ['rev-parse', 'HEAD'], options)).trim();
    if (sha !== release.sha) throw new Error(`Release SHA mismatch: expected ${release.sha}, got ${sha}`);
    const tree = await run('git', ['ls-tree', '-r', 'HEAD'], options);
    if (tree.split('\n').some(line => /^(120000|160000) /.test(line))) throw new Error('Symlink or submodule in release');
    await run('git', ['checkout', '--detach', '--force', 'HEAD'], options);
    await checkTree(clone);
    const manifest = JSON.parse(await readFile(path.join(clone, 'harnesses/antigravity/marc/plugin.json'), 'utf8'));
    if (`v${manifest.version}` !== release.tag) throw new Error('Antigravity manifest/tag mismatch');
    try {
      await run('agy', ['plugin', 'install', cliPath(path.join(clone, 'harnesses/antigravity/marc'))], { generatedPaths: [2] });
    } catch (e) {
      throw await lockedPluginError(e, { run, platform });
    }
    if (enable) await run('agy', ['plugin', 'enable', 'marc']);
    return !enable ? installed[0] : null;
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
}

// #503: on Windows, agy moves the installed plugin folder aside before copying the new
// one; any open handle inside that folder (an Antigravity session that loaded the plugin,
// an Explorer or editor window) makes the rename fail and agy keeps the old install.
// Match agy's own wording, not the localized OS text. Never retry, never kill anything.
const AGY_LOCKED = /moving the installed plugin\b[^\n]*\brename\b/;
export async function lockedPluginError(error, { run, platform = process.platform }) {
  if (platform !== 'win32' || !AGY_LOCKED.test(String(error?.message))) return error;
  let kept = 'The installed version could not be read.';
  try {
    const versions = [...new Set(parsePlugins('agy', await run('agy', listArgs('agy'))).map(r => safeVersion(r.version)))];
    kept = versions.length ? `Installed marc is still ${versions.join(', ')}.` : 'marc is not listed as installed.';
  } catch { /* the diagnostic stands without the version */ }
  return new Error('could not replace the installed plugin: another process has files open in ' +
    `~/.gemini/config/plugins/marc, most likely an open Antigravity session (an Explorer or editor window there does the same). ${kept} ` +
    'Close those sessions and windows, then run the same npx @nexaduo/marc command again. ' +
    `agy said: ${stripControls(String(error.message).split('\n').find(l => AGY_LOCKED.test(l)) || error.message)}`);
}

// Console output. Plain mode forwards every message to `log` unchanged and
// adds nothing; color mode re-lays the same text out with headings, prompts
// and a result table. Every colored fragment goes through style.paint.
// The 6-row wordmark from docs/index.html (pinned byte-for-byte by a test). ASCII-only source: \u escapes.
const BANNER = [
  '             \u2588\u2588\u2588\u2588\u2588\u2557  \u2588\u2588\u2588\u2588\u2588\u2588\u2557   \u2588\u2588\u2588\u2588\u2588\u2588\u2557',
  '            \u2588\u2588\u2554\u2550\u2550\u2588\u2588\u2557 \u2588\u2588\u2554\u2550\u2550\u2588\u2588\u2557 \u2588\u2588\u2554\u2550\u2550\u2550\u2550\u255D',
  '\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2557 \u2588\u2588\u2588\u2588\u2588\u2588\u2588\u2551 \u2588\u2588\u2588\u2588\u2588\u2588\u2554\u255D \u2588\u2588\u2551',
  '\u2588\u2588\u2551 \u2588\u2588\u2551 \u2588\u2588\u2551 \u2588\u2588\u2554\u2550\u2550\u2588\u2588\u2551 \u2588\u2588\u2554\u2550\u2550\u2588\u2588\u2557 \u2588\u2588\u2551',
  '\u2588\u2588\u2551 \u2588\u2588\u2551 \u2588\u2588\u2551 \u2588\u2588\u2551  \u2588\u2588\u2551 \u2588\u2588\u2551  \u2588\u2588\u2551 \u255A\u2588\u2588\u2588\u2588\u2588\u2588\u2557',
  '\u255A\u2550\u255D \u255A\u2550\u255D \u255A\u2550\u255D \u255A\u2550\u255D  \u255A\u2550\u255D \u255A\u2550\u255D  \u255A\u2550\u255D  \u255A\u2550\u2550\u2550\u2550\u2550\u255D',
];

export function makeOut(log, st, { columns } = {}) {
  const p = st.paint;
  const last = new Map();
  let group = null;
  const put = (h, text) => {
    if (h !== group) { if (group !== null) log(''); log(p('harness', `# ${h}`)); group = h; }
    log(text);
  };
  const MARK = { info: '* ', dim: '* ', warn: '! ', error: 'x ' };
  const pad = (v, n) => String(v) + ' '.repeat(Math.max(0, n - String(v).length));
  return {
    header(release, command) {
      if (!st.enabled) return log(`mARC ${release.tag} (${release.npm}); ${command}`);
      if (st.unicode && Number.isInteger(columns) && columns >= 40) {
        for (const row of BANNER) log(row.replace(/\u2588+|[\u2554\u2557\u2551\u255A\u255D\u2550]+/g, run => p(run[0] === '\u2588' ? 'tag' : 'harness', run)));
        log('');
      }
      log(`${p('brand', 'mARC')} ${p('tag', release.tag)} ${p('dim', `(${release.npm})`)}; ${p('strong', command)}`);
    },
    deprecated(text) { log(st.enabled ? p('warn', `! ${text}`) : text); },
    note(text) { if (st.enabled) { log(p('dim', `* ${text}`)); log(''); } },
    cmdLine(text) { log(st.enabled ? `${p('dim', '$ ')}${p('cmd', text)}` : text); },
    // Pre-consent lines must not become a result detail. Output is never buffered (#498).
    flush() { last.clear(); },
    // role: info | dim | warn | error | cmd
    line(h, role, text) {
      if (role !== 'cmd') last.set(h, text);
      if (!st.enabled) return log(text);
      put(h, role === 'cmd' ? `  ${p('dim', '$ ')}${p('cmd', text)}` : `  ${p(role, MARK[role] + text)}`);
    },
    alt(h, plain, role, text) { this.line(h, role, st.enabled ? text : plain); },
    remedy(h, title, cmds) {
      if (!st.enabled) { log(title); for (const c of cmds) log(c); return; }
      put(h, `  ${p('remedy', `+- ${title}`)}`);
      for (const c of cmds) put(h, `  ${p('remedy', '|')}  ${p('dim', '$ ')}${p('cmd', c)}`);
      put(h, `  ${p('remedy', '+-')}`);
    },
    row(h, cols, drift, project) {
      const extra = project === undefined ? '' : stripControls(project);
      if (!st.enabled) return log(cols.map(stripControls).join('\t') + (drift ? '\tDRIFT' : '') + (extra ? `\t${extra}` : ''));
      const widths = [7, 10, 7, 8];
      // Every column is painted (so sanitized) and padded on its stripped length.
      const cell = (c, n, role) => p(role, pad(stripControls(c), n));
      const body = cols.slice(1).map((c, i) => cell(c, widths[i + 1], 'info')).join('  ');
      put(h, `  ${cell(cols[0], widths[0], 'harness')}  ${body}${drift ? `  ${p('drift', 'DRIFT')}` : extra ? `  ${' '.repeat(5)}` : ''}${extra ? `  ${p('info', extra)}` : ''}`.trimEnd());
    },
    // Remember a line as the harness's result detail without printing it again.
    keep(h, text) { last.set(h, text); },
    detail(h) { const t = last.get(h) || 'done';
      return t.startsWith(`${h}: `) ? t.slice(h.length + 2) : t; },
    results(list) {
      if (!st.enabled) { for (const { harness, state } of list) log(`${harness}: ${state}`); return; }
      log('');
      log(p('dim', '* result'));
      log(p('dim', `  ${pad('HARNESS', 7)}  ${pad('STATUS', 6)}  DETAIL`));
      for (const { harness, state, detail } of list) {
        log(`  ${p('harness', pad(harness, 7))}  ${p(state === 'OK' ? 'ok' : state === 'STALE' ? 'stale' : 'failed', pad(state, 6))}  ${p('info', detail)}`);
      }
    },
  };
}

function manualRemedy(h, out, scope = 'user') {
  out.remedy(h, `${h}: Manual remedy (review first; this removes the marketplace registration):`, [
    `${h} plugin marketplace remove nexaduo`,
    `${h} plugin marketplace add NexaDuo/mARC`,
    `${h} plugin ${h === 'codex' ? 'add' : 'install'} marc@nexaduo${h === 'claude' ? ` --scope ${scope}` : ''}`,
  ]);
}

const sameVersion = (version, release) => `v${String(version).replace(/^v/, '')}` === release.tag;

// Rows that count as "already installed" for this request. Claude is
// scope-aware; project/local rows from other repos never count.
function samePath(a, b) {
  try { return realpathSync.native(a) === realpathSync.native(b); }
  catch { return path.resolve(a) === path.resolve(b); }
}
function installedRows(h, rows, scope, cwd) {
  if (h !== 'claude') return rows;
  // A Claude row with no scope field is a user-scope install.
  return rows.filter(r => (r.scope || 'user') === scope && (scope === 'user' ||
    (typeof r.projectPath === 'string' && path.isAbsolute(r.projectPath) && samePath(r.projectPath, cwd))));
}


function missingInstall(action, h, scope, cwd, home, platform) {
  const target = h === 'claude' && scope !== 'user'
    ? ` for ${scope} scope at ${displayProject(cwd, home, platform)}` : '';
  return new Error(`marc is not listed after ${action}${target}`);
}

function disabledHint(h, row, out, scope, cwd, home, platform) {
  out.line(h, 'warn', `${h}: marc is installed but disabled`);
  if (h === 'claude') {
    if (scope !== 'user') out.line(h, 'info', `${h}: run this from ${displayProject(cwd, home, platform)}`);
    out.line(h, 'cmd', `claude plugin enable ${ID} --scope ${scope}`);
  } else if (h === 'agy' && ['', 'user'].includes(row.scope) && !row.projectPath) {
    const P = platform === 'win32' ? path.win32 : path.posix;
    const global = P.join(home, '.gemini', 'config', 'plugins', 'marc');
    if (typeof row.installPath === 'string' && P.isAbsolute(row.installPath) && !P.relative(global, row.installPath)) {
      out.line(h, 'cmd', 'agy plugin enable marc');
    }
  }
}

// Compare installed rows with the launcher release. Returns the versions found
// and whether any of them differs.
function versionState(rows, release) {
  const found = [...new Set(rows.map(r => safeVersion(r.version)))];
  return { found: found.join(', '), stale: rows.some(r => !r.version || !sameVersion(r.version, release)) };
}

// Project column for Claude project/local rows: ~-relative under home, else
// absolute. Control characters are stripped. Path semantics follow the injected
// platform (path.win32 vs path.posix), not the host, and the ~-relative form
// always uses forward slashes ("~/repos/app") on every platform.
export function displayProject(projectPath, home, platform = process.platform) {
  if (typeof projectPath !== 'string' || !projectPath) return '-';
  const P = platform === 'win32' ? path.win32 : path.posix;
  const clean = stripControls(projectPath);
  if (!clean) return '-';
  const h = typeof home === 'string' ? stripControls(home) : '';
  // A filesystem-root home would turn every path into "~/..."; print absolute.
  if (h && P.dirname(h) !== h && P.isAbsolute(clean)) {
    const rel = P.relative(h, clean);
    if (rel === '') return '~';
    if (rel !== '..' && !rel.startsWith(`..${P.sep}`) && !P.isAbsolute(rel)) return `~/${rel.split(P.sep).join('/')}`;
  }
  return clean;
}

function reportScopedDirectory(out, row, home, platform) {
  const where = displayProject(row.projectPath, home, platform);
  const reason = row.missing ? 'project directory no longer exists' : 'project directory cannot be inspected';
  out.line('claude', 'warn', `claude: skipped ${row.scope} scope at ${where}: ${reason} (#470). ` +
    `Once the original checkout is available, run \`claude plugin uninstall ${ID} --scope ${row.scope}\` from that directory. Otherwise leave the entry in place.`);
}

// Returns { state: OK|STALE|FAILED, detail }. STALE: the only problems are a
// version mismatch and/or a catalog that tracks main. Anything else is FAILED.
async function doctor(h, run, release, out, scope, home, platform, env = process.env, mounts = []) {
  const rows = parsePlugins(h, await run(h, listArgs(h))).filter(p => h !== 'claude' || !scope || p.scope === scope);
  let failed = !rows.length, stale = false, catalogStale = false;
  const scoped = h === 'claude' ? await scopedDirectories(rows, mounts) : [];
  // From WSL, projects on a Windows drive are reported, not counted as drift.
  const windows = new Map(scoped.filter(r => r.onWindows).map(r => [r.key, r]));
  if (!rows.length) out.alt(h, `${h}\tmissing\t-`, 'error', `${h}: missing`);
  for (const row of rows) {
    const match = sameVersion(row.version, release);
    const project = h === 'claude' && ['project', 'local'].includes(row.scope) ? displayProject(row.projectPath, home, platform) : undefined;
    out.row(h, [h, safeVersion(row.version), row.scope || '-', row.enabled === false ? 'disabled' : 'enabled'], !match && !windows.has(scopedKey(row)), project);
    if (!row.version || !String(row.version).trim()) { out.line(h, 'warn', `${h}: version unreported`); failed = true; }
    else if (!match && windows.has(scopedKey(row))) out.line(h, 'info', windowsProject(windows.get(scopedKey(row)), home, platform));
    else stale ||= !match;
  }
  for (const row of scoped.filter(r => !r.exists)) reportScopedDirectory(out, row, home, platform);
  if (h !== 'agy') {
    const markets = enrichMarketplaces(h, parseMarketplaces(h, await run(h, MLIST)), rows);
    const warnings = marketplaceWarnings(markets, h);
    for (const warning of warnings) { out.line(h, 'warn', `${h}: ${warning}`); failed = true; }
    if (warnings.length) manualRemedy(h, out, scope);
    if (['codex', 'copilot'].includes(h) && markets.some(m => marketplaceMatches(h, m))) {
      out.line(h, 'dim', `${h}: pin state unverifiable from native list`);
    }
    if (!markets.length) { out.line(h, 'warn', `${h}: nexaduo marketplace missing; register it with \`${h} plugin marketplace add ${SLUG}\``); failed = true; }
    const source = await readCatalogSource(h, markets, rows, { ...env, HOME: home }, platform);
    const sources = source !== null ? [source] : rows.map(r => r.source).filter(Boolean);
    if (!sources.length) {
      out.line(h, 'warn', `${h}: catalog pointer unavailable in native lists; cannot verify release source`);
      failed = true;
    } else if (!sources.every(s => sourceHasPointer(s, release.tag, h))) {
      // STALE only when the source matches the expected release source in every
      // field except ref; anything else (foreign repo/type/path) is FAILED.
      if (sources.every(s => s !== null && typeof s === 'object' && sourceHasPointer({ ...s, ref: release.tag }, release.tag, h))) {
        out.line(h, 'warn', `${h}: main-tracking with no matching release pointer; upgrade the marketplace catalog`);
        stale = true; catalogStale = true;
      } else {
        out.line(h, 'warn', `${h}: marketplace source does not match the expected release source`);
        failed = true;
      }
    }
  }
  if (failed) {
    const detail = rows.length ? 'drift' : `plugin missing; run \`npx @nexaduo/marc install\``;
    if (!rows.length) out.line(h, 'warn', `${h}: run \`npx @nexaduo/marc install\``);
    return { state: 'FAILED', detail };
  }
  if (stale) {
    const staleKeys = new Set(rows.filter(r => STALE_ROW(r, release)).map(scopedKey));
    const scopedStale = scoped.filter(r => staleKeys.has(r.key) && !r.onWindows);
    const missing = scopedStale.filter(r => !r.exists);
    const existing = scopedStale.filter(r => r.exists);
    const known = new Set(scoped.map(r => r.key));
    const noPath = h === 'claude' ? rows.filter(r => ['project', 'local'].includes(r.scope) &&
      STALE_ROW(r, release) && !known.has(scopedKey(r))) : [];
    const userStale = rows.some(r => (!r.scope || r.scope === 'user') && !sameVersion(r.version, release));
    const needInstall = userStale || catalogStale || (!missing.length && !existing.length && !noPath.length);
    const fixes = [];
    if (existing.length) fixes.push(scope ? `npx @nexaduo/marc install --scope ${scope}` : 'npx @nexaduo/marc install --all-scopes');
    else if (needInstall) fixes.push('npx @nexaduo/marc install');
    if (fixes.length) out.line(h, 'warn', `${h}: out of date; run \`${fixes[0]}\`${existing.length && !scope ? ' (or `npx @nexaduo/marc install` in a terminal to choose the projects)' : scope && existing.length ? ' from that directory' : ''}`);
    for (const r of noPath) out.line(h, 'warn', `${h}: ${r.scope} scope entry is out of date, but the project path was not reported by the harness; install cannot update it`);
    const note = [missing.length ? `${missing.length} with an unavailable project directory (#470)` : '', noPath.length ? `${noPath.length} with no project path reported` : ''].filter(Boolean).join(', ');
    const detail = [fixes.length ? `run \`${fixes[0]}\`` : '', note].filter(Boolean).join('; ');
    return { state: 'STALE', detail: `out of date${detail ? `; ${detail}` : ''}` };
  }
  return { state: 'OK', detail: 'in sync' };
}

// ---- --force: re-register a mismatched nexaduo marketplace (#440) ----
// Every argv below is a constant: nothing from native output reaches a command.
const MLIST = ['plugin', 'marketplace', 'list', '--json'];
const REMOVE = ['plugin', 'marketplace', 'remove', 'nexaduo'];
const ADD = ['plugin', 'marketplace', 'add', SLUG];
const installArgs = (h, scope) => ['plugin', h === 'codex' ? 'add' : 'install', ID, ...(h === 'claude' ? scopeArgs(scope) : [])];
const settingsFile = scope => scope === 'local' ? 'settings.local.json' : 'settings.json';
const canon = v => Array.isArray(v) ? `[${v.map(canon).join(',')}]` : v && typeof v === 'object' ?
  `{${Object.keys(v).sort().map(k => `${JSON.stringify(k)}:${canon(v[k])}`).join(',')}}` : JSON.stringify(v);
const clip = s => s.length > 200 ? `${s.slice(0, 200)}${String.fromCharCode(0x2026)}` : s;

// Found-source text for plans: controls stripped, URL credentials redacted,
// ?query values redacted, local paths via displayProject, visibly truncated.
export function describeForPlan(row, home, platform) {
  const { type, value, hasSource } = sourceParts(row);
  if (!hasSource) {
    return typeof row.root === 'string' ? clip(`registered from local root ${displayProject(row.root, home, platform)}`) :
      'source: unknown (missing marketplaceSource)';
  }
  let v = stripControls(value ?? (typeof row.path === 'string' ? row.path : ''));
  if (looksLocal(v)) v = displayProject(v.replace(/^Local: /, ''), home, platform);
  else v = redactSource(v);
  return [type != null && `sourceType: ${clip(redactSource(type))}`, `source: ${clip(v) || 'unknown'}`].filter(Boolean).join(', ');
}

async function reinstallTargets(h, opts, rows, cwd, home, platform) {
  const targets = new Map(), skipped = [];
  const add = (scope, dir, disabled) => {
    const key = `${scope}\0${dir ? path.resolve(dir) : ''}`;
    const t = targets.get(key) ?? { scope, cwd: dir, disabled: false };
    t.disabled ||= disabled; targets.set(key, t);
  };
  if (h !== 'claude') return { targets: [{ disabled: rows.some(r => r.enabled === false) }], skipped };
  for (const row of rows) {
    const scope = row.scope || 'user', disabled = row.enabled === false;
    if (!SCOPES.includes(scope)) { skipped.push({ text: `skipped unknown scope ${stripControls(scope)}` }); continue; }
    if (scope === 'user') { add('user', undefined, disabled); continue; }
    try {
      if (typeof row.projectPath !== 'string' || !path.isAbsolute(row.projectPath)) throw new Error('invalid project path');
      if (!(await stat(row.projectPath)).isDirectory()) throw new Error('project path is not a directory');
      add(scope, row.projectPath, disabled);
    } catch (e) { skipped.push({ scope, text: `skipped ${scope} scope at ${displayProject(row.projectPath, home, platform)}: ${e.message}` }); }
  }
  const scope = opts.scope || 'user';
  add(scope, scope === 'user' ? undefined : cwd, false);
  return { targets: [...targets.values()], skipped };
}

// Read-only, before the plan and consent (also --dry-run), for every non-agy
// harness. Decides per harness: none (fresh install or already current), update
// (stale match, requested scope only), replace (--force) or refuse.
const STALE_ROW = (r, release) => !r.version || !sameVersion(r.version, release);
const NO_MARKET = h => `${h}: nexaduo marketplace not registered; register it with \`${h} plugin marketplace add ${SLUG}\`, then rerun \`npx @nexaduo/marc install\``;
const scopedKey = r => (r.scope || 'user') + '\0' + (typeof r.projectPath === 'string' ? path.resolve(r.projectPath) : '');

// Mount points of Windows drives inside WSL (source `C:\\`, written `C:\\134` in
// /proc/mounts). Empty on every other system.
export function windowsMounts(platform = process.platform, read = () => readFileSync('/proc/mounts', 'utf8')) {
  if (platform !== 'linux') return [];
  let text;
  try { text = read(); } catch { return []; }
  const decode = s => s.replace(/\\([0-7]{3})/g, (_, o) => String.fromCharCode(parseInt(o, 8)));
  return text.split('\n').map(l => l.split(' ')).filter(f => f.length > 2 && /^[A-Za-z]:(?:\\|\/|$)/.test(decode(f[0]))).map(f => decode(f[1]));
}
// `dir` is a real path: a link in the WSL home may lead to a Windows drive.
const onWindowsDrive = (dir, mounts) => mounts.some(m => {
  const rel = path.relative(m, dir);
  return rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
});
const windowsProject = (row, home, platform) => `claude: left ${row.scope} scope at ${displayProject(row.projectPath, home, platform)} unchanged: ` +
  `the project is on a Windows drive. To update this WSL entry, run npx @nexaduo/marc install --scope ${row.scope} from that directory; Windows keeps its own install`;

// Absolute native project/local paths, deduplicated by scope and path.
async function scopedDirectories(rows, mounts = []) {
  const seen = new Map();
  for (const r of rows) {
    if (!['project', 'local'].includes(r.scope) || typeof r.projectPath !== 'string' || !path.isAbsolute(r.projectPath)) continue;
    const key = scopedKey(r);
    if (seen.has(key)) continue;
    let exists = false, missing = false, onWindows = false;
    try {
      exists = (await stat(r.projectPath)).isDirectory();
      missing = !exists;
      onWindows = exists && mounts.length > 0 && onWindowsDrive(realpathSync(r.projectPath), mounts);
    } catch (error) { missing = error.code === 'ENOENT' || error.code === 'ENOTDIR'; }
    seen.set(key, { key, scope: r.scope, projectPath: r.projectPath, version: r.version, exists, missing,
      onWindows });
  }
  return [...seen.values()];
}

// Parse a terminal answer ("1,3", "a" = every existing entry, empty = none).
// Missing entries are never selectable: there is nothing native to update.
export function parseSelection(text, entries) {
  const t = String(text ?? '').trim().toLowerCase();
  if (!t || t === 'n' || t === 'none') return [];
  if (t === 'a' || t === 'all') return entries.filter(e => e.exists);
  const picked = new Set();
  for (const part of t.split(/[\s,]+/).filter(Boolean)) {
    const i = /^[1-9]\d*$/.test(part) ? Number(part) : NaN;
    if (!Number.isInteger(i) || i > entries.length) throw new Error(`Invalid selection: ${stripControls(part)}`);
    picked.add(i - 1);
  }
  return entries.filter((e, i) => picked.has(i) && e.exists);
}

// Doctor's "main-tracking / catalog behind" STALE: the plugin version is current
// but the catalog pointer is the release source at another ref (#451).
async function catalogBehind(h, markets, rows, mine, release, env, platform) {
  if (h === 'agy') return false;
  const source = await readCatalogSource(h, markets, rows, env, platform);
  const sources = source !== null ? [source] : mine.map(r => r.source).filter(Boolean);
  return sources.length > 0 && !sources.every(s => sourceHasPointer(s, release.tag, h)) &&
    sources.every(s => s !== null && typeof s === 'object' && sourceHasPointer({ ...s, ref: release.tag }, release.tag, h));
}

// Re-read both native lists immediately before the first write of a converging
// action and compare with the snapshot the plan and consent were based on.
async function assertUnchanged(h, f, run) {
  const rows = parsePlugins(h, await run(h, listArgs(h)));
  const markets = parseMarketplaces(h, await run(h, MLIST));
  if (canon(markets) !== f.rawCanon || canon(rows) !== f.rawRows) {
    throw new Error('registration changed since the plan was shown; nothing was written; rerun npx @nexaduo/marc install');
  }
}
async function readState(h, { opts, run, cwd, home, platform, release, env, mounts }) {
  let rows, markets;
  try {
    rows = parsePlugins(h, await run(h, listArgs(h)));
    markets = parseMarketplaces(h, await run(h, MLIST));
  } catch (error) { return { action: 'error', error }; }
  const scope = opts.scope || 'user';
  const mine = installedRows(h, rows, scope, cwd);
  const scoped = h === 'claude' ? await scopedDirectories(rows, mounts) : [];
  const unavailable = scoped.filter(r => !r.exists);
  const snap = { rawCanon: canon(markets), rawRows: canon(rows), unavailable };
  const others = h === 'claude' ? rows.filter(r => !mine.includes(r) && SCOPES.includes(r.scope || 'user') && STALE_ROW(r, release)) : [];
  const otherKeys = new Set(others.map(scopedKey));
  const windows = new Map(scoped.filter(r => r.onWindows).map(r => [r.key, r]));
  if (!markets.length) return { action: 'none', rows, mine, registered: false, ...snap,
    hints: others.filter(r => windows.has(scopedKey(r))).map(r => ({ key: scopedKey(r), text: windowsProject(windows.get(scopedKey(r)), home, platform) })),
    scopedBlocked: others.some(r => ['project', 'local'].includes(r.scope) && !windows.has(scopedKey(r))) };
  if (markets.length > 1) {
    return { action: 'refuse', rows, mine, ...snap, quiet: unavailable.length > 0, message: `${opts.force ? '--force refused: ' : ''}${markets.length} nexaduo registrations are listed; remove the extra nexaduo registrations manually` };
  }
  const row = enrichMarketplaces(h, markets, rows)[0];
  const cls = classifyMarketplace(h, row), desc = describeForPlan(row, home, platform);
  const base = { rows, mine, desc, cls, ...snap, registered: true };
  if (cls.kind === 'match') {
    // A stale row at another scope is only reported: writing there is not what install implies.
    base.scoped = scoped.filter(r => otherKeys.has(r.key) && !r.onWindows).map(r => ({
      ...r, version: others.find(other => scopedKey(other) === r.key).version,
    }));
    const gone = new Set(unavailable.map(e => e.key));
    const hints = others.filter(r => !gone.has(scopedKey(r))).map(r => {
      if (windows.has(scopedKey(r))) return { key: scopedKey(r), text: windowsProject(windows.get(scopedKey(r)), home, platform) };
      const sc = r.scope || 'user', where = sc === 'user' ? '' : ` in ${displayProject(r.projectPath, home, platform)}`;
      if (sc !== 'user' && !(typeof r.projectPath === 'string' && path.isAbsolute(r.projectPath))) return { key: scopedKey(r), text: `${h}: marc is also out of date at ${sc} scope, but the project path was not reported by the harness; install cannot update it` };
      return { key: scopedKey(r), text: `${h}: marc is also out of date at ${sc} scope${where}; run npx @nexaduo/marc install --scope ${sc}${sc === 'user' ? '' : ' from that directory'}` };
    });
    if (mine.length && versionState(mine, release).stale) return { ...base, hints, action: 'update', note: 'registration matches; updating the stale install' };
    if (mine.length && await catalogBehind(h, enrichMarketplaces(h, markets, rows), rows, mine, release, { ...env, HOME: home }, platform)) {
      return { ...base, hints, action: 'update', catalog: true, note: 'registration matches; the marketplace catalog is behind the release; updating it' };
    }
    return { ...base, hints, action: 'none', ...(mine.length && opts.force ? { note: 'nothing to do' } : {}) };
  }
  if (unavailable.length) {
    return { ...base, action: 'refuse', quiet: true,
      message: `${opts.force ? '--force refused. ' : ''}Replacing nexaduo can remove installs for unavailable project directories. Registration preserved.` };
  }
  if (!opts.force) {
    return { ...base, action: 'refuse', message: `nexaduo is registered from a different or unverified source (${desc}); registration preserved; run npx @nexaduo/marc install --force` };
  }
  return { ...base, action: 'replace', typed: ['local', 'unverifiable'].includes(cls.kind), ...(await reinstallTargets(h, opts, rows, cwd, home, platform)) };
}

const updateArgs = (h, scope) => [['plugin', 'marketplace', h === 'codex' ? 'upgrade' : 'update', 'nexaduo'],
  h === 'claude' ? ['plugin', 'update', ID, ...scopeArgs(scope)] : ['plugin', h === 'codex' ? 'add' : 'update', h === 'codex' ? ID : 'marc']];

const isPresent = (h, rows, t) => h !== 'claude' ? rows.length > 0 : rows.some(r => (r.scope || 'user') === t.scope &&
  (t.scope === 'user' || (typeof r.projectPath === 'string' && samePath(r.projectPath, t.cwd))));
// A target is reinstalled when absent or when it is the requested install scope;
// a survivor in any other scope is updated instead.
const bindModes = (h, rows, targets, opts) => targets.map(t => ({ t, install: !isPresent(h, rows, t) ||
  (h !== 'claude' || t.scope === (opts.scope || 'user')) }));
const bindCmds = (h, xs) => [
  ...xs.map(x => `${h} ${(x.install ? installArgs(h, x.t.scope) : updateArgs(h, x.t.scope)[1]).join(' ')}`)];

// Plan lines that replace a harness's static plan() lines.
function forceLines(h, f, opts, home, platform) {
  const cmd = text => ({ role: 'cmd', text });
  if (f.action === 'refuse') return [{ role: 'warn', text: `${h}: ${f.message}` }];
  if (f.action === 'update') return [...updateArgs(h, opts.scope || 'user').map(a => cmd(`${h} ${a.join(' ')}`)), cmd(`${h} ${listArgs(h).join(' ')}`)];
  const L = [{ role: 'warn', text: `${h}: --force will REMOVE marketplace nexaduo (found ${f.desc}; reason: ${f.cls.reason})` },
    cmd(`${h} ${REMOVE.join(' ')}${f.typed ? ' (needs typed confirmation; refused under --yes or without a terminal)' : ''}`), cmd(`${h} ${ADD.join(' ')}`)];
  const modes = bindModes(h, f.rows ?? [], f.targets, opts);
  for (const { t, install } of modes) {
    const where = t.cwd ? `cwd ${displayProject(t.cwd, home, platform)}` : '';
    const inst = `${h} ${installArgs(h, t.scope).join(' ')}`;
    if (install) L.push(cmd(`${inst}${where ? `   (${where}, if missing after add)` : ''}`));
    else {
      L.push(cmd(`${h} ${updateArgs(h, t.scope)[1].join(' ')}   (${where ? `${where}; ` : ''}if marc is still installed after the add)`));
      L.push(cmd(`${inst}   (${where ? `${where}; ` : ''}instead, if marc is gone after the add)`));
    }
  }
  for (const t of f.targets) if (t.disabled && h === 'claude') L.push(cmd(`${h} plugin disable ${ID} ${scopeArgs(t.scope).join(' ')}`));
  for (const t of f.targets) if (t.cwd) L.push({ role: 'warn', text: `Claude may edit ${displayProject(path.join(t.cwd, '.claude', settingsFile(t.scope)), home, platform)} (${t.scope} scope)` });
  if (h !== 'claude' && f.targets.some(t => t.disabled)) L.push({ role: 'warn', text: `${h}: marc was disabled; re-disable it after the reinstall` });
  for (const s of f.skipped) L.push({ role: 'warn', text: `${h}: warning: ${s.text}` });
  L.push(cmd(`${h} ${listArgs(h).join(' ')}`));
  return L;
}

// Shared with plain install: the freshly listed marketplace must be the sole
// verified NexaDuo/mARC source. Codex may expose its source on plugin list.
function registrationCheck(h, markets, rows) {
  const found = enrichMarketplaces(h, markets, rows);
  const cls = found.length === 1 ? classifyMarketplace(h, found[0]) :
    { kind: 'many', reason: `${found.length} registrations` };
  return { found, cls };
}

// remove -> verify gone -> add -> bring installs onto the new source. Never
// rolls back: restoring would re-add the old, possibly hostile, source. Once
// the remove has succeeded, ANY later failure sets ctx.aborted (later
// harnesses skip their remove), prints the previous registration and a
// constant retry block.
async function forceReplace({ h, f, run, out, ctx, report, opts, cwd, home, platform }) {
  if (ctx.aborted) throw new Error('skipped: earlier forced re-registration failed; nothing removed');
  const listed = async () => parseMarketplaces(h, await run(h, MLIST));
  if (canon(await listed()) !== f.rawCanon) throw new Error('registration changed since the plan was shown; nothing removed');
  if (h === 'claude') {
    const latest = parsePlugins(h, await run(h, listArgs(h)));
    const unavailable = (await scopedDirectories(latest)).filter(r => !r.exists);
    for (const row of unavailable) reportScopedDirectory(out, row, home, platform);
    if (unavailable.length) throw new Error('project directory became unavailable after the plan. Registration preserved.');
  }
  try { await run(h, REMOVE); } catch (e) { throw new Error(`marketplace remove failed (${e.message}); registration preserved`); }
  const installs = ts => ts.map(t => `${h} ${installArgs(h, t.scope).join(' ')}`);
  let retry = [`${h} ${ADD.join(' ')}`, ...installs(f.targets)];
  let title = `${h}: nexaduo is now unregistered; retry (review first):`;
  // Commands that could not be completed (skipped scope, failed re-disable).
  const leftover = f.skipped.filter(s => s.scope).map(s => `${h} ${installArgs(h, s.scope).join(' ')}`);
  // Nothing installs or updates until nexaduo is proven to be the one NexaDuo/mARC row.
  const prove = (markets, rows, when) => {
    const { cls } = registrationCheck(h, markets, rows);
    if (cls.kind === 'match') return;
    title = `${h}: nexaduo is not registered from ${SLUG} ${when}; retry (review first):`;
    retry = [`${h} ${REMOVE.join(' ')}`, `${h} ${ADD.join(' ')}`, ...bindCmds(h, bindModes(h, rows, f.targets, opts))];
    throw new Error(`nexaduo is not a verified ${SLUG} registration ${when} (${cls.reason})`);
  };
  try {
    if ((await listed()).length) throw new Error('nexaduo is still listed after marketplace remove; not adding');
    try { await run(h, ADD); } catch { throw new Error('nexaduo is now unregistered: marketplace add failed'); }
    const added = await listed();
    if (!added.length) throw new Error('nexaduo is now unregistered: marketplace add failed');
    let rows = parsePlugins(h, await run(h, listArgs(h)));
    prove(added, rows, 'after add');
    title = `${h}: failed after re-registration; retry (review first):`;
    retry = installs(f.targets);
    // Installs that survived the remove still point at the old source: the
    // requested install scope is re-run, surviving update scopes are updated.
    const todo = bindModes(h, rows, f.targets, opts);
    let failed = f.skipped.length > 0;
    const ready = [];
    for (const x of todo) {
      try {
        if (x.t.cwd && !(await stat(x.t.cwd)).isDirectory()) throw new Error('project path is not a directory');
        ready.push(x);
      } catch (e) {
        out.line(h, 'warn', `${h}: warning: skipped ${x.t.scope} scope at ${displayProject(x.t.cwd, home, platform)}: ${e.message}`);
        failed = true; leftover.push(...bindCmds(h, [x]));
      }
    }
    retry = bindCmds(h, ready);
    const options = t => t.cwd ? { cwd: t.cwd } : undefined;
    for (const [i, { t, install }] of ready.entries()) {
      const argv = install ? installArgs(h, t.scope) : updateArgs(h, t.scope)[1];
      try { await run(h, argv, options(t)); } catch (e) {
        retry = bindCmds(h, ready.slice(i));
        throw new Error(`${install ? 'reinstall' : 'update'} of ${ID} failed (${e.message}); the marketplace is registered`);
      }
      if (install && t.disabled && h === 'claude') {
        try { await run(h, ['plugin', 'disable', ID, ...scopeArgs(t.scope)], options(t)); } catch (e) {
          out.line(h, 'warn', `${h}: warning: could not re-disable ${t.scope} scope: ${e.message}`);
          failed = true; leftover.push(`${h} plugin disable ${ID} ${scopeArgs(t.scope).join(' ')}`);
        }
      }
    }
    rows = parsePlugins(h, await run(h, listArgs(h)));
    prove(await listed(), rows, 'after the reinstall');
    const after = installedRows(h, rows, opts.scope || 'user', cwd);
    if (!after.length) throw missingInstall('install', h, opts.scope || 'user', cwd, home, platform);
    if (leftover.length) out.remedy(h, `${h}: incomplete; run these manually, in the matching project directory for project/local scopes (review first):`, [...new Set(leftover)]);
    return { outcome: report(after), failed };
  } catch (e) {
    ctx.aborted = true;
    out.line(h, 'warn', `${h}: previous registration was: ${f.desc}`);
    out.remedy(h, title, [...new Set([...retry, ...leftover])]);
    throw e;
  }
}

// Native update of selected project/local installs: `claude plugin update
// marc@nexaduo --scope <scope>` with cwd = that project. One failure never
// stops the others; the return value says whether any entry failed.
async function updateScoped({ h, f, run, out, release, home, platform }) {
  if (f.action === 'none' && f.mine.length) await assertUnchanged(h, f, run);
  if (f.action !== 'update') await run(h, updateArgs(h, 'user')[0]);
  let failed = false;
  const done = [];
  for (const e of f.selected) {
    const where = displayProject(e.projectPath, home, platform);
    try {
      if (!(await stat(e.projectPath)).isDirectory()) throw new Error('project path is not a directory');
      await run(h, updateArgs(h, e.scope)[1], { cwd: e.projectPath });
      done.push(e);
    } catch (err) { out.line(h, 'warn', `${h}: warning: could not update ${e.scope} scope at ${where}: ${stripControls(err.message)}; run npx @nexaduo/marc install --all-scopes to retry`); failed = true; }
  }
  const rows = parsePlugins(h, await run(h, listArgs(h)));
  let ok = 0;
  for (const e of done) {
    const row = rows.find(r => scopedKey(r) === e.key);
    if (row && !STALE_ROW(row, release)) ok++;
    else { out.line(h, 'warn', `${h}: ${e.scope} scope at ${displayProject(e.projectPath, home, platform)} is still not at ${release.tag} after the update`); failed = true; }
  }
  out.line(h, failed ? 'warn' : 'info', `${h}: updated ${ok} of ${f.selected.length} project/local install(s)`);
  return failed;
}

// Default terminal multi-select (no dependency): a numbered list and one answer line.
async function promptScopes(entries, log) {
  log('Stale project/local installs:');
  entries.forEach((e, i) => log(`  ${i + 1}) [${e.exists ? ' ' : '-'}] ${stripControls(e.label)}`));
  const rl = createInterface({ input: process.stdin, output: process.stdout });
  try { return parseSelection(await rl.question('Update which? numbers like 1,3 | a = all existing | Enter = none: '), entries); } finally { rl.close(); }
}

export async function main(argv, { release, run = createRunner(), log = console.log,
  isTTY = Boolean(process.stdin.isTTY), selectScopes, discover = h => resolveExecutable(h), confirm, confirmLocal, cwd = process.cwd(), tmpRoot,
  env = process.env, platform = process.platform, mounts = windowsMounts(platform),
  home = (platform === 'win32' ? env.USERPROFILE || env.HOME : env.HOME || env.USERPROFILE) || os.homedir(), stdoutIsTTY = Boolean(process.stdout.isTTY), columns = process.stdout.columns,
  style = createStyle({ env, isTTY: stdoutIsTTY, platform }), stderr = process.stderr,
  progress = createProgress({ stream: stderr, env, unicode: style.unicode, timeoutMs: COMMAND_TIMEOUT_MS }) } = {}) {
  // #498: every native command shows what runs, for how long, against which limit;
  // the status line is cleared before any normal output.
  const runNative = run, logLine = log;
  run = (...a) => progress.track(`running ${a[0]} ${(a[1] || []).join(' ')}`, () => runNative(...a));
  log = (...a) => { progress.clear(); logLine(...a); };
  // The status line never outlives main: it is cleared on return and on throw (#502).
  try {
    const opts = parseArgs(argv);
    if (opts.help) { log(HELP); return 0; }
    if (tagToNpm(release.tag) !== release.npm) throw new Error('Invalid embedded release version');
    if (opts.version && opts.version !== release.tag) {
      const mapped = tagToNpm(opts.version);
      const rest = argv.filter((v, i) => v !== '--version' && argv[i - 1] !== '--version');
      makeOut(log, style).cmdLine(`Use npx @nexaduo/marc@${mapped} ${rest.join(' ')}`);
      return 1;
    }
    if (!opts.yes && !isTTY && !opts.dryRun && opts.command !== 'doctor') throw new Error('Non-TTY execution requires --yes');
    if (!opts.harnesses.length) opts.harnesses = HARNESSES.filter(h => { try { discover(h); return true; } catch { return false; } });
    if (!opts.harnesses.length) throw new Error('No supported harness found on PATH');
    if (opts.scope && !opts.harnesses.includes('claude')) throw new Error('--scope requires Claude');
    if (opts.allScopes && !opts.harnesses.includes('claude')) throw new Error('--all-scopes requires Claude');
    const out = makeOut(log, style, { columns });
    out.header(release, opts.command);
    if (opts.deprecatedUpdate) out.deprecated('update is deprecated: it is now an alias for install, which also updates a stale install');
    if (opts.deprecatedForceLocal) out.deprecated('--force-local is deprecated and ignored; --force now covers local sources with a typed confirmation');
    if (opts.dryRun) out.note('dry run: no changes will be made');
    else if (style.enabled) log('');
    const fstate = new Map(), ctx = { aborted: false };
    const replacing = h => fstate.get(h)?.action === 'replace';
    let status = 0;
    // #498: read, choose and print one harness at a time, so a slow harness never
    // holds back the sections already known.
    for (const p of plan(opts)) {
      const h = p.harness;
      if (opts.command === 'install' && h !== 'agy') {
        fstate.set(h, await readState(h, { opts, run, cwd, home, platform, release, env, mounts }));
      } else if (opts.command === 'install' && opts.dryRun) {
        try {
          fstate.set(h, { mine: parsePlugins(h, await run(h, listArgs(h))) });
        } catch (error) { fstate.set(h, { action: 'error', error }); }
      }
      const f = fstate.get(h);
      if (opts.dryRun && f && f.action !== 'error') {
        const installs = f.mine.map(r => `${safeVersion(r.version)} (${r.enabled === false ? 'disabled' : r.enabled === true ? 'enabled' : 'activation unknown'})`);
        const scope = h === 'claude' ? ` at ${opts.scope || 'user'} scope` : '';
        const registration = f.cls?.kind ?? (f.registered === false ? 'absent' : 'ambiguous');
        const source = h === 'agy' ? '' : `. nexaduo registration: ${registration}`;
        out.line(h, 'info', `${h}: installed state${scope}: ${installs.join(', ') || 'absent'}${source}`);
      }
      // #466: choose which stale project/local installs to update. Only the chosen,
      // existing entries are ever written; hints cover the rest.
      if (f?.scoped?.length && ['none', 'update'].includes(f.action)) {
        const labelled = f.scoped.map(e => ({ ...e, label: `${displayProject(e.projectPath, home, platform)}  ${e.scope}  ${safeVersion(e.version)} -> ${release.tag}${e.exists ? '' : '  (missing: directory gone, not updated)'}` }));
        let chosen = [];
        if (opts.allScopes) chosen = labelled.filter(e => e.exists);
        else if (isTTY && !opts.yes && !opts.dryRun && labelled.some(e => e.exists)) {
          progress.clear();
          chosen = selectScopes ? await selectScopes(labelled) : await promptScopes(labelled, log);
        }
        const ok = new Set(labelled.filter(e => e.exists).map(e => e.key));
        f.selected = labelled.filter(e => ok.has(e.key) && (chosen ?? []).some(c => c === e || c?.key === e.key));
        f.unselected = labelled.filter(e => !f.selected.includes(e));
      }
      const section = () => {
        if (opts.force && p.harness === 'agy') out.line('agy', 'info', 'agy: --force not applicable');
        if (f?.note) out.line(p.harness, 'info', `${p.harness}: ${opts.force ? '--force: ' : ''}${f.note}`);
        if (f?.action === 'error') {
          out.line(p.harness, 'warn', `${p.harness}: ${opts.force ? '--force: ' : ''}cannot read ${h === 'agy' ? 'installed' : 'registration'} state: ${stripControls(f.error.message)}`);
          return;
        }
        const chosenKeys = new Set((f?.selected ?? []).map(e => e.key));
        for (const hint of f?.hints ?? []) if (!chosenKeys.has(hint.key)) out.line(p.harness, 'info', hint.text);
        // With a user-scope install present, the 'none' branch below prints the same line: say it once.
        if (f?.scopedBlocked && !f.registered && !f.mine.length) out.line(p.harness, 'warn', NO_MARKET(p.harness));
        const fixable = (f?.unselected ?? []).filter(e => e.exists);
        if (fixable.length && !opts.allScopes && !opts.scope) out.line(p.harness, 'info', `${p.harness}: ${fixable.length} project/local install(s) out of date; run npx @nexaduo/marc install --all-scopes (or install in a terminal to choose)`);
        for (const row of f?.unavailable ?? []) reportScopedDirectory(out, row, home, platform);
        if (['replace', 'update', 'refuse'].includes(f?.action)) {
          for (const l of forceLines(p.harness, f, opts, home, platform)) out.line(p.harness, l.role, l.text);
          if (f.action === 'refuse') f.shown = true;
        } else if (f?.action === 'none' && f.mine.length) {
          // 'none' with a registered matching marketplace means current; without one the version was never checked.
          if (!f.registered) out.line(p.harness, 'warn', NO_MARKET(p.harness));
          else if (!f.note) out.line(p.harness, 'info', `${p.harness}: already current`);
        }
        else for (const args of p.commands) out.line(p.harness, 'cmd', `${p.harness} ${args.join(' ')}`);
        if (f?.selected?.length) {
          if (f.action !== 'update') out.line(p.harness, 'cmd', `${p.harness} ${updateArgs(p.harness, 'user')[0].join(' ')}`);
          for (const e of f.selected) {
            out.line(p.harness, 'cmd', `${p.harness} ${updateArgs(p.harness, e.scope)[1].join(' ')}   (cwd ${displayProject(e.projectPath, home, platform)})`);
            out.line(p.harness, 'warn', `Claude may edit ${displayProject(path.join(e.projectPath, '.claude', settingsFile(e.scope)), home, platform)} (${e.scope} scope)`);
          }
        }
      };
      section();
      if (p.harness === 'claude' && opts.command !== 'doctor' && !replacing('claude')) {
        const scope = opts.scope || 'user';
        if (scope !== 'user') out.line('claude', 'warn', `Claude may edit ${displayProject(path.join(cwd, '.claude', settingsFile(scope)), home, platform)} (${scope} scope)`);
      }
    }
    out.flush();
    if (opts.dryRun) return [...fstate.values()].some(f => f.action === 'error') ? 1 : status;
    // Skip the prompt when nothing would be written: every harness is refused, unreadable or already current.
    const writesFor = h => { const f = fstate.get(h); return !f || ['replace', 'update'].includes(f.action) || (f.action === 'none' && !f.mine.length) || f.selected?.length > 0; };
    if (!opts.yes && opts.command !== 'doctor' && opts.harnesses.some(writesFor)) {
      let accepted;
      const removes = [...fstate.values()].filter(f => f.action === 'replace').length;
      const question = removes ? `Run this plan? It removes ${removes} marketplace registration(s)` : 'Run this plan?';
      progress.clear();
      if (confirm) accepted = await confirm(question);
      else {
        const rl = createInterface({ input: process.stdin, output: process.stdout });
        try { accepted = /^y(es)?$/i.test((await rl.question(`${question} ${style.paint('dim', '[y/N]')} `)).trim()); } finally { rl.close(); }
      }
      if (!accepted) return 1;
    }
    // A local or unverifiable replace needs a typed answer from a terminal: --yes never counts.
    for (const [h, f] of fstate) {
      if (f.action !== 'replace' || !f.typed) continue;
      if (opts.yes || !isTTY) {
        fstate.set(h, { ...f, action: 'refuse', remedyAfter: true, message: `--force refused: ${f.cls.reason} (found ${f.desc}); a local or unverifiable registration is only replaced after a typed confirmation in a terminal; registration preserved. Rerun npx @nexaduo/marc install --force interactively without --yes, or run the commands below.` });
        continue;
      }
      const question = `${h}: nexaduo is registered from ${f.desc} (${f.cls.reason}). This may be a development clone. Type replace to remove it and register ${SLUG}, or press Enter to keep it: `;
      let typed;
      progress.clear();
      if (confirmLocal) typed = await confirmLocal(question);
      else {
        const rl = createInterface({ input: process.stdin, output: process.stdout });
        try { typed = await rl.question(question); } finally { rl.close(); }
      }
      if (String(typed ?? '').trim() !== 'replace') fstate.set(h, { ...f, action: 'refuse', quiet: true, message: `kept ${f.desc}; not confirmed; registration preserved` });
    }
    const results = [];
    for (const h of opts.harnesses) {
      let failed = false, outcome, threw = false, detail, notInstalled = false, scopedRan = false;
      const f = fstate.get(h);
      const report = rows => {
        const { found, stale } = versionState(rows, release);
        if (rows.some(r => r.enabled === false)) {
          if (!stale && rows.length === 1) disabledHint(h, rows[0], out, opts.scope || 'user', cwd, home, platform);
          else out.line(h, 'warn', `${h}: marc is installed but disabled`);
        }
        if (stale) {
          // No registered marketplace: plain install cannot fix it, so name the command that does (#466).
          const fix = f?.registered === false ? `register the marketplace with \`${h} plugin marketplace add ${SLUG}\`, then rerun \`npx @nexaduo/marc install\`` : 'run `npx @nexaduo/marc install`';
          out.line(h, 'warn', `${h}: already installed at ${found} (launcher release ${release.tag}); ${fix}`);
          return 'STALE';
        }
        out.line(h, 'info', `${h}: already installed at ${found}`);
        return 'OK';
      };
      try {
        if (opts.command === 'doctor') {
          const d = await doctor(h, run, release, out, opts.scope, home, platform, env, mounts);
          outcome = d.state === 'FAILED' ? undefined : d.state; failed = d.state === 'FAILED'; detail = d.detail;
        } else if (h === 'agy' && ['install', 'update'].includes(opts.command)) {
          const disabled = await installAgy({ run, release, tmpRoot, platform });
          if (disabled) disabledHint(h, disabled, out, 'user', cwd, home, platform);
        } else if (f?.action === 'error') {
          throw f.error;
        } else if (f?.action === 'refuse') {
          if (!f.quiet && !f.remedyAfter) manualRemedy(h, out, opts.scope);
          if (!f.mine.length) { notInstalled = true; out.line(h, 'info', `${h}: marc not installed`); }
          // The plan already printed this refusal: keep it as the result detail, do not repeat it.
          if (!f.remedyAfter && f.shown) { out.keep(h, `${h}: ${f.message}`); failed = true; threw = true; }
          else if (!f.remedyAfter) throw new Error(f.message);
          else { out.line(h, 'error', `${h}: ${f.message}`); manualRemedy(h, out, opts.scope); failed = true; threw = true; } // message points at "the commands below": print it first, then the remedy block
        } else if (f?.action === 'replace') {
          const r = await forceReplace({ h, f, run, out, ctx, report, opts, cwd, home, platform });
          outcome = r.outcome; failed = r.failed;
        } else if (f?.action === 'update') {
          const scope = opts.scope || 'user';
          const [market, plugin] = updateArgs(h, scope);
          await assertUnchanged(h, f, run);
          await run(h, market);
          await run(h, plugin, scope === 'user' || h !== 'claude' ? undefined : { cwd });
          const rowsAfter = parsePlugins(h, await run(h, listArgs(h)));
          const after = installedRows(h, rowsAfter, scope, cwd);
          if (!after.length) throw missingInstall('update', h, scope, cwd, home, platform);
          outcome = report(after);
          if (f.catalog && outcome === 'OK' && await catalogBehind(h, enrichMarketplaces(h, parseMarketplaces(h, await run(h, MLIST)), rowsAfter), rowsAfter, after, release, { ...env, HOME: home }, platform)) {
            manualRemedy(h, out, scope);
            throw new Error('the marketplace catalog still does not point at the release after the update; re-registering (the manual remedy above) only helps if the upstream catalog already carries the release pointer; run npx @nexaduo/marc doctor to check');
          }
        } else if (opts.command === 'install') {
          const scope = opts.scope || 'user';
          if (f.mine.length) outcome = report(f.mine);
          else {
            await assertUnchanged(h, f, run);
            if (!f.registered) {
              await run(h, ADD);
              let check;
              try {
                const markets = parseMarketplaces(h, await run(h, MLIST));
                const rows = parsePlugins(h, await run(h, listArgs(h)));
                check = registrationCheck(h, markets, rows);
              } catch {
                out.remedy(h, `${h}: Manual remedy (review first):`, [
                  `${h} ${MLIST.join(' ')}`, 'npx @nexaduo/marc install',
                ]);
                throw new Error(`cannot verify ${SLUG} registration after add; no plugin install attempted`);
              }
              if (check.cls.kind !== 'match') {
                const found = check.found.map(row => describeForPlan(row, home, platform)).join('; ') || 'none';
                if (check.found.length) manualRemedy(h, out, scope);
                else out.remedy(h, `${h}: Manual remedy (review first):`, [
                  `${h} ${ADD.join(' ')}`, 'npx @nexaduo/marc install',
                ]);
                throw new Error(`nexaduo is not a verified ${SLUG} registration after add (${check.cls.reason}; found ${found}); no plugin install attempted`);
              }
            }
            else out.line(h, 'dim', `${h}: nexaduo already registered from ${SLUG}; skipping add`);
            await run(h, installArgs(h, scope));
            const after = installedRows(h, parsePlugins(h, await run(h, listArgs(h))), scope, cwd);
            if (!after.length) throw missingInstall('install', h, scope, cwd, home, platform);
            outcome = report(after);
          }
        } else {
          for (const args of plan({ ...opts, harnesses: [h] })[0].commands) await run(h, args);
        }
        if (f?.selected?.length && ['none', 'update'].includes(f.action)) {
          scopedRan = true;
          if (await updateScoped({ h, f, run, out, release, home, platform })) failed = true;
        }
      } catch (e) {
        if (f?.selected?.length && !scopedRan) out.line(h, 'warn', `${h}: skipped the selected project/local updates because an earlier step failed: ${f.selected.map(x => `${x.scope} ${displayProject(x.projectPath, home, platform)}`).join(', ')}`); out.line(h, 'error', `${h}: ${e.message}`); failed = true; threw = true; }
      if (opts.allScopes && f?.scopedBlocked && !f.registered) {
        out.line(h, 'warn', `${h}: --all-scopes updated nothing: the nexaduo marketplace is not registered`);
        failed = true;
      }
      const state = failed ? 'FAILED' : outcome || 'OK';
      results.push({ harness: h, state, detail: notInstalled ? `not installed; ${out.detail(h)}` : opts.command === 'doctor' && !threw ? detail : out.detail(h) });
      if (state !== 'OK') status = 1;
    }
    out.results(results);
    return status;
  } finally {
    progress.clear();
  }
}
