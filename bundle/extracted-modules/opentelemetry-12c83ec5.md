#!/usr/bin/env node
// Convert a React design system into the claude.ai/design DS-project layout.
// Two source shapes feed the same Source seam (see lib/source-*.mjs):
// storybook (.storybook/ + storybook-static) and package (dist + .d.ts,
// enriched from src/ when present). The output is identical regardless: root
// _ds_bundle.js (IIFE -> window.<Namespace> with a first-line `/* @ds-bundle:
// {...} */` header), root styles.css, per-component .d.ts/.prompt.md/<Name>.html.
// The claude.ai/design app's self-check regenerates the adherence config and
// ds_manifest.
//
// lib/emit.mjs + lib/bundle.mjs are the app contract surface - agent never
// edits. Discovery (lib/source-*.mjs) is heuristic; each heuristic has a
// cfg override (grep ASSUMPTION) so non-matching repos write config, not code.
//
// Usage:
//   node package-build.mjs --config .design-sync/config.json \
//     --node-modules ./node_modules \
//     --entry ./dist/index.js \
//     --storybook-static ./storybook-static \
//     --out ./ds-bundle

import {
  appendFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  realpathSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { createHash } from 'node:crypto';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

// Repo-local script overrides: a repo can commit `.design-sync/overrides/<name>.mjs`
// to fork a single adapter for its own quirks. Resolved relative to this
// script's own ./lib/ so cwd doesn't matter.
const BUNDLED_LIB = new URL('./lib/', import.meta.url);
const REPO_LIB = resolve('.design-sync', 'overrides');
// Scanned up front (not accumulated via loadLib) so the [OVERRIDE*]
// cross-check below sees forks whose loadLib runs after it.
const forkedLibs = new Set(
  existsSync(REPO_LIB) ? readdirSync(REPO_LIB).filter((f) => f.endsWith('.mjs')) : [],
);
if (forkedLibs.has('sync-hashes.mjs')) {
  console.error('[OVERRIDE_FORBIDDEN] sync-hashes.mjs cannot be forked \u2014 the sidecar, the grading harnesses, and remote-diff must share one recipe or carry-forward becomes unsound');
  process.exit(1);
}
if (forkedLibs.has('preview-gen-package.mjs')) {
  console.error('[OVERRIDE_DEAD] .design-sync/overrides/preview-gen-package.mjs is never loaded \u2014 the package-shape generated-preview tier is gone. Author .design-sync/previews/<Name>.tsx instead; delete the fork (and its cfg.libOverrides entry). NOTE: any fork add/delete moves the grade contract for every component \u2014 pair the deletion with a full build and expect a one-time full re-verify on the next sync.');
}
// A fork made from an older copy keeps that copy's build step. Warned, not refused: a fork is the repo's own code, and
// with a reference storybook already built it never reaches that step. Matches the word only at the start of a string, as a
// spawn or an exec names it, so the mention in today's copy, in a comment, doesn't trigger it.
if (forkedLibs.has('source-storybook.mjs') && /['"`]npx(?:\.cmd)?['"`\s]/.test(readFileSync(join(REPO_LIB, 'source-storybook.mjs'), 'utf8'))) {
  console.error('[OVERRIDE_NPX] .design-sync/overrides/source-storybook.mjs runs npx. If it builds the reference storybook that way, copy installedStorybook() and the build step of resolveStorybook() into it from .ds-sync/lib/source-storybook.mjs.');
}
// Repo-local fork (.design-sync/overrides/<name>.mjs) wins, else the bundled copy.
async function loadLib(name) {
  if (forkedLibs.has(`${name}.mjs`)) {
    return import(pathToFileURL(join(REPO_LIB, `${name}.mjs`)).href);
  }
  return import(new URL(`${name}.mjs`, BUNDLED_LIB).href);
}
const { gitWorkspaceRoot, validateConfig } = await loadLib('common');
const { bundleExportEvidence, bundleToIife, reactShim, resolveDistEntry, stampHeader, tsconfigPathsPlugin } = await loadLib('bundle');
const { copyTokens, extractFonts, rewriteBundleFontFaces, writeStylesCss } = await loadLib('css');
const { exportedNames, findTypesRoot, isComponentName, jsdocFor, loadDts, partitionSubcomponents, propsBodyFor, smartDefaultProps } = await loadLib('dts');
const { emitBuildMeta, emitPerComponent, emitReadme, emitReviewPage, vendorReact } = await loadLib('emit');
const { buildPreviews, writePreviewFiles } = await loadLib('previews');
const { discoverDocs, emitGuidelines, ingestDoc } = await loadLib('docs');
const { detectShape } = await loadLib('detect');
const { resolvePackage } = await loadLib('source-kit');
const { bundlePreviewDecorators, resolveStorybook } = await loadLib('source-storybook');

// -- flags + config -------------------------------------------------------
const argv = process.argv.slice(2);
function flag(name, dflt) {
  const i = argv.indexOf(`--${name}`);
  if (i < 0) return dflt;
  return argv[i + 1];
}
const CONFIG_PATH = flag('config');
let cfg = {};
if (CONFIG_PATH) {
  try { cfg = JSON.parse(readFileSync(CONFIG_PATH, 'utf8')); }
  catch (e) { console.error(`[CONFIG] ${CONFIG_PATH}: ${e.message}`); process.exit(1); }
  // Strict key validation (the driver pre-flights this too; repeated here so
  // direct invocations get the same contract). A forked common.mjs from
  // before the validator simply skips the check.
  const cfgErrors = validateConfig?.(cfg) ?? [];
  if (cfgErrors.length) {
    for (const e of cfgErrors) console.error(`\u2717 config: ${e}`);
    console.error(`[CONFIG] ${CONFIG_PATH}: ${cfgErrors.length} error(s) \u2014 fix the config and re-run`);
    process.exit(1);
  }
}
// CLI flags override config values.
const NODE_MODULES = flag('node-modules') && resolve(flag('node-modules'));
const INPUTS = flag('inputs', NODE_MODULES ? dirname(NODE_MODULES) : '.');
const PKG = cfg.pkg;
const TOKENS_PKG = cfg.tokensPkg;
let GLOBAL = cfg.globalName; // normalized to a valid id below, derived from pkg name if unset
const OUT = flag('out');
const PROVIDER = cfg.provider ?? null; // {component, props, inner?}
const TOKENS_GLOB = cfg.tokensGlob ?? null;
// cwd-relative like cfg.entry/cfg.storybookStatic - NOT config-file-relative
// (most other cfg paths are package-relative via cfgPath) - so the value
// survives the config's move into .design-sync/ (a committed root-relative
// value resolves identically from either location).
const SB_CONFIG_DIR = flag('storybook-config', null)
  ?? (cfg.storybookConfigDir ? resolve(cfg.storybookConfigDir) : null);
const SB_STATIC = flag('storybook-static', cfg.storybookStatic);
// Package shape reads src/ directly; set cfg.srcDir to override.
const OVERRIDES = cfg.overrides ?? {};
const TITLE_MAP = cfg.titleMap ?? {};
// cfg.libOverrides declares which .design-sync/overrides/ forks exist and why.
// Cross-check so an undocumented fork (or a declared-but-missing one) is loud.
const LIB_OVERRIDES = cfg.libOverrides ?? {};
for (const f of forkedLibs) {
  // Dead fork already diagnosed above - an affirmative "[OVERRIDE] using"
  // line for a module that is never loaded would be a lie.
  if (f === 'preview-gen-package.mjs') continue;
  console.error(LIB_OVERRIDES[f]
    ? `[OVERRIDE] using .design-sync/overrides/${f} \u2014 ${LIB_OVERRIDES[f]}`
    : `[OVERRIDE_UNDECLARED] .design-sync/overrides/${f} is forked but not in cfg.libOverrides \u2014 add it with a one-line reason`);
}
for (const f of Object.keys(LIB_OVERRIDES)) {
  if (!forkedLibs.has(f)) console.error(`[OVERRIDE_MISSING] cfg.libOverrides declares "${f}" but .design-sync/overrides/${f} doesn't exist`);
}

if (!NODE_MODULES || !PKG || !OUT) {
  console.error('required: --config --node-modules --out');
  process.exit(1);
}

// Derive window.<Namespace> from a DS/package name - mirrors the
// claude.ai/design app's namespace derivation so a CLI-built bundle and an
// app-rebuilt one land on the same global. PascalCase the alnum runs; prefix
// `Ds` if it would start with a digit; fall back to `Ds`. globalName
// (config/--global) overrides the source string but is still normalized, so
// the header and the IIFE global agree.
function toNamespace(name) {
  const ns = String(name ?? '')
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean)
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join('');
  return !ns ? 'Ds' : /^[0-9]/.test(ns) ? 'Ds' + ns : ns;
}

// In the DS's own source repo, node_modules/<pkg> doesn't exist (npm won't
// self-install). --entry points at the built dist directly; we then walk up
// to find its package.json.
const ENTRY_OVERRIDE = flag('entry', cfg.entry);
// --skip-dts: skip the per-component ts-morph type resolution (the slow part of
// emit on large DSes). Component discovery/filtering still runs; emitted .d.ts
// bodies are stubs, so package-validate hard-fails [DTS_STUBBED] - intermediate
// fix-loop builds only, never the final build before the upload gate.
const SKIP_DTS = process.argv.includes('--skip-dts');
let PKG_DIR;
if (ENTRY_OVERRIDE) {
  // Walk up to the package's REAL package.json - one with a name. Skip the
  // type-marker stubs ({"type":"module"} files dropped into dist/esm|cjs
  // subtrees): stopping at one truncates the walk inside dist/, reporting
  // version 0.0.0 and hiding src/ and the shipped stylesheet.
  let d = dirname(resolve(ENTRY_OVERRIDE));
  let named = null, first = null;
  while (d !== dirname(d)) {
    try {
      const j = JSON.parse(readFileSync(join(d, 'package.json'), 'utf8'));
      first ??= d;
      if (j.name) { named = d; break; }
    } catch { /* missing or unparsable - keep walking */ }
    d = dirname(d);
  }
  PKG_DIR = named ?? first ?? dirname(resolve(ENTRY_OVERRIDE));
} else {
  PKG_DIR = join(NODE_MODULES, PKG);
}
const pkgJson = existsSync(join(PKG_DIR, 'package.json'))
  ? JSON.parse(readFileSync(join(PKG_DIR, 'package.json'), 'utf8'))
  : { name: PKG };
// VERSION goes into README.md which reaches the design agent - semver-only.
const VERSION = /^\d+\.\d+\.\d+[\w.+-]*$/.test(pkgJson.version ?? '') ? pkgJson.version : '0.0.0';
// Generic pkg names (e.g. "app") -> prefer the DS dir's own name.
const GENERIC_PKG = new Set(['app', 'root', 'frontend', 'web', 'www', 'monorepo', '']);
const pkgNameForNs = GENERIC_PKG.has((pkgJson.name ?? '').toLowerCase()) ? basename(PKG_DIR) : pkgJson.name;
GLOBAL = toNamespace(GLOBAL || pkgNameForNs || PKG);
console.error(`» ${PKG}@${VERSION} \u2192 ${OUT} (window.${GLOBAL})`);

// -- reset out dir --------------------------------------------------------
// Guard: refuse to rm -rf cwd, $HOME, /, anything in the durable
// .design-sync/ tree (user previews/notes/forks live there - no marker file
// can ever authorize wiping it), or a non-empty dir that isn't a prior
// bundle (no _ds_bundle.js and no .ds-bundle marker). --out is user-supplied.
{
  const outAbs = resolve(OUT);
  const durable = resolve('.design-sync');
  const unsafe = [resolve('/'), resolve(process.env.HOME ?? '/nonexistent'), process.cwd(), durable].includes(outAbs)
    || outAbs.startsWith(durable + sep)
    || (existsSync(outAbs) && statSync(outAbs).isDirectory() && !existsSync(join(outAbs, '_ds_bundle.js')) && !existsSync(join(outAbs, '.ds-bundle')) && readdirSync(outAbs).length > 0)
    || (existsSync(outAbs) && !statSync(outAbs).isDirectory());
  if (unsafe) { console.error(`[OUT_UNSAFE] refusing to rm ${outAbs} \u2014 point --out at an empty dir or a prior bundle (never inside .design-sync/)`); process.exit(1); }
}
rmSync(OUT, { recursive: true, force: true });
mkdirSync(join(OUT, '_vendor'), { recursive: true });
mkdirSync(join(OUT, 'components'), { recursive: true });
// Marker written early so a mid-run failure (which leaves OUT populated
// before _ds_bundle.js exists) doesn't trip [OUT_UNSAFE] on the next self-heal
// iteration. The guard above treats either file as "prior bundle output".
writeFileSync(join(OUT, '.ds-bundle'), '');
mkdirSync(join(OUT, 'tokens'), { recursive: true });
mkdirSync(join(OUT, 'guidelines'), { recursive: true });

// -- shape detect -> adapter -> Source --------------------------------------
await vendorReact({ nodeModules: NODE_MODULES, out: OUT });

const autodetected = detectShape({ INPUTS, SB_STATIC, SB_CONFIG_DIR });
const shape = cfg.shape ?? autodetected;
if (shape !== 'storybook' && shape !== 'package') {
  console.error(`[CONFIG] cfg.shape must be 'storybook' or 'package', got ${JSON.stringify(cfg.shape)}`);
  process.exit(1);
}
console.error(`  source shape: ${shape}${cfg.shape ? ' (from cfg.shape)' : ''}`);
if (cfg.shape && cfg.shape !== autodetected)
  console.error(`[CONFIG] cfg.shape=${cfg.shape} overrides auto-detected '${autodetected}'`);

// Storybook shape generates previews from story modules. The package shape
// has no generated tier - previews are authored (.design-sync/previews/) or
// the component ships the floor card.
const { generatePreviewSource } = shape === 'storybook'
  ? await loadLib('preview-gen-storybook')
  : { generatePreviewSource: () => null };

// Storybook bundles the package's real dist entry; package shape resolves its
// own (dist if present, else synth from src/).
const distEntry =
  shape === 'storybook'
    ? resolveDistEntry({ pkgDir: PKG_DIR, pkgJson, override: ENTRY_OVERRIDE, pkgName: PKG })
    : null;
if (distEntry) console.error(`  entry: ${relative(NODE_MODULES, distEntry)}`);

// Compute the package's export set up front so the storybook adapter's
// titleParts can match 3-level titles (Category/Component/Story) against it.
const exportedSet = exportedNames(PKG_DIR, pkgJson);

const adapters = { storybook: resolveStorybook, package: resolvePackage };
const src = await adapters[shape]({
  INPUTS, SB_CONFIG_DIR, SB_STATIC, NODE_MODULES, OUT,
  PKG, PKG_DIR, pkgJson, ENTRY_OVERRIDE, entry: distEntry,
  titleMap: TITLE_MAP, exportedSet, cfg,
});

// Extra packages to merge into window.<GLOBAL> alongside the DS entry.
// Auto-detect icon sibling packages (same scope, name ends in /icons or
// /icons-react, installed) - otherwise icon components the design agent
// reaches for aren't on the global. cfg.extraEntries is the manual override.
// Match any dep whose name ends in `icons`/`icon`/`icons-react` AND whose
// scope either matches the DS scope OR squash-matches the DS name (covers
// unscoped DSes with scoped icon siblings, e.g. `<pkg>` -> `@<pkg>/icons`).
const scope = PKG.startsWith('@') ? PKG.split('/')[0] : null;
const pkgSquash = PKG.replace(/^@/, '').replace(/[^a-z0-9]/gi, '').toLowerCase();
const depNames = Object.keys({ ...pkgJson.dependencies, ...pkgJson.peerDependencies });
const iconSiblings = depNames.filter((d) => {
  if (d === PKG || !/(?:^|[\/-])icons?(?:-react)?$/i.test(d)) return false;
  if (!existsSync(join(NODE_MODULES, d, 'package.json'))) return false;
  if (scope && d.startsWith(scope + '/')) return true;
  if (pkgSquash.length < 3) return false;  // too broad to squash-match safely
  const dScope = d.startsWith('@') ? d.split('/')[0] : d;
  return dScope.replace(/^@/, '').replace(/[^a-z0-9]/gi, '').toLowerCase().startsWith(pkgSquash);
});
const extraEntries = [...new Set([...(cfg.extraEntries ?? []), ...iconSiblings])];

// cfg.* path fields (cssEntry, tsconfig, extraFonts) come from
// .design-sync/config.json, which is part of the synced repo and so
// untrusted when syncing a third-party DS. Each resolved path must land
// inside a fixed root: absolute paths, ../ escapes past the root, and
// symlinks pointing outside it are rejected rather than read/copied.
// workspaceRoot = the git repo enclosing dirname(NODE_MODULES), else
// dirname(NODE_MODULES) itself (not INPUTS - --inputs can point at a source
// subtree that doesn't contain PKG_DIR; see gitWorkspaceRoot in lib/common.mjs
// for why the git repo is the right ceiling). realpath + path.relative so
// Windows case-insensitivity and symlink targets are handled by node.
// Per-field bounds: cssEntry stays bounded to PKG_DIR (its content is
// uploaded verbatim, so a path anywhere under workspaceRoot would let a
// malicious dep's config exfiltrate project-root files); tsconfig,
// extraFonts, docsDir, and guidelinesGlob are bounded to workspaceRoot -
// guideline .md/.mdx files and docsDir bodies DO reach the upload
// (near-)verbatim, so this bound is the only thing standing between a
// hostile config and shipping repo files: it admits only
// explicitly-configured paths, only inside this git repo, only doc and
// font content types, and nothing is ever scanned ambiently at this root.
const workspaceRoot = gitWorkspaceRoot(realpathSync(dirname(NODE_MODULES)));
const pkgRoot = realpathSync(PKG_DIR);
const outside = (real, root) => {
  const r = relative(root, real);
  return r.startsWith('..') || isAbsolute(r);
};
function cfgPath(rel, field, root) {
  if (rel == null) return undefined;
  const p = resolve(PKG_DIR, rel);
  if (!existsSync(p)) { console.error(`  ! ${field}: ${rel} not found \u2014 skipped`); return undefined; }
  if (outside(realpathSync(p), root)) {
    console.error(`  ! ${field}: ${rel} resolves outside ${root === pkgRoot ? 'the package' : 'the workspace root'} \u2014 skipped`);
    return undefined;
  }
  // Return the resolved path, not the realpath: downstream dirname-relative
  // resolution (tsconfig baseUrl, extractFonts srcDir) must match the
  // non-canonical paths the rest of the build uses, or e.g. `@/lib/utils`
  // aliases break on macOS where /var is a symlink to /private/var.
  return p;
}

let bundleEntry = src.entry;
if (extraEntries.length) {
 