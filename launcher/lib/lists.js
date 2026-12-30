// Native CLI output is untrusted: print only a VERSION-shaped value.
export const safeVersion = v => /^v?[0-9]{2}\.[0-9]{1,2}\.[0-9]{1,2}(?:\.[0-9]+)?$/.test(String(v ?? '')) ? String(v).replace(/^v/, '') : 'unknown';
const stripAnsi = s => s.replace(/\x1b\[[0-9;]*m/g, '');

export function parsePlugins(harness, output) {
  const text = stripAnsi(output);
  if (harness === 'copilot' && !text.trim().startsWith('[') && !text.trim().startsWith('{')) {
    // Delimit records independently of field validity. Even a bare header
    // ends the previous record, but an email alone is not a recognized list.
    const header = /^[ \t]*(?:[•*-][ \t]+)?([A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+)(?:[ \t]+([^\r\n]*))?[ \t]*$/gm;
    const entries = [...text.matchAll(header)];
    let recognized = false;
    const result = entries.flatMap((entry, index) => {
      const suffix = (entry[2] || '').trim();
      const block = text.slice(entry.index, entries[index + 1]?.index ?? text.length);
      const inline = suffix.match(/^\((v?\d+(?:\.\d+){2,3})\)(?:[ \t]+\((?:enabled|disabled)\))?$/i)?.[1];
      const field = block.match(/^[ \t]*Version:[ \t]*(v?\d+(?:\.\d+){2,3})[ \t]*$/im)?.[1];
      recognized ||= Boolean(inline || field || /^\((?:enabled|disabled)\)$/i.test(suffix));
      if (entry[1] !== 'marc@nexaduo') return [];
      const version = safeVersion(inline ?? field);
      if (version === 'unknown') throw new Error('Cannot read Copilot plugin version');
      const enabled = !/\(disabled\)$/i.test(suffix) && !/^[ \t]*Enabled:[ \t]*false\b/im.test(block);
      return [{ version, scope: '', enabled, source: block.match(/^[ \t]*Source:[ \t]*(.+)/im)?.[1] }];
    });
    if (!recognized && !/^[ \t]*(?:No plugins installed[.!]?|plugins?:[ \t]*0)[ \t]*$/im.test(text)) {
      throw new Error('Unrecognized Copilot plugin list');
    }
    return result;
  }
  let data;
  try { data = JSON.parse(text); } catch { throw new Error(`Invalid ${harness} plugin list JSON`); }
  const rows = Array.isArray(data) ? data : harness === 'codex' ? data.installed : data.imports;
  if (!Array.isArray(rows)) throw new Error(`Unrecognized ${harness} plugin list`);
  return rows.filter(p => {
    const id = p.id || p.pluginId;
    if (id) return id === 'marc@nexaduo' || (harness === 'agy' && id === 'marc');
    return p.name === 'marc' && (harness === 'agy' || (p.marketplaceName || p.marketplace) === 'nexaduo');
  }).filter(p => p.installed !== false).map(p => ({
    version: p.version, scope: p.scope || '', projectPath: p.projectPath,
    enabled: p.enabled, source: p.source, installedFrom: p.installedFrom,
    ...(harness === 'agy' && typeof p.path === 'string' && { installPath: p.path }),
    ...(p.marketplaceSource !== undefined && { marketplaceSource: p.marketplaceSource }),
  }));
}

export function parseMarketplaces(harness, output) {
  let data;
  try { data = JSON.parse(stripAnsi(output)); } catch { throw new Error(`Invalid ${harness} marketplace list JSON`); }
  // Claude returns an array; Codex has a marketplaces array (also accept its
  // name-keyed map). Keep the source fields for legacy pin diagnostics.
  const rows = Array.isArray(data) ? data : data.marketplaces;
  if (Array.isArray(rows)) return rows.filter(p => (p.name || p.marketplaceName) === 'nexaduo');
  if (rows && typeof rows === 'object') return rows.nexaduo ? [rows.nexaduo] : [];
  if (data.nexaduo) return [data.nexaduo];
  throw new Error('Unrecognized marketplace list');
}

const REPOS = new Set(['NexaDuo/mARC', 'https://github.com/NexaDuo/mARC', 'https://github.com/NexaDuo/mARC.git']);

function marketplacePinned(value) {
  if (typeof value === 'string') return value.includes('#');
  return value && typeof value === 'object' && Object.entries(value).some(([key, v]) =>
    (['ref', 'branch', 'tag', 'rev', 'commit', 'sha', 'gitRef'].includes(key) && v != null && v !== '') ||
    (['repo', 'url', 'source'].includes(key) && typeof v === 'string' && v.includes('#')) ||
    (typeof v === 'object' && marketplacePinned(v)));
}

export function marketplaceMatches(harness, market) {
  const source = market.marketplaceSource ?? market.source;
  // Reject visible pins. Codex and Copilot native lists hide the ref, so a
  // matching source alone cannot prove that their registration is unpinned.
  if (marketplacePinned(market)) return false;
  if (harness === 'claude' && source === 'github') return market.repo === 'NexaDuo/mARC';
  if (harness === 'claude' && source === 'git') return REPOS.has(market.url ?? market.repo);
  if (typeof source === 'string') return harness !== 'codex' &&
    (source === 'NexaDuo/mARC' || source === 'GitHub: NexaDuo/mARC');
  if (!source || typeof source !== 'object') return false;
  if (harness === 'codex') return (source.sourceType ?? source.source) === 'git' &&
    REPOS.has(source.sourceType ? source.source : source.url);
  if (harness === 'claude' && source.source === 'git') return REPOS.has(source.url ?? source.repo);
  return source.source === 'github' && source.repo === 'NexaDuo/mARC';
}

const TYPE_TAGS = new Set(['github', 'git', 'directory', 'local', 'file', 'url', 'git-subdir']);
const LOCAL_TYPES = new Set(['directory', 'local', 'file']);
// Source value only: root/installLocation/path are catalog cache paths and
// never describe where the registration came from.
export function sourceParts(row) {
  const raw = row.marketplaceSource ?? row.source;
  let type, value;
  if (raw && typeof raw === 'object') {
    type = raw.sourceType ?? raw.source;
    value = raw.sourceType ? raw.source : raw.repo ?? raw.url;
  } else if (typeof raw === 'string' && (row.repo ?? row.url) !== undefined) { type = raw; value = row.repo ?? row.url; }
  else if (typeof raw === 'string') { if (TYPE_TAGS.has(raw)) type = raw; else value = raw; }
  return { type: typeof type === 'string' ? type : undefined, value: typeof value === 'string' ? value : undefined, hasSource: raw != null };
}

export const looksLocal = v => /^Local: /.test(v) || /^file:/i.test(v) || /^(?:\/|\.\.?(?:[\/\\]|$)|~)/.test(v) ||
  /^[A-Za-z]:[\\/]/.test(v) || v.startsWith('\\\\');

// One classifier for doctor, install and update --force. Checked in order,
// deny by default: match | pinned | local | foreign-remote | unverifiable.
export function classifyMarketplace(harness, row) {
  if (marketplaceMatches(harness, row)) return { kind: 'match' };
  const { type, value, hasSource } = sourceParts(row);
  const t = String(type ?? '').toLowerCase(), v = (value ?? '').trim();
  const repoId = v.replace(/^GitHub: /, '').split('#')[0];
  if (marketplacePinned(row) && REPOS.has(repoId) && !LOCAL_TYPES.has(t)) return { kind: 'pinned', reason: 'pinned ref' };
  if (LOCAL_TYPES.has(t) || looksLocal(v)) return { kind: 'local', reason: 'local checkout' };
  if (/^(?:https|ssh):\/\/\S+$/i.test(v) || /^[\w.-]+@[\w.-]+:\S+$/.test(v) || /^(?:GitHub: )?[\w.-]+\/[\w.-]+$/.test(v)) {
    return { kind: 'foreign-remote', reason: 'foreign source' };
  }
  const missing = !hasSource ? 'marketplaceSource' : value === undefined || !v ?
    (t === 'github' ? 'repo' : t === 'git' ? 'url' : 'source') : undefined;
  return { kind: 'unverifiable', reason: `unverifiable source (${missing ? `missing ${missing}` : 'unrecognized form'})`, missing };
}

// Codex 0.171 on Windows omits marketplaceSource from `marketplace list`;
// `plugin list` joins by marketplace name and may still carry it.
export function enrichMarketplaces(harness, markets, rows) {
  if (harness !== 'codex') return markets;
  const src = rows.find(r => r.marketplaceSource && typeof r.marketplaceSource === 'object')?.marketplaceSource;
  return markets.map(m => src && m.marketplaceSource === undefined && m.source === undefined ? { ...m, marketplaceSource: src } : m);
}

// Native source text is untrusted. Preserve genuine path/ref text, but mask
// remote userinfo and query/fragment parameters, including key-only tokens.
function redactParams(text) {
  return text.split(/([&;])/).map((part, i) => {
    if (i % 2 || !part) return part;
    const eq = part.indexOf('=');
    return eq < 0 ? '***' : part.slice(0, eq + 1) + '***';
  }).join('');
}
function redactQuery(text) {
  const q = text.indexOf('?');
  return q < 0 ? text : text.slice(0, q + 1) + redactParams(text.slice(q + 1));
}
export function redactSource(value) {
  const v = String(value ?? '').replace(/[\p{Cc}\p{Cf}\u2028\u2029]/gu, '');
  if (looksLocal(v)) return v;
  const hash = v.indexOf('#');
  let head = hash < 0 ? v : v.slice(0, hash);
  let frag = hash < 0 ? '' : v.slice(hash + 1);
  const maskUser = user => user === 'git' ? 'git' : '***';
  // Use the last @ in userinfo, including malformed multiple-@ authorities.
  // Only the exact conventional git username is preserved.
  head = head.replace(/^([a-z][a-z0-9+.-]*:\/\/)([^/?]*@)/i,
    (_, scheme, user) => scheme + maskUser(user.slice(0, -1)) + '@')
    .replace(/^(?![a-z][a-z0-9+.-]*:\/\/)([^/\s]+)@(?=[\w.-]+:)/i,
      (_, user) => maskUser(user) + '@');
  head = redactQuery(head);
  const q = frag.indexOf('?');
  const ref = q < 0 ? frag : frag.slice(0, q);
  // Keep a normal #ref. A parameter-like fragment is treated as a query.
  if (/[=&;]/.test(ref)) frag = redactParams(ref) + (q < 0 ? '' : frag.slice(q));
  frag = redactQuery(frag);
  return head + (hash < 0 ? '' : '#' + frag);
}

// Human-readable "sourceType: X, source: Y" for a marketplace row (native CLI
// output is untrusted text).
export function describeSource(market) {
  const clean = v => redactSource(v).slice(0, 200);
  const raw = market.marketplaceSource ?? market.source;
  let type, value;
  if (raw && typeof raw === 'object') {
    type = raw.sourceType ?? raw.source;
    value = raw.sourceType ? raw.source : raw.repo ?? raw.url ?? raw.path;
  } else if (market.repo ?? market.url ?? market.path) { type = raw; value = market.repo ?? market.url ?? market.path; }
  else if (raw == null && typeof market.root === 'string') return `registered from local root ${clean(market.root)}`;
  else value = raw;
  return [type != null && `sourceType: ${clean(type)}`, `source: ${clean(value) || 'unknown'}`].filter(Boolean).join(', ');
}

export function marketplaceWarnings(marketplaces, harness) {
  const warnings = [];
  if (marketplaces.some(marketplacePinned)) warnings.push('legacy-pinned marketplace; manual re-registration required');
  if (marketplaces.some(m => !marketplacePinned(m) && !marketplaceMatches(harness, m))) {
    warnings.push('marketplace source drift; expected NexaDuo/mARC unpinned');
  }
  return warnings;
}

export function sourceHasPointer(source, tag, harness) {
  const folder = { claude: 'claude-code', copilot: 'copilot', codex: 'codex' }[harness];
  return source !== null && typeof source === 'object' && source.ref === tag &&
    source.path === `harnesses/${folder}/marc` && (harness === 'copilot' ?
      source.source === 'github' && source.repo === 'NexaDuo/mARC' :
      source.source === 'git-subdir' && source.url === 'NexaDuo/mARC');
}

// Native lists sometimes expose the catalog checkout root instead of plugin
// source details. Reading that catalog is safe; never write it or fetch a URL.
export async function readCatalogSource(harness, marketplaces, rows, env = process.env, platform = process.platform) {
  const { readFile } = await import('node:fs/promises');
  const { default: path } = await import('node:path');
  const catalog = { claude: '.claude-plugin/marketplace.json', copilot: '.github/plugin/marketplace.json', codex: '.agents/plugins/marketplace.json' }[harness];
  const roots = [];
  for (const market of marketplaces) {
    for (const key of ['root', 'path', 'installLocation', 'installedRoot']) if (typeof market[key] === 'string') roots.push(market[key]);
    if (typeof market.source === 'string' && market.source.startsWith('Local: ')) roots.push(market.source.slice(7));
  }
  for (const row of rows) if (row.installedFrom) roots.push(row.installedFrom);
  if (harness === 'copilot' && marketplaces.some(m => /^GitHub: NexaDuo\/mARC(?:#|$)/.test(m.source || ''))) {
    // Copilot reports the GitHub slug, not its checkout path. Probed with
    // 1.0.114: the checkout is in its cache home. Older versions (1.0.88) kept
    // it under the config home and may leave a stale copy, so that comes last.
    const { homedir } = await import('node:os');
    const home = env.HOME || env.USERPROFILE || homedir();
    const config = env.COPILOT_HOME || path.join(home, '.copilot');
    const cache = env.COPILOT_CACHE_HOME || (platform === 'win32' && env.LOCALAPPDATA ? path.join(env.LOCALAPPDATA, 'copilot') :
      platform === 'darwin' ? path.join(home, 'Library', 'Caches', 'copilot') :
        path.join(env.XDG_CACHE_HOME || path.join(home, '.cache'), 'copilot'));
    for (const base of [cache, path.join(config, '.cache', 'copilot')]) roots.push(path.join(base, 'marketplaces', 'NexaDuo-mARC'));
  }
  for (const root of roots.filter(p => path.isAbsolute(p))) {
    try {
      const data = JSON.parse(await readFile(path.join(root, catalog), 'utf8'));
      if (data.name !== 'nexaduo') continue;
      const entries = data.plugins.filter(p => p.name === 'marc');
      if (entries.length === 1) return entries[0].source;
    } catch { /* Absence is reported as unverified by doctor, never fetched. */ }
  }
  return null;
}
