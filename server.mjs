#!/usr/bin/env node
/**
 * QQBot 本機整合控制台（QQbotStart）
 * ------------------------------------------------------------
 * 一個常駐的小型 Node 服務，負責四件事：
 *   1. 看顧 SnowLuma / qq-bridge（+ 可選 DSH Desktop）：自動啟動、崩潰後自動重啟、退避重試。
 *   2. 在 http://localhost:3199 提供一頁式控制台：狀態、啟停、日誌、模型/provider 切換。
 *   3. 用本機 reverse proxy（3201 / 3202）把上游的 X-Frame-Options / CSP frame-ancestors 改掉，
 *      讓 qq-bridge 控制台與 SnowLuma WebUI 可以直接 iframe 嵌入（上游預設都禁止被嵌入）。
 *   4. 快速切換 qq-bridge config.json 的 dsh.provider / model / reasoningEffort（存檔 → 重啟 bridge → 驗證）。
 *
 * 只綁 127.0.0.1，沒有對外開放。新檔案都放在 D:\QQbot\QQbotStart 底下。
 */

import http from 'node:http';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import net from 'node:net';
import { spawn, execFile } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createRequire } from 'node:module';

const __filename = fileURLToPath(import.meta.url);
const ROOT = path.dirname(__filename);
const LOG_DIR = path.join(ROOT, 'logs');
const BACKUP_DIR = path.join(ROOT, 'backups');
const PUBLIC_DIR = path.join(ROOT, 'public');
fs.mkdirSync(LOG_DIR, { recursive: true });
fs.mkdirSync(BACKUP_DIR, { recursive: true });

const APP_VERSION = '1.0.0';
const START_TIME = Date.now();
const DASHBOARD_LOG = path.join(LOG_DIR, 'dashboard.log');

/* ------------------------------ 小工具 ------------------------------ */

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function pad2(n) {
  return String(n).padStart(2, '0');
}

function localStamp(date = new Date()) {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
}

function fileStamp(date = new Date()) {
  return `${date.getFullYear()}${pad2(date.getMonth() + 1)}${pad2(date.getDate())}-${pad2(date.getHours())}${pad2(date.getMinutes())}${pad2(date.getSeconds())}-${String(date.getMilliseconds()).padStart(3, '0')}`;
}

function summarizeError(error) {
  if (error === undefined || error === null) return '';
  if (typeof error === 'string') return error;
  if (error instanceof Error) return error.stack || error.message;
  try {
    return JSON.stringify(error);
  } catch {
    return String(error);
  }
}

function journal(...args) {
  const line = `[${localStamp()}] ${args.map(summarizeError).join(' ')}`;
  try {
    if (fs.existsSync(DASHBOARD_LOG) && fs.statSync(DASHBOARD_LOG).size > 3 * 1024 * 1024) {
      try { fs.renameSync(DASHBOARD_LOG, DASHBOARD_LOG + '.1'); } catch {}
    }
    fs.appendFileSync(DASHBOARD_LOG, line + '\n');
  } catch {}
  console.log(line);
}

function safeReadJson(file, fallback = null) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  } catch {
    return fallback;
  }
}

function execFileP(file, args, options = {}) {
  return new Promise((resolve) => {
    execFile(
      file,
      args,
      { timeout: options.timeout || 8000, windowsHide: true, maxBuffer: 2 * 1024 * 1024, encoding: 'utf8' },
      (error, stdout, stderr) => {
        resolve({
          ok: !error,
          code: error ? (typeof error.code === 'number' ? error.code : 1) : 0,
          stdout: String(stdout ?? ''),
          stderr: String(stderr ?? ''),
          error: error ? String(error.message ?? error) : null,
        });
      }
    );
  });
}

function tcpProbe(port, timeoutMs = 700) {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: '127.0.0.1', port });
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(timeoutMs, () => finish(false));
    socket.once('connect', () => finish(true));
    socket.once('error', () => finish(false));
  });
}

async function waitUntil(fn, timeoutMs, abortFn) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (abortFn && abortFn()) return false;
    try {
      if (await fn()) return true;
    } catch {}
    await sleep(600);
  }
  return false;
}

/* ------------------------------ 設定 ------------------------------ */

const DEFAULTS = {
  dashboardPort: 3199,
  bridgeProxyPort: 3201,
  snowlumaProxyPort: 3202,
  snowlumaDir: 'D:\\QQbot\\SnowLuma-v2.4.2-win-x64',
  // 預設用控制台旁邊的 qq-bridge/（整合後的倉庫結構）；已有獨立安裝的人在 settings.json 填 bridgeDir 即可。
  bridgeDir: path.join(ROOT, 'qq-bridge'),
  dshExe: 'D:\\QQbot\\DSHarness\\DeepSeek Harness.exe',
  dshProfileDir: path.join(os.homedir(), '.dsh', 'profiles', 'desktop'),
  autoStart: true,
  expectedBotQQ: 123456789,
};

const SETTINGS_FILE = path.join(ROOT, 'settings.json');
const settings = { ...DEFAULTS, ...(safeReadJson(SETTINGS_FILE, {}) || {}) };
// 子路徑不存在時仍保留預設（例如 settings.json 只有改一兩個欄位）
for (const key of Object.keys(DEFAULTS)) {
  if (settings[key] === undefined || settings[key] === null || settings[key] === '') settings[key] = DEFAULTS[key];
}

const PORT = Number(settings.dashboardPort) || 3199;
const BRIDGE_PROXY_PORT = Number(settings.bridgeProxyPort) || 3201;
const SNOWLUMA_PROXY_PORT = Number(settings.snowlumaProxyPort) || 3202;

const SNOWLUMA = {
  dir: settings.snowlumaDir,
  node: path.join(settings.snowlumaDir, 'node.exe'),
  entry: path.join(settings.snowlumaDir, 'index.mjs'),
  httpPort: 3000,
  wsPort: 3001,
  webPort: 5099,
  logDir: path.join(settings.snowlumaDir, 'logs'),
};

const BRIDGE = {
  dir: settings.bridgeDir,
  entry: path.join(settings.bridgeDir, 'src', 'bridge.js'),
  configFile: path.join(settings.bridgeDir, 'config.json'),
  tokenFile: path.join(settings.bridgeDir, 'state', 'console-token'),
  stateLog: path.join(settings.bridgeDir, 'state', 'bridge.log'),
  port: 3100,
};

const DSH = {
  exe: settings.dshExe,
  fallbackExe: 'E:\\DSHarness\\DeepSeek Harness.exe',
  profileDir: settings.dshProfileDir,
  patchFile: path.join(settings.dshProfileDir, 'cordis.patch.yml'),
};

const MAIWEB = {
  dir: path.join(ROOT, 'mai-web-mcp'),
  python: path.join(ROOT, 'mai-web-mcp', '.venv', 'Scripts', 'python.exe'),
  serverScript: path.join(ROOT, 'mai-web-mcp', 'server.py'),
  queryScript: path.join(ROOT, 'mai-web-mcp', 'query.py'),
  manifest: path.join(ROOT, 'mai-web-mcp', 'original', '_manifest.json'),
  restrictFile: path.join(BRIDGE.dir, 'plugins', 'qq-agent-presets', 'qq-tool-restrict.mjs'),
};

const MEDIA = {
  dir: path.join(ROOT, 'image-tools'),
  python: path.join(ROOT, 'mai-web-mcp', '.venv', 'Scripts', 'python.exe'),
  serverScript: path.join(ROOT, 'image-tools', 'server.py'),
  authScript: path.join(ROOT, 'image-tools', 'pixiv_auth.py'),
  searchScript: path.join(ROOT, 'image-tools', 'search_cli.py'),
  comfyScript: path.join(ROOT, 'image-tools', 'comfy_cli.py'),
  voiceScript: path.join(ROOT, 'image-tools', 'voice_cli.py'),
  policyFile: path.join(BRIDGE.dir, 'state', 'media-policy.json'),
  secretsFile: path.join(BRIDGE.dir, 'state', 'media-secrets.json'),
};

// bridge console port 以 config.json 為準（預設 3100）
{
  const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
  const p = Number(cfg.consolePort);
  if (Number.isInteger(p) && p > 0 && p < 65536) BRIDGE.port = p;
}

const LABELS = { snowluma: 'SnowLuma', bridge: 'qq-bridge', dsh: 'DSH Desktop' };
const DASHBOARD_BASE = `http://localhost:${PORT}`;
const BRIDGE_DIRECT = `http://localhost:${BRIDGE.port}/`;
const SNOWLUMA_DIRECT = `http://localhost:${SNOWLUMA.webPort}/`;
const BRIDGE_PROXY = `http://localhost:${BRIDGE_PROXY_PORT}/`;
const SNOWLUMA_PROXY = `http://localhost:${SNOWLUMA_PROXY_PORT}/`;

/* ------------------------------ 執行期狀態 ------------------------------ */

const svc = {
  snowluma: {
    desired: false, up: false, busy: false, everUp: false, since: null, downSince: null,
    lastError: null, attemptCount: 0, nextAttemptAt: 0, restarts: 0, attemptToken: 0,
  },
  bridge: {
    desired: false, up: false, busy: false, everUp: false, since: null, downSince: null,
    lastError: null, attemptCount: 0, nextAttemptAt: 0, restarts: 0, attemptToken: 0,
  },
  dsh: {
    desired: false, up: false, busy: false, everUp: false, since: null, downSince: null,
    lastError: null, attemptCount: 0, nextAttemptAt: 0, restarts: 0, attemptToken: 0,
  },
};

const HEALTH = {
  snowluma: { up: false, webUp: false, checkedAt: 0 },
  bridge: { up: false, info: null, apiError: null, checkedAt: 0 },
  dsh: { up: false, pids: [], checkedAt: 0 },
};

let LAST_PORTS = new Map(); // port -> Set<pid>
let tickInFlight = null;
let shuttingDown = false;
let lastModelApply = null;
let tickTimer = null;

/* ------------------------------ 小幫手：Windows 程序/埠 ------------------------------ */

async function getPortMap() {
  const map = new Map();
  const r = await execFileP('netstat.exe', ['-ano', '-p', 'tcp'], { timeout: 5000 });
  if (!r.ok) return map;
  for (const line of r.stdout.split(/\r?\n/)) {
    const parts = line.trim().split(/\s+/);
    if (parts.length < 5 || parts[0] !== 'TCP') continue;
    if (!/^LISTEN/i.test(parts[3])) continue;
    const local = parts[1];
    const port = Number(local.slice(local.lastIndexOf(':') + 1));
    const pid = Number(parts[4]);
    if (!Number.isFinite(port) || !Number.isFinite(pid)) continue;
    if (!map.has(port)) map.set(port, new Set());
    map.get(port).add(pid);
  }
  return map;
}

function portPids(port) {
  const set = LAST_PORTS.get(port);
  return set ? [...set] : [];
}

async function freshPortPids(port) {
  const map = await getPortMap();
  const s = map.get(port);
  return s ? [...s] : [];
}

async function getSnowlumaPids() {
  // 只找 SnowLuma 自己目錄下的 node.exe，且命令列含 index.mjs（避免誤殺其他 node）。
  const exe = path.resolve(SNOWLUMA.node).replace(/'/g, "''");
  const ps = [
    "$ErrorActionPreference='SilentlyContinue'",
    "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" |",
    `  Where-Object { $_.ExecutablePath -and ($_.ExecutablePath -ieq '${exe}') -and ($_.CommandLine -like '*index.mjs*') } |`,
    '  ForEach-Object { $_.ProcessId }',
  ].join('\n');
  const r = await execFileP('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', ps], { timeout: 12000 });
  if (!r.ok) return [];
  return [...new Set(r.stdout.split(/\r?\n/).map((x) => Number(x.trim())).filter((n) => Number.isFinite(n) && n > 0))];
}

async function getDshPids() {
  const r = await execFileP('tasklist.exe', ['/FI', 'IMAGENAME eq DeepSeek Harness.exe', '/FO', 'CSV', '/NH'], { timeout: 6000 });
  if (!r.ok) return [];
  const pids = [];
  for (const line of r.stdout.split(/\r?\n/)) {
    if (!line.startsWith('"')) continue;
    const cols = (line.match(/"([^"]*)"/g) || []).map((x) => x.slice(1, -1));
    if (String(cols[0] || '').toLowerCase() === 'deepseek harness.exe') {
      const pid = Number(cols[1]);
      if (Number.isFinite(pid) && pid > 0) pids.push(pid);
    }
  }
  return [...new Set(pids)];
}

async function getMaiWebPids() {
  // DSH 的 mcp-client 會 spawn venv python 跑 mai-web-mcp\server.py
  const ps = [
    "$ErrorActionPreference='SilentlyContinue'",
    "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" |",
    "  Where-Object { $_.CommandLine -like '*mai-web-mcp*server.py*' } |",
    '  ForEach-Object { $_.ProcessId }',
  ].join('\n');
  const r = await execFileP('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', ps], { timeout: 8000 });
  if (!r.ok) return [];
  return [...new Set(r.stdout.split(/\r?\n/).map((x) => Number(x.trim())).filter((n) => Number.isFinite(n) && n > 0))];
}

async function killPids(pids) {
  const unique = [...new Set((pids || []).map(Number).filter((n) => Number.isFinite(n) && n > 0))];
  for (const pid of unique) {
    if (pid === process.pid) continue;
    await execFileP('taskkill.exe', ['/PID', String(pid), '/T', '/F'], { timeout: 8000 });
  }
}

/** 以附加日誌檔的方式啟動一個 detached 子程序（不開黑窗）。 */
function spawnDetached(file, args, cwd, logName) {
  return new Promise((resolve, reject) => {
    let fd = null;
    let logFile = null;
    if (logName) {
      logFile = path.join(LOG_DIR, logName);
      try {
        if (fs.existsSync(logFile) && fs.statSync(logFile).size > 8 * 1024 * 1024) {
          try { fs.renameSync(logFile, logFile + '.1'); } catch {}
        }
        fd = fs.openSync(logFile, 'a');
        fs.writeSync(fd, `\n===== ${localStamp()} start ${path.basename(file)} =====\n`);
      } catch {
        fd = null;
      }
    }
    let child;
    try {
      // 注意：Windows 上 detached:true 會讓子程序「有自己的 console 視窗」，
      // 即使 windowsHide:true 也照樣被 Windows Terminal 接走（之前噴出幾十個終端機視窗的元凶）。
      // 伺服器本身是常駐的，不需要 detached；windowsHide:true 這樣才真的隱藏。
      child = spawn(file, args, {
        cwd,
        detached: false,
        windowsHide: true,
        stdio: fd === null ? 'ignore' : ['ignore', fd, fd],
        env: { ...process.env },
      });
    } catch (error) {
      if (fd !== null) { try { fs.closeSync(fd); } catch {} }
      reject(error);
      return;
    }
    if (fd !== null) { try { fs.closeSync(fd); } catch {} }
    let settled = false;
    child.once('error', (error) => {
      if (!settled) { settled = true; reject(error); }
    });
    child.once('spawn', () => {
      if (!settled) { settled = true; resolve(child); }
    });
    child.unref();
  });
}

/* ------------------------------ bridge 呼叫 ------------------------------ */

function readConsoleToken() {
  try {
    const t = fs.readFileSync(BRIDGE.tokenFile, 'utf8').trim();
    if (t) return t;
  } catch {}
  const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
  return String(cfg.consoleToken || '').trim();
}

async function bridgeApi(pathname, method = 'GET', body, timeoutMs = 4000) {
  const token = readConsoleToken();
  const headers = { 'x-console-token': token };
  // bridge 對所有非 GET 請求都要求 application/json（連 /api/restart 也一樣）；
  // 沒帶 content-type 會被 400「请求必须是 application/json」。所以 POST 一律送 JSON（最少 {}）。
  const isWrite = method !== 'GET' && method !== 'HEAD';
  if (isWrite) headers['content-type'] = 'application/json';
  const res = await fetch(`http://127.0.0.1:${BRIDGE.port}${pathname}`, {
    method,
    headers,
    body: isWrite ? JSON.stringify(body !== undefined ? body : {}) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  let data = null;
  try { data = JSON.parse(text); } catch {}
  if (!res.ok) {
    const error = new Error(data?.error || `HTTP ${res.status}`);
    error.statusCode = res.status;
    throw error;
  }
  return data ?? {};
}

function summarizeBridgeStatus(st) {
  if (!st || typeof st !== 'object') return null;
  const sn = st.snowluma && typeof st.snowluma === 'object' ? st.snowluma : null;
  return {
    mode: st.mode ?? null,
    dshReady: !!st.dshReady,
    role: typeof st.role === 'string' ? st.role : (st.role?.name ?? null),
    roleMode: st.roleMode ?? null,
    socialV2Paused: !!st.socialV2Paused,
    allowGroups: Array.isArray(st.allowGroups) ? st.allowGroups.length : null,
    allowPrivate: Array.isArray(st.allowPrivate) ? st.allowPrivate.length : null,
    snowluma: sn
      ? {
          connected: !!sn.connected,
          accountOnline: sn.accountOnline ?? null,
          good: sn.good ?? null,
          degraded: !!sn.degraded,
          silent: !!sn.silent,
          lastPacketAgoMs: sn.lastPacketAgoMs ?? null,
          hint: sn.hint ?? null,
        }
      : null,
  };
}

/* ------------------------------ 模型 / provider 設定 ------------------------------ */

let yamlLib = null;
let yamlLoadError = null;
try {
  const req = createRequire(path.join(BRIDGE.dir, 'package.json'));
  yamlLib = req('js-yaml');
} catch (error) {
  yamlLoadError = String(error?.message ?? error);
}

let dshDocCache = { mtimeMs: -1, size: -1, doc: null, parseError: null };

function readDshDoc() {
  try {
    const stat = fs.statSync(DSH.patchFile);
    if (dshDocCache.mtimeMs === stat.mtimeMs && dshDocCache.size === stat.size) return dshDocCache;
    const text = fs.readFileSync(DSH.patchFile, 'utf8');
    let doc = null;
    let parseError = null;
    if (yamlLib) {
      try { doc = yamlLib.load(text); } catch (error) { parseError = String(error?.message ?? error); }
    } else {
      parseError = `js-yaml 不可用：${yamlLoadError || 'unknown'}`;
    }
    dshDocCache = { mtimeMs: stat.mtimeMs, size: stat.size, doc, parseError };
    return dshDocCache;
  } catch (error) {
    return { mtimeMs: -1, size: -1, doc: null, parseError: String(error?.message ?? error) };
  }
}

// DSH 實際可路由的模型目錄（經 bridge /api/dsh/catalog → DSH models.catalog）。
// 包含插件註冊的 provider（例如 dsh-kiro），cordis.patch.yml 裡睇唔到嗰啲。
let liveCatalog = { at: 0, providers: null };
async function refreshLiveCatalog(force = false) {
  if (!force && liveCatalog.providers && Date.now() - liveCatalog.at < 60000) return liveCatalog.providers;
  try {
    const d = await bridgeApi('/api/dsh/catalog', 'GET', undefined, 8000);
    if (d?.ok && Array.isArray(d.providers)) liveCatalog = { at: Date.now(), providers: d.providers };
    else journal('模型目錄刷新：bridge 回應無效 ' + JSON.stringify(d).slice(0, 120));
  } catch (error) { journal('模型目錄刷新失敗：' + String(error?.message ?? error)); }
  return liveCatalog.providers;
}

function mergeLiveProviders(result) {
  const live = liveCatalog.providers;
  if (!Array.isArray(live)) return result;
  const byId = new Map(result.providers.map((p) => [p.id, p]));
  for (const lp of live) {
    const cur = byId.get(lp.id);
    if (cur) {
      // 以 DSH 實際可用嘅模型為準（yml 只列手動加嘅）
      if (lp.models?.length) cur.models = lp.models;
      if (lp.name) cur.name = lp.name;
    } else {
      result.providers.push({ id: lp.id, name: lp.name || lp.id, api: 'plugin', models: lp.models || [] });
    }
  }
  result.catalogSource = 'dsh';
  return result;
}

function readModelState() {
  const bridgeCfg = safeReadJson(BRIDGE.configFile, {}) || {};
  const bridgeSel = bridgeCfg.dsh || {};
  const result = {
    bridge: {
      provider: String(bridgeSel.provider || ''),
      model: String(bridgeSel.model || ''),
      reasoningEffort: String(bridgeSel.reasoningEffort || ''),
    },
    global: null,
    providers: [],
    efforts: ['low', 'high', 'max'],
    error: null,
    configPath: BRIDGE.configFile,
    globalPath: DSH.patchFile,
    lastApply: lastModelApply,
  };

  const cached = readDshDoc();
  if (!cached.doc || !Array.isArray(cached.doc)) {
    result.error = cached.parseError || '讀不到 cordis.patch.yml';
    return result;
  }
  const list = cached.doc;
  const def = list.find((x) => x && x.id === 'agent-default-model');
  if (def && def.config) {
    result.global = {
      provider: String(def.config.provider ?? ''),
      model: String(def.config.model ?? ''),
      reasoningEffort: def.config.reasoningEffort ? String(def.config.reasoningEffort) : null,
    };
  }
  const llm = list.find((x) => x && x.id === 'llm-pi-ai');
  const providersObj = llm?.config?.providers;
  if (providersObj && typeof providersObj === 'object') {
    for (const [id, p] of Object.entries(providersObj)) {
      if (!p || typeof p !== 'object') continue;
      result.providers.push({
        id,
        name: String(p.displayName || id),
        api: String(p.api || ''),
        models: Array.isArray(p.models)
          ? p.models.map((m) => ({ id: String(m?.id ?? ''), name: String(m?.name ?? m?.id ?? '') })).filter((m) => m.id)
          : [],
      });
    }
  }
  return mergeLiveProviders(result);
}

function yamlScalar(value) {
  const s = String(value);
  if (/^[A-Za-z0-9_.\/-]+$/.test(s) && !/^(true|false|null|yes|no|on|off|~)$/i.test(s)) return s;
  return JSON.stringify(s);
}

/** 逐行只改 agent-default-model 的 provider / model，保留整份 cordis.patch.yml 的註解與格式。 */
function patchGlobalDefaultText(text, provider, model) {
  const eol = text.includes('\r\n') ? '\r\n' : '\n';
  const lines = text.split(/\r?\n/);
  const start = lines.findIndex((l) => /^-\s+id:\s*['"]?agent-default-model['"]?\s*$/.test(l));
  if (start < 0) throw new Error('cordis.patch.yml 找不到 agent-default-model 區塊');
  let end = lines.length;
  for (let i = start + 1; i < lines.length; i += 1) {
    if (/^-\s/.test(lines[i])) { end = i; break; }
  }
  let pIdx = -1;
  let mIdx = -1;
  for (let i = start; i < end; i += 1) {
    if (pIdx < 0 && /^\s+provider:\s*/.test(lines[i])) pIdx = i;
    if (mIdx < 0 && /^\s+model:\s*/.test(lines[i])) mIdx = i;
  }
  if (pIdx < 0 || mIdx < 0) throw new Error('cordis.patch.yml 的 agent-default-model 區塊缺少 provider / model');
  const indent = lines[pIdx].match(/^(\s+)/)[1];
  lines[pIdx] = `${indent}provider: ${yamlScalar(provider)}`;
  lines[mIdx] = `${indent}model: ${yamlScalar(model)}`;
  // 若原本就有 reasoningEffort 欄位，就別留下與新 provider 不相容的舊值（不主動新增欄位）
  return lines.join(eol);
}

function backupFile(file, prefix) {
  if (!fs.existsSync(file)) return null;
  const name = `${prefix}.${fileStamp()}.bak`;
  const dst = path.join(BACKUP_DIR, name);
  try {
    fs.copyFileSync(file, dst);
    pruneBackups(prefix, 40);
    return dst;
  } catch {
    return null;
  }
}

function pruneBackups(prefix, keep) {
  try {
    const entries = fs.readdirSync(BACKUP_DIR)
      .filter((n) => n.startsWith(prefix + '.'))
      .map((n) => ({ n, m: fs.statSync(path.join(BACKUP_DIR, n)).mtimeMs }))
      .sort((a, b) => b.m - a.m);
    for (const old of entries.slice(keep)) {
      try { fs.unlinkSync(path.join(BACKUP_DIR, old.n)); } catch {}
    }
  } catch {}
}

function atomicWriteText(file, text) {
  const tmp = path.join(path.dirname(file), `.${path.basename(file)}.qqbotstart-${process.pid}-${Date.now()}.tmp`);
  try {
    fs.writeFileSync(tmp, text, 'utf8');
    fs.renameSync(tmp, file);
  } catch (error) {
    try { fs.unlinkSync(tmp); } catch {}
    fs.writeFileSync(file, text, 'utf8');
  }
}

async function saveModelSelection(body) {
  const provider = String(body.provider ?? '').trim();
  const model = String(body.model ?? '').trim();
  const effort = String(body.reasoningEffort ?? '').trim();
  if (!provider || !model) throw Object.assign(new Error('provider 與 model 都必填'), { statusCode: 400 });
  if (!['low', 'high', 'max'].includes(effort)) throw Object.assign(new Error('reasoningEffort 只能是 low / high / max'), { statusCode: 400 });

  await refreshLiveCatalog();
  const catalog = readModelState();
  if (catalog.error) throw Object.assign(new Error(`讀不到 DSH 設定：${catalog.error}`), { statusCode: 500 });
  const p = catalog.providers.find((x) => x.id === provider);
  if (!p) throw Object.assign(new Error(`未知的 provider：${provider}`), { statusCode: 400 });
  if (!p.models.some((m) => m.id === model)) throw Object.assign(new Error(`provider ${provider} 沒有 model「${model}」`), { statusCode: 400 });

  const cfgObj = safeReadJson(BRIDGE.configFile, null);
  if (!cfgObj || typeof cfgObj !== 'object') throw Object.assign(new Error('qq-bridge config.json 讀取失敗（JSON 損壞？）'), { statusCode: 500 });

  const previous = {
    provider: cfgObj.dsh?.provider ?? null,
    model: cfgObj.dsh?.model ?? null,
    reasoningEffort: cfgObj.dsh?.reasoningEffort ?? null,
  };

  // 先把全域預設要寫的內容算好並驗證，確認沒問題才真正寫檔（避免只改了一半）
  let nextGlobalText = null;
  if (body.syncGlobal === true) {
    const original = fs.readFileSync(DSH.patchFile, 'utf8');
    nextGlobalText = patchGlobalDefaultText(original, provider, model);
    // 安全檢查：修改後仍可被 YAML 解析，且值真的是我們要的
    if (yamlLib) {
      const parsed = yamlLib.load(nextGlobalText);
      const def = Array.isArray(parsed) ? parsed.find((x) => x && x.id === 'agent-default-model') : null;
      if (!def || def.config?.provider !== provider || def.config?.model !== model) {
        throw Object.assign(new Error('全域預設修改後驗證失敗，已取消（未寫入）'), { statusCode: 500 });
      }
    }
  }

  // 0) 先試熱套用：bridge 在線且支援 POST /api/dsh/model 時，不重啟，已有會話下一條訊息就用新模型。
  //    （config.json 由 bridge 自己寫；這裡只備份。）失敗或舊版 bridge 才走下面的重啟流程。
  if (HEALTH.bridge.up || (await tcpProbe(BRIDGE.port))) {
    try {
      const hotBackup = backupFile(BRIDGE.configFile, 'qqbridge-config');
      const hot = await bridgeApi('/api/dsh/model', 'POST', { provider, model, reasoningEffort: effort }, 8000);
      if (hot?.ok && hot.hot) {
        let globalUpdated = false;
        if (nextGlobalText !== null) {
          backupFile(DSH.patchFile, 'cordis.patch.yml');
          atomicWriteText(DSH.patchFile, nextGlobalText);
          globalUpdated = true;
          dshDocCache.mtimeMs = -1;
          dshDocCache.size = -1;
        }
        journal(`模型熱切換：${previous.provider}/${previous.model} → ${provider}/${model}（effort ${effort}），未重啟 bridge`);
        const applied = { provider, model, reasoningEffort: effort };
        lastModelApply = { at: Date.now(), provider, model, reasoningEffort: effort, applied, warning: null, syncGlobal: body.syncGlobal === true, globalUpdated, hot: true };
        return { ok: true, message: `已熱套用 ${provider} / ${model}（effort ${effort}）；不需重啟，已有會話於下一條訊息生效`, provider, model, reasoningEffort: effort, restarted: false, hot: true, previous, applied, warning: null, bridgeBackup: hotBackup ? path.basename(hotBackup) : null, globalBackup: null, globalUpdated };
      }
    } catch (error) {
      journal(`熱套用失敗，改用重啟流程：${error.message}`);
    }
  }

  // 1) bridge config.json（先備份）
  const bridgeBackup = backupFile(BRIDGE.configFile, 'qqbridge-config');
  const nextCfg = { ...cfgObj, dsh: { ...(cfgObj.dsh ?? {}), provider, model, reasoningEffort: effort } };
  atomicWriteText(BRIDGE.configFile, JSON.stringify(nextCfg, null, 2) + '\n');

  // 2) 可選：同步 DSH 全域預設（cordis.patch.yml）
  let globalUpdated = false;
  let globalBackup = null;
  if (nextGlobalText !== null) {
    globalBackup = backupFile(DSH.patchFile, 'cordis.patch.yml');
    atomicWriteText(DSH.patchFile, nextGlobalText);
    globalUpdated = true;
    dshDocCache.mtimeMs = -1;
    dshDocCache.size = -1;
  }

  // 3) 只重啟「本來就在跑（或被要求跑）」的 bridge；已停止就只寫設定，下一次啟動生效
  const wasEnabled = svc.bridge.desired || HEALTH.bridge.up;
  let restarted = false;
  let applied = null;
  let warning = null;

  if (wasEnabled) {
    restarted = true;
    journal(`模型設定已儲存：${previous.provider}/${previous.model} → ${provider}/${model}（effort ${effort}）；重啟 bridge…`);

    // 以實際 TCP 探測為準：HEALTH 可能慢半拍（bridge 剛由 watchdog 拉起時 HEALTH.up 還是 false），
    // 單看 HEALTH.up 會漏掉「其實正在跑、還讀著舊 config」的實例。
    svc.bridge.nextAttemptAt = Date.now() + 60000;
    const reachable = await tcpProbe(BRIDGE.port);
    if (reachable) {
      try {
        await bridgeApi('/api/restart', 'POST', undefined, 3000);
      } catch (error) {
        journal(`呼叫 bridge /api/restart 失敗，改強制停止再拉起：${error.message}`);
      }
      let wentDown = await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 8000, () => false);
      if (!wentDown) {
        await killPids(await freshPortPids(BRIDGE.port));
        wentDown = await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 5000, () => false);
      }
      if (!wentDown) journal('警告：bridge 舊實例尚未退出，仍嘗試重新拉起');
    }

    svc.bridge.desired = true;
    svc.bridge.nextAttemptAt = 0;
    svc.bridge.lastError = null;
    svc.bridge.attemptCount = 0;
    svc.bridge.downSince = Date.now() - 60000;
    kickTick();

    let up = await waitUntil(() => tcpProbe(BRIDGE.port), 40000, () => false);
    let verifyTries = 0;
    while (up) {
      try {
        const cur = await bridgeApi('/api/dsh/model', 'GET', undefined, 5000);
        applied = {
          provider: cur?.provider ?? null,
          model: cur?.model ?? null,
          reasoningEffort: cur?.reasoningEffort ?? null,
        };
        if (applied.provider === provider && applied.model === model && applied.reasoningEffort === effort) {
          warning = null;
          break;
        }
        if (verifyTries >= 1) {
          warning = `bridge 已上線，但它回報的模型是 ${applied.provider}/${applied.model} (${applied.reasoningEffort})，與設定不一致`;
          break;
        }
        // 可能是 watchdog 在我們寫檔前就起好的實例（讀到舊 config）：再溫和重啟一次
        verifyTries += 1;
        journal(`bridge 回報的模型仍是舊值（${applied.provider}/${applied.model}），再重啟一次…`);
        svc.bridge.nextAttemptAt = Date.now() + 60000;
        try { await bridgeApi('/api/restart', 'POST', undefined, 3000); } catch (error) { journal(`再重啟時 /api/restart 失敗：${error.message}`); }
        let wentDown2 = await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 8000, () => false);
        if (!wentDown2) {
          await killPids(await freshPortPids(BRIDGE.port));
          await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 5000, () => false);
        }
        svc.bridge.desired = true;
        svc.bridge.nextAttemptAt = 0;
        svc.bridge.lastError = null;
        svc.bridge.attemptCount = 0;
        svc.bridge.downSince = Date.now() - 60000;
        kickTick();
        up = await waitUntil(() => tcpProbe(BRIDGE.port), 40000, () => false);
      } catch (error) {
        warning = `bridge 已上線，但驗證模型設定時失敗：${error.message}`;
        break;
      }
    }
    if (!up) {
      warning = '已寫入設定並重啟 bridge，但 40 秒內等不到它上線；請看 bridge 日誌。';
    }
  } else {
    warning = '已儲存（bridge 目前未在執行，下次啟動生效）。';
  }

  lastModelApply = {
    at: Date.now(),
    provider,
    model,
    reasoningEffort: effort,
    applied,
    warning,
    syncGlobal: body.syncGlobal === true,
    globalUpdated,
  };

  return {
    ok: true,
    message: warning || `已套用 ${provider} / ${model}（effort ${effort}）`,
    provider,
    model,
    reasoningEffort: effort,
    previous,
    bridgeBackup: bridgeBackup ? path.basename(bridgeBackup) : null,
    globalBackup: globalBackup ? path.basename(globalBackup) : null,
    globalUpdated,
    restarted,
    applied,
    warning,
  };
}

/* ------------------------------ 服務生命週期 ------------------------------ */

function applyHealth(name, up) {
  const s = svc[name];
  const now = Date.now();
  HEALTH[name].up = up;
  if (up) {
    if (!s.up) {
      s.since = now;
      journal(`${LABELS[name]} 已上線`);
    }
    s.up = true;
    s.downSince = null;
    s.lastError = null;
    s.attemptCount = 0;
  } else {
    if (s.up) {
      journal(`${LABELS[name]} 已離線`);
      s.downSince = now;
    }
    s.up = false;
    if (!s.downSince) s.downSince = now;
  }
}

function serviceState(name) {
  const s = svc[name];
  if (HEALTH[name].up) return 'running';
  if (s.busy) return 'starting';
  if (!s.desired) return 'stopped';
  if (s.lastError) return 'error';
  return 'starting';
}

function maybeAutoStart(name, now) {
  const s = svc[name];
  if (!s.desired || s.busy || HEALTH[name].up) return;
  if (now < s.nextAttemptAt) return;
  const grace = name === 'snowluma' ? 4000 : 1500;
  if (now - (s.downSince || 0) < grace) return;
  void attemptStart(name).catch((error) => journal(`attemptStart(${name}) 例外：`, error));
}

async function attemptStart(name) {
  const s = svc[name];
  if (s.busy) return;
  s.busy = true;
  s.lastStartAt = Date.now();
  if (!s.everUp) s.downSince = null;

  let ok = false;
  let errorText = null;

  try {
    if (name === 'snowluma') {
      if (!fs.existsSync(SNOWLUMA.node) || !fs.existsSync(SNOWLUMA.entry)) {
        throw new Error(`找不到 SnowLuma（${SNOWLUMA.node} / ${SNOWLUMA.entry}）`);
      }
      // 若還有殘留的 SnowLuma 程序（埠不通但程序還在），先清掉再開，避免新舊打架
      const stale = await getSnowlumaPids();
      if (stale.length) {
        journal(`清理殘留的 SnowLuma 程序：${stale.join(', ')}`);
        await killPids(stale);
        await sleep(500);
      }
      if (!s.desired) { s.busy = false; return; }
      await spawnDetached(SNOWLUMA.node, ['index.mjs'], SNOWLUMA.dir, 'snowluma.stdout.log');
      ok = await waitUntil(
        async () => (await tcpProbe(SNOWLUMA.httpPort)) && (await tcpProbe(SNOWLUMA.wsPort)),
        45000,
        () => !s.desired
      );
      if (!ok && s.desired) errorText = '等了 45 秒，SnowLuma 的 3000/3001 還沒起來（看 logs/snowluma.stdout.log 或 SnowLuma 自己的 logs）';
    } else if (name === 'bridge') {
      if (!fs.existsSync(BRIDGE.entry)) throw new Error(`找不到 qq-bridge（${BRIDGE.entry}）`);
      if (!s.desired) { s.busy = false; return; }
      await spawnDetached(process.execPath, [BRIDGE.entry], BRIDGE.dir, 'bridge.stdout.log');
      ok = await waitUntil(() => tcpProbe(BRIDGE.port), 30000, () => !s.desired);
      if (!ok && s.desired) errorText = '等了 30 秒，qq-bridge 控制台埠 3100 還沒起來（看 logs/bridge.stdout.log 或 state/bridge.log）';
    } else if (name === 'dsh') {
      if (!fs.existsSync(DSH.exe)) throw new Error(`找不到 DSH：${DSH.exe}`);
      if (!s.desired) { s.busy = false; return; }
      await spawnDetached(DSH.exe, [], path.dirname(DSH.exe), 'dsh.stdout.log');
      ok = await waitUntil(async () => (await getDshPids()).length > 0, 30000, () => !s.desired);
      if (!ok && s.desired) errorText = '等了 30 秒，DSH Desktop 程序還沒出現';
    }
  } catch (error) {
    errorText = String(error?.message ?? error);
  }

  s.busy = false;
  s.phase = ok ? 'running' : (s.desired ? 'error' : 'stopped');

  if (ok && s.desired) {
    if (s.everUp) s.restarts = (s.restarts || 0) + 1;
    s.everUp = true;
    s.lastError = null;
    s.attemptCount = 0;
    journal(`${LABELS[name]} 啟動成功`);
    kickTick();
    return;
  }

  if (!s.desired) {
    journal(`${LABELS[name]} 啟動已取消（停止請求）`);
    if (ok) {
      // 啟動途中被按停止：把它關掉
      await stopService(name, { silent: true });
    }
    return;
  }

  s.attemptCount += 1;
  s.lastError = errorText || '啟動後等不到服務上線';
  const delay = Math.min(30000, 3000 * 2 ** Math.min(s.attemptCount - 1, 3));
  s.nextAttemptAt = Date.now() + delay;
  journal(`${LABELS[name]} 啟動失敗：${s.lastError}；${Math.round(delay / 1000)} 秒後重試`);
}

async function stopService(name, options = {}) {
  const s = svc[name];
  s.desired = false;
  s.attemptCount = 0;
  s.lastError = null;
  s.nextAttemptAt = 0;

  if (!options.silent) journal(`停止 ${LABELS[name]}…`);

  try {
    if (name === 'snowluma') {
      let pids = await getSnowlumaPids();
      for (const p of [SNOWLUMA.httpPort, SNOWLUMA.wsPort, SNOWLUMA.webPort]) {
        for (const pid of portPids(p)) if (!pids.includes(pid)) pids.push(pid);
      }
      await killPids(pids);
      await waitUntil(async () => !(await tcpProbe(SNOWLUMA.httpPort)) && !(await tcpProbe(SNOWLUMA.wsPort)), 5000);
      const remaining = await getSnowlumaPids();
      if (remaining.length) await killPids(remaining);
    } else if (name === 'bridge') {
      if (HEALTH.bridge.up) {
        try {
          await bridgeApi('/api/restart', 'POST', undefined, 3000);
        } catch (error) {
          journal(`bridge 溫和停止失敗，改用強制：${error.message}`);
        }
        await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 6000);
      }
      if (await tcpProbe(BRIDGE.port)) {
        let pids = portPids(BRIDGE.port);
        if (!pids.length) pids = await freshPortPids(BRIDGE.port);
        await killPids(pids);
        await waitUntil(async () => !(await tcpProbe(BRIDGE.port)), 5000);
      }
    } else if (name === 'dsh') {
      const pids = await getDshPids();
      await killPids(pids);
      await waitUntil(async () => (await getDshPids()).length === 0, 8000);
    }
  } catch (error) {
    journal(`停止 ${name} 時出錯：${error.message}`);
  }

  s.phase = 'stopped';
  s.downSince = Date.now();
  HEALTH[name].up = false;
  s.up = false;
  if (!options.silent) journal(`已停止 ${LABELS[name]}`);
  kickTick();
}

async function doTick() {
  const now = Date.now();
  const ports = await getPortMap();
  LAST_PORTS = ports;

  const slUp = ports.has(SNOWLUMA.httpPort) && ports.has(SNOWLUMA.wsPort);
  const bridgeUp = ports.has(BRIDGE.port);

  let bridgeInfo = null;
  let bridgeApiError = null;
  if (bridgeUp) {
    try {
      const st = await bridgeApi('/api/status', 'GET', undefined, 4000);
      bridgeInfo = summarizeBridgeStatus(st);
    } catch (error) {
      bridgeApiError = String(error?.message ?? error);
    }
  }

  let dshPids = [];
  try { dshPids = await getDshPids(); } catch {}

  applyHealth('snowluma', slUp);
  applyHealth('bridge', bridgeUp);
  applyHealth('dsh', dshPids.length > 0);
  HEALTH.snowluma.webUp = ports.has(SNOWLUMA.webPort);
  HEALTH.snowluma.checkedAt = now;
  HEALTH.bridge.info = bridgeInfo;
  HEALTH.bridge.apiError = bridgeApiError;
  HEALTH.bridge.checkedAt = now;
  HEALTH.dsh.pids = dshPids;
  HEALTH.dsh.checkedAt = now;

  if (!shuttingDown) {
    for (const name of ['snowluma', 'bridge', 'dsh']) maybeAutoStart(name, now);
  }
}

function tick() {
  if (tickInFlight) return tickInFlight;
  tickInFlight = doTick()
    .catch((error) => journal('監控迴圈錯誤：', error))
    .finally(() => { tickInFlight = null; });
  return tickInFlight;
}

let tickKickScheduled = false;
function kickTick() {
  if (tickKickScheduled) return;
  tickKickScheduled = true;
  setTimeout(() => {
    tickKickScheduled = false;
    tick();
  }, 50);
}

/* ------------------------------ 狀態輸出 ------------------------------ */

function statusOf(name) {
  const s = svc[name];
  return {
    id: name,
    label: LABELS[name],
    state: serviceState(name),
    desired: !!s.desired,
    busy: !!s.busy,
    healthy: !!HEALTH[name].up,
    since: s.since,
    restarts: s.restarts || 0,
    lastError: s.lastError || null,
    lastStartAt: s.lastStartAt || null,
  };
}

function buildStatus() {
  const now = Date.now();
  const model = readModelState();
  const token = readConsoleToken();
  const withToken = (url) => (token ? `${url}?token=${encodeURIComponent(token)}` : url);

  const snowlumaStatus = {
    ...statusOf('snowluma'),
    ports: [
      { port: SNOWLUMA.httpPort, label: 'OneBot HTTP', ok: LAST_PORTS.has(SNOWLUMA.httpPort), pid: portPids(SNOWLUMA.httpPort)[0] ?? null },
      { port: SNOWLUMA.wsPort, label: 'OneBot WS', ok: LAST_PORTS.has(SNOWLUMA.wsPort), pid: portPids(SNOWLUMA.wsPort)[0] ?? null },
      { port: SNOWLUMA.webPort, label: 'WebUI', ok: LAST_PORTS.has(SNOWLUMA.webPort), pid: portPids(SNOWLUMA.webPort)[0] ?? null },
    ],
    pids: [...new Set([...portPids(SNOWLUMA.httpPort), ...portPids(SNOWLUMA.wsPort), ...portPids(SNOWLUMA.webPort)])],
    url: SNOWLUMA_DIRECT,
    proxyUrl: SNOWLUMA_PROXY,
  };

  const bridgeStatus = {
    ...statusOf('bridge'),
    ports: [
      { port: BRIDGE.port, label: '控制台', ok: HEALTH.bridge.up, pid: portPids(BRIDGE.port)[0] ?? null },
    ],
    pids: portPids(BRIDGE.port),
    info: HEALTH.bridge.info,
    apiError: HEALTH.bridge.apiError,
    url: BRIDGE_DIRECT,
    urlWithToken: withToken(BRIDGE_DIRECT),
    proxyUrl: BRIDGE_PROXY,
    proxyUrlWithToken: withToken(BRIDGE_PROXY),
  };

  const dshStatus = {
    ...statusOf('dsh'),
    pids: HEALTH.dsh.pids || [],
    exe: DSH.exe,
    exeExists: fs.existsSync(DSH.exe),
  };

  let overall = 'ok';
  if (!HEALTH.snowluma.up || !HEALTH.bridge.up) overall = 'degraded';
  if (svc.snowluma.busy || svc.bridge.busy) overall = 'starting';
  if (HEALTH.bridge.up && HEALTH.bridge.info && !HEALTH.bridge.info.dshReady) overall = 'warn';

  return {
    ok: true,
    app: 'qqbot-start',
    version: APP_VERSION,
    time: now,
    overall,
    dashboard: {
      pid: process.pid,
      port: PORT,
      uptimeSec: Math.floor((now - START_TIME) / 1000),
      startedAt: START_TIME,
    },
    settings: {
      autoStart: settings.autoStart !== false,
      snowlumaDir: SNOWLUMA.dir,
      bridgeDir: BRIDGE.dir,
      dshExe: DSH.exe,
    },
    services: { snowluma: snowlumaStatus, bridge: bridgeStatus, dsh: dshStatus },
    model,
    links: {
      dashboard: DASHBOARD_BASE + '/',
      snowluma: SNOWLUMA_DIRECT,
      snowlumaProxy: SNOWLUMA_PROXY,
      bridge: BRIDGE_DIRECT,
      bridgeWithToken: withToken(BRIDGE_DIRECT),
      bridgeProxy: BRIDGE_PROXY,
      bridgeProxyWithToken: withToken(BRIDGE_PROXY),
    },
    logs: {
      dashboard: DASHBOARD_LOG,
      bridge: BRIDGE.stateLog,
      snowlumaDir: SNOWLUMA.logDir,
    },
    lastModelApply,
  };
}

/* ------------------------------ 插件 / MCP 狀態 ------------------------------ */

let pluginInfoCache = { at: 0, value: null };
let pluginInfoInFlight = null;

/** 從 cordis.patch.yml 的 insert 操作讀出全部 mcp-* 條目。 */
function readMcpEntriesFromPatch() {
  const cached = readDshDoc();
  const out = [];
  if (!Array.isArray(cached.doc)) return out;
  for (const op of cached.doc) {
    if (!op || !Array.isArray(op.insert)) continue;
    for (const entry of op.insert) {
      if (entry && typeof entry.id === 'string' && entry.id.startsWith('mcp-')) {
        out.push({ id: entry.id, name: entry.name ?? '', config: entry.config || {} });
      }
    }
  }
  return out;
}

async function buildPluginsPayload() {
  const now = Date.now();
  if (pluginInfoCache.value && now - pluginInfoCache.at < 4000) return pluginInfoCache.value;
  if (pluginInfoInFlight) return pluginInfoInFlight;
  pluginInfoInFlight = (async () => {
    const manifest = safeReadJson(MAIWEB.manifest, {}) || {};
    const pids = await getMaiWebPids();
    const entries = readMcpEntriesFromPatch();
    let guardAllowed = false;
    try { guardAllowed = fs.readFileSync(MAIWEB.restrictFile, 'utf8').includes("'mcp__mai-web__'"); } catch {}
    const mcp = entries.map((entry) => {
      const cfg = entry.config || {};
      const isMai = entry.id === 'mcp-mai-web';
      const obj = {
        id: entry.id,
        serverName: String(cfg.serverName || entry.id.replace(/^mcp-/, '')),
        command: cfg.command || null,
        args: Array.isArray(cfg.args) ? cfg.args : [],
        isMaiWeb: isMai,
        status: isMai ? (pids.length ? 'running' : 'stopped') : 'registered',
      };
      if (isMai) {
        obj.title = '網頁與米遊圖鑑';
        obj.originalName = manifest.name || '网页与米游图鉴';
        obj.version = manifest.version || null;
        obj.source = 'local_mai-web.zip';
        obj.tools = ['mcp__mai-web__hoyo_database', 'mcp__mai-web__read_public_webpage'];
        obj.features = [
          '繁體中文輸出', '繁體輸入', '模糊搜尋', '別名（水神、芙芙…）', '大招／普攻 focus 對應',
          'promilia.wiki', 'everness.info', 'sp.everness.info', '武器／道具／活動', '貼網址檢測',
        ];
        obj.running = pids.length > 0;
        obj.pids = pids;
        obj.guardAllowed = guardAllowed;
        obj.docs = 'mai-web-mcp\\README.md';
        obj.description = '讀公開網頁；查原神／崩鐵／絕區零官方圖鑑、BWIKI、Nanoka 深淵；新增藍色星原／異環／Silver Palace 資料庫（角色、武器、道具、活動、成就等），並可貼資料庫網址檢測。';
      }
      return obj;
    });
    const value = {
      ok: true,
      time: Date.now(),
      mcp,
      count: mcp.length,
      maiweb: {
        configured: entries.some((e) => e.id === 'mcp-mai-web'),
        installed: fs.existsSync(MAIWEB.serverScript) && fs.existsSync(MAIWEB.python),
        running: pids.length > 0,
        pids,
        guardAllowed,
        version: manifest.version || null,
        name: manifest.name || null,
        docs: 'mai-web-mcp\\README.md',
        path: MAIWEB.dir,
      },
    };
    pluginInfoCache = { at: Date.now(), value };
    return value;
  })()
    .catch((error) => {
      journal('讀取插件狀態失敗：', error);
      return { ok: false, error: String(error?.message ?? error), mcp: [], count: 0, maiweb: { configured: false, installed: false, running: false, pids: [], guardAllowed: false } };
    })
    .finally(() => { pluginInfoInFlight = null; });
  return pluginInfoInFlight;
}

function maiWebLimit(value) {
  const n = Number(value);
  return Number.isFinite(n) ? Math.max(400, Math.min(30000, Math.round(n))) : 6000;
}

async function runMaiWebChild(payload) {
  if (!fs.existsSync(MAIWEB.python) || !fs.existsSync(MAIWEB.queryScript)) {
    throw Object.assign(new Error('mai-web-mcp 的 .venv 或 query.py 不存在'), { statusCode: 500 });
  }
  const started = Date.now();
  const r = await execFileP(MAIWEB.python, [MAIWEB.queryScript, JSON.stringify(payload)], { timeout: 90000 });
  let parsed = null;
  try { parsed = JSON.parse(String(r.stdout || '').trim()); } catch {}
  if (!parsed) {
    return {
      ok: true,
      success: false,
      text: '查詢失敗：' + String(r.stderr || r.error || r.stdout || '沒有回應').slice(-500),
      elapsedMs: Date.now() - started,
    };
  }
  return { ok: true, success: parsed.success !== false, text: String(parsed.text ?? ''), elapsedMs: Date.now() - started };
}

async function runMaiWebQuery(body) {
  const game = String(body.game ?? '原神').slice(0, 40);
  const query = String(body.query ?? '').trim();
  const focus = String(body.focus ?? '').trim();
  if (!query) throw Object.assign(new Error('請輸入要查的詞條'), { statusCode: 400 });
  if (query.length > 120 || focus.length > 80) throw Object.assign(new Error('詞條或 focus 太長'), { statusCode: 400 });
  return runMaiWebChild({ game, query, focus, limit: maiWebLimit(body.limit) });
}

async function runMaiWebUrl(body) {
  const url = String(body.url ?? '').trim();
  const focus = String(body.focus ?? '').trim();
  if (!url) throw Object.assign(new Error('請貼上資料庫網址'), { statusCode: 400 });
  if (url.length > 2000 || focus.length > 80) throw Object.assign(new Error('網址或 focus 太長'), { statusCode: 400 });
  let parsedUrl;
  try { parsedUrl = new URL(url); } catch { throw Object.assign(new Error('網址格式不正確'), { statusCode: 400 }); }
  if (!['http:', 'https:'].includes(parsedUrl.protocol)) throw Object.assign(new Error('只支援 http/https 網址'), { statusCode: 400 });
  return runMaiWebChild({ url, focus, limit: maiWebLimit(body.limit) });
}

/* ------------------------------ Bot 測試（DSH 臨時會話） ------------------------------ */

let botTestRunning = false;

function readRecentBotError() {
  try {
    const lines = fs.readFileSync(BRIDGE.stateLog, 'utf8').split(/\r?\n/).filter(Boolean);
    for (let i = lines.length - 1; i >= 0; i -= 1) {
      if (/agent 处理出错|data_inspection_failed/.test(lines[i])) return lines[i].trim().slice(0, 1200);
    }
  } catch {}
  return null;
}

function getBotTestStatus() {
  let wake951 = null;
  try {
    const state = safeReadJson(path.join(BRIDGE.dir, 'state', 'social-v2.json'), {}) || {};
    const conv = state.conversations && state.conversations['group:100000001'];
    const wc = conv && conv.wakeConfig;
    if (wc) {
      wake951 = {
        mode: wc.mode || null,
        anyMessage: !!(wc.triggers && wc.triggers.anyMessage),
        confirmedBy: wc.confirmedBy || null,
        lastWakeReason: conv.lastWakeReason || null,
      };
    }
  } catch {}
  return { ok: true, recentError: readRecentBotError(), wake951 };
}

/** 問 SnowLuma 的 OneBot HTTP 目前實際登入／綁定邊個 QQ 號。 */
async function getBoundBotQQ() {
  const expected = Number(settings.expectedBotQQ) || 123456789;
  const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
  const base = String((cfg.snowluma && cfg.snowluma.httpUrl) || 'http://127.0.0.1:3000').replace(/\/+$/, '');
  const token = String((cfg.snowluma && cfg.snowluma.accessToken) || '');
  let timer = null;
  try {
    const controller = new AbortController();
    timer = setTimeout(() => controller.abort(), 3000);
    const response = await fetch(base + '/get_login_info', {
      headers: token ? { Authorization: 'Bearer ' + token } : {},
      signal: controller.signal,
    });
    let data = null;
    try { data = await response.json(); } catch {}
    if (!response.ok || !data || (data.retcode !== undefined && data.retcode !== 0)) {
      return { ok: false, expected, actual: null, nickname: '', matches: null, error: 'HTTP ' + response.status, checkedAt: Date.now() };
    }
    const info = data.data || {};
    const actual = Number(info.user_id) || null;
    return {
      ok: true, expected, actual, nickname: info.nickname || '',
      matches: actual === expected, checkedAt: Date.now(),
    };
  } catch (error) {
    return { ok: false, expected, actual: null, nickname: '', matches: null, error: String(error && error.message ? error.message : error), checkedAt: Date.now() };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/**
 * 用 DSH API 開一個乾淨的「chat」臨時會話，送一句測試 prompt，收回覆後歸檔。
 * 只測目前 provider/model 能否正常回應，不會經 QQ、不會發送任何群訊息。
 */
async function runBotTest(body) {
  if (botTestRunning) throw Object.assign(new Error('上一個 Bot 測試仍在進行中，請稍等'), { statusCode: 409 });
  const prompt = String(body.prompt ?? '').trim() || '請用繁體中文只回覆四個字：測試成功';
  if (prompt.length > 4000) throw Object.assign(new Error('測試訊息太長（最多 4000 字）'), { statusCode: 400 });
  botTestRunning = true;
  const started = Date.now();
  let api = null;
  let sid = null;
  let ac = null;
  try {
    const clientMod = await import(pathToFileURL(path.join(BRIDGE.dir, 'src', 'dsh-client.js')).href);
    const endpointMod = await import(pathToFileURL(path.join(BRIDGE.dir, 'src', 'dsh-endpoint.js')).href);
    const { NodeApiClient, unwrap, createTurnCollector } = clientMod;
    const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
    const base = await endpointMod.discoverDshBaseUrl({ current: (cfg.dsh && cfg.dsh.baseUrl) || '' });
    if (!base) throw new Error('找不到正在運行的 DSH API（DSH Desktop 可能未開）');
    api = new NodeApiClient(base, undefined, {
      token: (cfg.dsh && cfg.dsh.authToken) || '',
      header: (cfg.dsh && cfg.dsh.authHeader) || 'authorization',
      prefix: (cfg.dsh && cfg.dsh.authPrefix) || 'Bearer',
      allowRemote: false,
    });
    const testCwd = path.join(LOG_DIR, 'bot-test');
    fs.mkdirSync(testCwd, { recursive: true });
    const created = unwrap(await api.sessions.create({ cwd: testCwd, agentPreset: 'chat' }), 'session.create');
    sid = created.sessionId;

    // 跟 bridge 一樣：先帶 reasoningEffort，唔支援就自動去掉 effort 重試。
    let selected = null;
    let selectionNote = null;
    const provider = String((cfg.dsh && cfg.dsh.provider) || '');
    const model = String((cfg.dsh && cfg.dsh.model) || '');
    if (provider && model) {
      const attempts = [];
      if (cfg.dsh && cfg.dsh.reasoningEffort) attempts.push(String(cfg.dsh.reasoningEffort));
      attempts.push('');
      for (const effort of attempts) {
        try {
          const payload = { sessionId: sid, provider, model };
          if (effort) payload.reasoningEffort = effort;
          selected = unwrap(await api.sessions.selectModel(payload), 'session.selectModel').selected;
          break;
        } catch (error) {
          selectionNote = String(error && error.message ? error.message : error);
        }
      }
    }

    let openResolve;
    const opened = new Promise((resolve) => { openResolve = resolve; });
    ac = new AbortController();
    const collector = createTurnCollector();
    let ended = null;
    const muxLoop = (async () => {
      try {
        for await (const env of api.events.mux({}, ac.signal, () => openResolve())) {
          const frame = env && env.payload;
          if (!frame || frame.sessionId !== sid) continue;
          if (frame.type === 'session/event') {
            const e = collector.push(frame.event);
            if (e) { ended = e; break; }
          }
        }
      } catch (error) {
        if (error && error.name !== 'AbortError') selectionNote = String(error.message || error);
      }
    })();
    await Promise.race([
      opened,
      new Promise((_, reject) => setTimeout(() => reject(new Error('DSH 事件流 10 秒內未連上')), 10000)),
    ]);
    api.events.follow(sid);
    await sleep(400);
    const accepted = await api.sessions.prompt({
      sessionId: sid, mode: 'queue', content: [{ type: 'text', text: prompt }],
    });
    if (!accepted || !accepted.result || accepted.result.ok !== true) {
      const msg = accepted && accepted.result && accepted.result.error ? (accepted.result.error.message || JSON.stringify(accepted.result.error)) : 'session.prompt 沒有接受';
      throw new Error('DSH 拒絕測試 prompt：' + msg);
    }
    const deadline = Date.now() + 60000;
    while (!ended && Date.now() < deadline) await sleep(150);
    if (!ended) throw new Error('等了 60 秒仍未收到 DSH 回合結束（模型可能很慢或卡住）');
    const reason = ended.reason || {};
    const text = String(ended.text || '').trim();
    let success = reason.kind === 'completed';
    let error = null;
    if (!success) {
      error = reason.kind === 'error'
        ? String((reason.error && reason.error.message) || reason.error || 'agent error')
        : ('回合沒有正常完成：' + String(reason.kind || 'unknown'));
      if (/data_inspection_failed/i.test(error)) error = 'provider 內容審查（data_inspection_failed）：' + error;
    }
    ac.abort();
    try { await muxLoop; } catch {}
    return {
      ok: true, success, reply: text, error,
      reasonKind: reason.kind || null,
      elapsedMs: Date.now() - started,
      model: selected || { provider, model, reasoningEffort: null },
      note: selectionNote || null,
    };
  } catch (error) {
    if (ac) ac.abort();
    return { ok: true, success: false, reply: '', error: String(error && error.message ? error.message : error), elapsedMs: Date.now() - started };
  } finally {
    if (ac) ac.abort();
    if (api && sid) {
      try { api.events.forget && api.events.forget(sid); } catch {}
      try { await api.workspace.archiveSession({ sessionId: sid }); } catch {}
    }
    botTestRunning = false;
  }
}

/* ------------------------------ 圖片 / Pixiv 設定 ------------------------------ */

function readMediaPolicy() {
  const raw = safeReadJson(MEDIA.policyFile, null) || {};
  const groups = raw.groups && typeof raw.groups === 'object' ? raw.groups : {};
  const rawPrivates = raw.privates && typeof raw.privates === 'object' ? raw.privates : {};
  const out = {};
  for (const [id, v] of Object.entries(groups)) out[String(id)] = { r17: !!(v && v.r17), r18: !!(v && v.r18) };
  const privates = {};
  for (const [id, v] of Object.entries(rawPrivates)) privates[String(id)] = { r17: !!(v && v.r17), r18: !!(v && v.r18) };
  return { groups: out, privates, r18Forward: raw.r18Forward !== false };
}

function writeMediaPolicy(policy) {
  fs.mkdirSync(path.dirname(MEDIA.policyFile), { recursive: true });
  const tmp = MEDIA.policyFile + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify({ ...policy, updatedAt: Date.now() }, null, 2) + '\n', 'utf8');
  fs.renameSync(tmp, MEDIA.policyFile);
}

function readMediaSecrets() {
  return safeReadJson(MEDIA.secretsFile, null) || {};
}

function writeMediaSecrets(secrets) {
  fs.mkdirSync(path.dirname(MEDIA.secretsFile), { recursive: true });
  const tmp = MEDIA.secretsFile + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(secrets || {}, null, 2) + '\n', 'utf8');
  fs.renameSync(tmp, MEDIA.secretsFile);
}

function maskSecret(value) {
  const s = String(value || '');
  if (!s) return '';
  if (s.length <= 8) return '•'.repeat(s.length);
  return s.slice(0, 2) + '…' + s.slice(-4);
}

async function snowlumaGroupNames() {
  try {
    const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
    const sl = cfg.snowluma || {};
    const base = String(sl.httpUrl || 'http://127.0.0.1:3000').replace(/\/+$/, '');
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2000);
    const response = await fetch(base + '/get_group_list', {
      headers: sl.accessToken ? { Authorization: 'Bearer ' + sl.accessToken } : {},
      signal: controller.signal,
    });
    clearTimeout(timer);
    const data = await response.json();
    const names = {};
    for (const g of data?.data || []) names[String(g.group_id)] = String(g.group_name || '');
    return names;
  } catch {
    return {};
  }
}

async function snowlumaFriendNames() {
  try {
    const cfg = safeReadJson(BRIDGE.configFile, {}) || {};
    const sl = cfg.snowluma || {};
    const base = String(sl.httpUrl || 'http://127.0.0.1:3000').replace(/\/+$/, '');
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    const response = await fetch(base + '/get_friend_list', {
      headers: sl.accessToken ? { Authorization: 'Bearer ' + sl.accessToken } : {},
      signal: controller.signal,
    });
    clearTimeout(timer);
    const data = await response.json();
    const names = {};
    for (const f of data?.data || []) {
      const id = String(f.user_id ?? f.userId ?? '');
      if (!id) continue;
      const label = String(f.remark || f.nickname || '').trim();
      if (label) names[id] = label;
    }
    return names;
  } catch {
    return {};
  }
}

// 私聊白名單只列 bridge 真正允許私聊嘅對象；機械人自己嘅 QQ 唔算「人」。
function allowedPrivateIds(bridgeCfg) {
  const ids = bridgeCfg.allow?.private ?? bridgeCfg.allow?.privates ?? [];
  const selfId = String(settings.expectedBotQQ || '').trim();
  return [...new Set(ids.map((x) => String(x).trim()))].filter((id) => /^\d+$/.test(id) && id !== selfId);
}

// 搜尋額度旗標（state/search-exhausted.json）：讀取給控制台顯示；換新 key 時清掉該家旗標。
function searchExhaustedFile() { return path.join(BRIDGE.dir, 'state', 'search-exhausted.json'); }
function searchProviderStatusSafe() {
  const ex = safeReadJson(searchExhaustedFile(), {}) || {};
  const now = Date.now();
  const row = (name) => ({ exhaustedUntil: Number(ex[name]?.until || 0) > now ? Number(ex[name].until) : 0, reason: String(ex[name]?.reason || '') });
  return { tavily: row('tavily'), hasdata: row('hasdata') };
}
function clearSearchExhausted(name) {
  try {
    const ex = safeReadJson(searchExhaustedFile(), {}) || {};
    if (ex[name]) { delete ex[name]; atomicWriteText(searchExhaustedFile(), JSON.stringify(ex, null, 2)); }
  } catch {}
}

async function mediaPublicConfig() {
  const bridgeCfg = safeReadJson(BRIDGE.configFile, {}) || {};
  const policy = readMediaPolicy();
  const secrets = readMediaSecrets();
  const [names, friendNames] = await Promise.all([snowlumaGroupNames(), snowlumaFriendNames()]);
  const groups = (bridgeCfg.allow?.groups || []).map(String).map((id) => ({
    id,
    name: names[id] || '',
    r17: !!(policy.groups[id] && policy.groups[id].r17),
    r18: !!(policy.groups[id] && policy.groups[id].r18),
  }));
  const privates = allowedPrivateIds(bridgeCfg).map((id) => ({
    id,
    name: friendNames[id] || '',
    r17: !!(policy.privates[id] && policy.privates[id].r17),
    r18: !!(policy.privates[id] && policy.privates[id].r18),
  }));
  const px = secrets.pixiv || {};
  return {
    ok: true,
    groups,
    privates,
    r18Forward: policy.r18Forward !== false,
    hasSauce: !!String(secrets.sauceNaoApiKey || '').trim(),
    maskedSauce: maskSecret(secrets.sauceNaoApiKey || ''),
    hasTavily: !!String(secrets.tavilyApiKey || '').trim(),
    maskedTavily: maskSecret(secrets.tavilyApiKey || ''),
    hasHasdata: !!String(secrets.hasdataApiKey || '').trim(),
    maskedHasdata: maskSecret(secrets.hasdataApiKey || ''),
    searchStatus: searchProviderStatusSafe(),
    hasVision: !!String(secrets.googleVisionApiKey || '').trim(),
    maskedVision: maskSecret(secrets.googleVisionApiKey || ''),
    pixiv: {
      loggedIn: !!px.refreshToken,
      userId: px.userId || '',
      name: px.name || '',
      updatedAt: px.updatedAt || 0,
      loggedInLabel: px.refreshToken ? (px.name ? (px.name + (px.userId ? '（' + px.userId + '）' : '')) : (px.userId || '已登入')) : '',
    },
    imageToolsReady: fs.existsSync(MEDIA.serverScript) && fs.existsSync(MEDIA.python),
  };
}

async function saveMediaPolicy(body) {
  const bridgeCfg = safeReadJson(BRIDGE.configFile, {}) || {};
  const allowed = (bridgeCfg.allow?.groups || []).map(String);
  const allowedPrivates = allowedPrivateIds(bridgeCfg);
  const cur = readMediaPolicy();
  const nextGroups = {};
  for (const id of allowed) {
    const incoming = body.groups && typeof body.groups === 'object' ? body.groups[id] : undefined;
    const curG = cur.groups[id] || {};
    nextGroups[id] = incoming
      ? { r17: incoming.r17 === true, r18: incoming.r18 === true }
      : { r17: !!curG.r17, r18: !!curG.r18 };
  }
  const nextPrivates = {};
  for (const id of allowedPrivates) {
    const incoming = body.privates && typeof body.privates === 'object' ? body.privates[id] : undefined;
    const curP = cur.privates[id] || {};
    nextPrivates[id] = incoming
      ? { r17: incoming.r17 === true, r18: incoming.r18 === true }
      : { r17: !!curP.r17, r18: !!curP.r18 };
  }
  const next = {
    groups: nextGroups,
    privates: nextPrivates,
    r18Forward: body.r18Forward === undefined ? cur.r18Forward : body.r18Forward !== false,
  };
  writeMediaPolicy(next);
  return await mediaPublicConfig();
}

// 按群／按私聊的「人设與回覆頻率」設定：實際資料與寫入由 bridge 管理，
// dashboard 只負責整合 SnowLuma 群名／好友名，方便在同一個控制台操作。
async function conversationBehaviorConfig() {
  const raw = await bridgeApi('/api/socialV2/conversation-settings', 'GET', undefined, 8000);
  const [groupNames, friendNames] = await Promise.all([snowlumaGroupNames(), snowlumaFriendNames()]);
  const selfId = String(settings.expectedBotQQ || '').trim();
  const items = (Array.isArray(raw.items) ? raw.items : [])
    .filter((item) => !(item && item.kind === 'private' && String(item.id) === selfId))
    .map((item) => ({
      ...item,
      name: item.kind === 'group' ? (groupNames[item.id] || '') : (friendNames[item.id] || ''),
    }));
  return { ...raw, ok: true, items };
}

async function saveConversationBehavior(body) {
  await bridgeApi('/api/socialV2/conversation-settings', 'POST', body, 12000);
  return await conversationBehaviorConfig();
}

async function saveMediaSecrets(body) {
  const secrets = readMediaSecrets();
  let changed = false;
  if (typeof body.sauceNaoApiKey === 'string' && body.sauceNaoApiKey.trim()) { secrets.sauceNaoApiKey = body.sauceNaoApiKey.trim(); changed = true; }
  if (typeof body.googleVisionApiKey === 'string' && body.googleVisionApiKey.trim()) { secrets.googleVisionApiKey = body.googleVisionApiKey.trim(); changed = true; }
  if (typeof body.tavilyApiKey === 'string' && body.tavilyApiKey.trim()) { secrets.tavilyApiKey = body.tavilyApiKey.trim(); changed = true; clearSearchExhausted('tavily'); }
  if (typeof body.hasdataApiKey === 'string' && body.hasdataApiKey.trim()) { secrets.hasdataApiKey = body.hasdataApiKey.trim(); changed = true; clearSearchExhausted('hasdata'); }
  if (body.clearTavily === true) { delete secrets.tavilyApiKey; changed = true; }
  if (body.clearHasdata === true) { delete secrets.hasdataApiKey; changed = true; }
  if (body.clearSauce === true) { delete secrets.sauceNaoApiKey; changed = true; }
  if (body.clearVision === true) { delete secrets.googleVisionApiKey; changed = true; }
  if (changed) writeMediaSecrets(secrets);
  return await mediaPublicConfig();
}

async function runMediaImageSearch(body) {
  const url = String(body.url ?? '').trim();
  const b64raw = String(body.imageBase64 ?? '').trim();
  const mime = String(body.mimeType ?? 'image/jpeg').trim() || 'image/jpeg';
  let arg = '';
  let tempFile = null;
  if (url) {
    arg = url;
  } else if (b64raw) {
    let b64 = b64raw;
    const m = /^data:[^;]+;base64,([\s\S]*)$/.exec(b64raw);
    if (m) b64 = m[1];
    const buf = Buffer.from(b64, 'base64');
    if (!buf.length) throw Object.assign(new Error('圖片是空白的'), { statusCode: 400 });
    if (buf.length > 10 * 1024 * 1024) throw Object.assign(new Error('圖片太大（最多 10MB）'), { statusCode: 400 });
    const ext = mime.includes('png') ? 'png' : mime.includes('webp') ? 'webp' : mime.includes('gif') ? 'gif' : 'jpg';
    tempFile = path.join(os.tmpdir(), `qqbot-imagetest-${Date.now()}-${crypto.randomBytes(4).toString('hex')}.${ext}`);
    fs.writeFileSync(tempFile, buf);
    arg = tempFile;
  } else {
    throw Object.assign(new Error('請選擇圖片或貼上圖片網址'), { statusCode: 400 });
  }
  const started = Date.now();
  try {
    const r = await execFileP(MEDIA.python, [MEDIA.searchScript, arg], { timeout: 120000 });
    let parsed = null;
    try { const t = String(r.stdout || '').trim(); parsed = JSON.parse(t.slice(t.lastIndexOf('\n') + 1)); } catch {}
    if (!parsed) {
      return { ok: true, success: false, text: '查詢失敗：' + String(r.stderr || r.stdout || r.error || '沒有回應').slice(-500), elapsedMs: Date.now() - started };
    }
    return { ok: true, success: parsed.ok !== false, text: String(parsed.text || parsed.error || ''), elapsedMs: Date.now() - started };
  } finally {
    if (tempFile) { try { fs.unlinkSync(tempFile); } catch {} }
  }
}

async function runVoiceCli(args, timeout = 60000) {
  const r = await execFileP(MEDIA.python, [MEDIA.voiceScript, ...args], { timeout });
  const t = String(r.stdout || '').trim();
  try { return JSON.parse(t.slice(t.lastIndexOf('\n') + 1)); } catch {}
  return { ok: false, error: String(r.stderr || r.stdout || r.error || '沒有回應').slice(-400) };
}

async function runVoiceWithJson(cmd, obj, timeout) {
  const f = path.join(os.tmpdir(), `qqbot-voice-req-${Date.now()}-${crypto.randomBytes(3).toString('hex')}.json`);
  try {
    fs.writeFileSync(f, JSON.stringify(obj), 'utf8');
    return await runVoiceCli([cmd, f], timeout);
  } finally { try { fs.unlinkSync(f); } catch {} }
}

async function runComfyCli(args, timeout = 60000) {
  const r = await execFileP(MEDIA.python, [MEDIA.comfyScript, ...args], { timeout });
  const t = String(r.stdout || '').trim();
  try { return JSON.parse(t.slice(t.lastIndexOf('\n') + 1)); } catch {}
  return { ok: false, error: String(r.stderr || r.stdout || r.error || '沒有回應').slice(-400) };
}

async function runComfyDraw(body) {
  const prompt = String(body.prompt ?? '').trim();
  if (prompt.length < 3) throw Object.assign(new Error('請輸入描述（prompt）'), { statusCode: 400 });
  const files = [];
  const refs = [];
  const reqFile = path.join(os.tmpdir(), `qqbot-comfy-req-${Date.now()}-${crypto.randomBytes(3).toString('hex')}.json`);
  try {
    let list = Array.isArray(body.images) ? body.images : [];
    for (const raw of list.slice(0, 4)) {
      const m = /^data:[^;]+;base64,([\s\S]*)$/.exec(String(raw));
      const buf = Buffer.from(m ? m[1] : String(raw), 'base64');
      if (!buf.length) continue;
      if (buf.length > 10 * 1024 * 1024) throw Object.assign(new Error('參考圖太大（最多 10MB）'), { statusCode: 400 });
      const f = path.join(os.tmpdir(), `qqbot-comfy-ref-${Date.now()}-${crypto.randomBytes(3).toString('hex')}.img`);
      fs.writeFileSync(f, buf);
      files.push(f); refs.push(f);
    }
    const mode = ['auto', 'qwen_edit', 'sdxl', 'z_image'].includes(body.mode) ? body.mode : 'auto';
    const rating = body.rating === 'r18' ? 'r18' : 'r17';
    fs.writeFileSync(reqFile, JSON.stringify({
      prompt, mode, rating, aspect: String(body.aspect || '3:4'), refs,
      pixivId: String(body.pixivId || ''), pixivQuery: String(body.pixivQuery || ''),
    }), 'utf8');
    const d = await runComfyCli(['draw', reqFile], 400000);
    if (!d.ok) return { ok: true, success: false, text: String(d.error || '生成失敗') };
    const b64 = fs.readFileSync(d.image).toString('base64');
    return { ok: true, success: true, imageBase64: b64, mimeType: 'image/jpeg', info: d.info };
  } finally {
    for (const f of [...files, reqFile]) { try { fs.unlinkSync(f); } catch {} }
  }
}

async function pixivAuthCommand(action, extra) {
  const args = [MEDIA.authScript, action];
  if (extra !== undefined) args.push(JSON.stringify(extra));
  if (!fs.existsSync(MEDIA.authScript) || !fs.existsSync(MEDIA.python)) {
    return { ok: false, error: 'image-tools 或 Python venv 不存在' };
  }
  const r = await execFileP(MEDIA.python, args, { timeout: 60000 });
  try {
    const text = String(r.stdout || '').trim();
    return JSON.parse(text.slice(text.lastIndexOf('\n') + 1));
  } catch {
    return { ok: false, error: (r.stderr || r.stdout || r.error || 'Python helper 沒有回應').slice(-400) };
  }
}

/* ------------------------------ Pixiv 瀏覽器自動登入（CDP） ------------------------------ */

let pixivBrowserSession = null;

function pixivPkcePair() {
  const verifier = crypto.randomBytes(32).toString('base64url');
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url');
  return { verifier, challenge };
}

async function waitForDevTools(port, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) return await r.json();
    } catch {}
    await sleep(250);
  }
  throw new Error('Chrome DevTools 沒有回應');
}

async function pixivBrowserLogin() {
  if (pixivBrowserSession && pixivBrowserSession.done === false) {
    return { ok: false, error: '上一個 Pixiv 登入視窗仍未完成，請先喺嗰個視窗登入或關閉佢。' };
  }
  const chrome = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  if (!fs.existsSync(chrome)) return { ok: false, error: '找不到 Chrome（C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe）' };
  const { verifier, challenge } = pixivPkcePair();
  const pendingFile = path.join(BRIDGE.dir, 'state', 'pixiv-login-pending.json');
  fs.mkdirSync(path.dirname(pendingFile), { recursive: true });
  fs.writeFileSync(pendingFile, JSON.stringify({ codeVerifier: verifier, createdAt: Date.now() }, null, 2), 'utf8');
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'pixiv-login-'));
  const port = 9300 + Math.floor(Math.random() * 500);
  const loginUrl = 'https://app-api.pixiv.net/web/v1/login?' + new URLSearchParams({
    code_challenge: challenge,
    code_challenge_method: 'S256',
    client: 'pixiv-android',
  }).toString();
  const child = spawn(chrome, [
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--new-window',
    '--window-size=1100,850',
    loginUrl,
  ], { stdio: 'ignore', windowsHide: false, detached: false });

  const session = { done: false, startedAt: Date.now(), result: null, child, profile, port };
  pixivBrowserSession = session;

  const finish = async (result) => {
    if (session.done) return;
    session.done = true;
    session.result = result;
    try { child.kill(); } catch {}
    setTimeout(() => {
      try { fs.rmSync(profile, { recursive: true, force: true }); } catch {}
    }, 3000);
  };

  // 背景跑 CDP，唔阻塞 HTTP 回應
  (async () => {
    try {
      await waitForDevTools(port);
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((t) => t.type === 'page');
      if (!page) throw new Error('Chrome 沒有可用的分頁');
      const ws = new WebSocket(page.webSocketDebuggerUrl);
      await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('CDP WebSocket 連線失敗')); });
      let msgId = 0;
      const pending = new Map();
      let settled = false;
      ws.onmessage = (ev) => {
        let m;
        try { m = JSON.parse(ev.data); } catch { return; }
        if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
        // 喺各種導航事件入面捉 pixiv://account/login?code=...
        const url = m?.params?.request?.url || m?.params?.frame?.url || m?.params?.url || '';
        if (typeof url === 'string' && url.startsWith('pixiv://')) {
          try {
            const u = new URL(url);
            const code = u.searchParams.get('code');
            if (code && !settled) {
              settled = true;
              const args = [MEDIA.authScript, 'complete', JSON.stringify({ codeOrUrl: code })];
              execFileP(MEDIA.python, args, { timeout: 60000 }).then(async (r) => {
                let out = { ok: false, error: 'token exchange 沒有回應' };
                try { const t = String(r.stdout || '').trim(); out = JSON.parse(t.slice(t.lastIndexOf('\n') + 1)); } catch {}
                if (out.ok) out.config = await mediaPublicConfig();
                await finish(out);
              }).catch(async (e) => { await finish({ ok: false, error: String(e?.message ?? e) }); });
            }
          } catch {}
        }
        if (m?.method === 'Inspector.detached' || m?.method === 'Target.detachedFromTarget') {
          finish({ ok: false, error: '登入視窗已關閉（未完成登入）' });
        }
      };
      const cmd = (method, params = {}) => {
        const id = ++msgId;
        ws.send(JSON.stringify({ id, method, params }));
        return new Promise((resolve) => pending.set(id, resolve));
      };
      await cmd('Page.enable');
      await cmd('Network.enable');
      await cmd('Runtime.enable');
      // 每 500ms 檢查一次當前 URL（frameNavigated 對自訂協議可能唔觸發）
      const poll = setInterval(async () => {
        if (session.done) { clearInterval(poll); return; }
        try {
          const r = await cmd('Runtime.evaluate', { expression: 'location.href', returnByValue: true });
          const href = r?.result?.result?.value || '';
          if (typeof href === 'string' && href.startsWith('pixiv://')) {
            const u = new URL(href);
            const code = u.searchParams.get('code');
            if (code && !settled) {
              settled = true;
              clearInterval(poll);
              const args = [MEDIA.authScript, 'complete', JSON.stringify({ codeOrUrl: code })];
              execFileP(MEDIA.python, args, { timeout: 60000 }).then(async (rr) => {
                let out = { ok: false, error: 'token exchange 沒有回應' };
                try { const t = String(rr.stdout || '').trim(); out = JSON.parse(t.slice(t.lastIndexOf('\n') + 1)); } catch {}
                if (out.ok) out.config = await mediaPublicConfig();
                await finish(out);
              }).catch(async (e) => { await finish({ ok: false, error: String(e?.message ?? e) }); });
            }
          }
        } catch {}
      }, 500);
      session.stopPoll = () => clearInterval(poll);
      // 10 分鐘後自動超時
      setTimeout(() => { if (!session.done) finish({ ok: false, error: '登入超時（10 分鐘），請再試一次' }); }, 600000).unref?.();
    } catch (error) {
      await finish({ ok: false, error: String(error?.message ?? error) });
    }
  })();

  return { ok: true, message: '已開啟 Pixiv 登入視窗，請喺嗰個 Chrome 視窗登入。登入完成後會自動捉住授權碼。' };
}

function pixivBrowserStatus() {
  const s = pixivBrowserSession;
  if (!s) return { ok: true, status: 'idle' };
  if (!s.done) return { ok: true, status: 'waiting', startedAt: s.startedAt };
  return { ok: true, status: s.result?.ok ? 'done' : 'error', result: s.result };
}

/* ------------------------------ 日誌尾巴 ------------------------------ */

function latestSnowlumaLog() {
  try {
    const files = fs.readdirSync(SNOWLUMA.logDir)
      .filter((n) => /\.log$/i.test(n))
      .map((n) => ({ n, f: path.join(SNOWLUMA.logDir, n), m: fs.statSync(path.join(SNOWLUMA.logDir, n)).mtimeMs }))
      .sort((a, b) => b.m - a.m);
    return files[0]?.f ?? null;
  } catch {
    return null;
  }
}

function tailText(file, maxBytes) {
  const stat = fs.statSync(file);
  const size = Math.min(stat.size, maxBytes);
  const buf = Buffer.alloc(size);
  const fd = fs.openSync(file, 'r');
  try {
    fs.readSync(fd, buf, 0, size, stat.size - size);
  } finally {
    fs.closeSync(fd);
  }
  let text = buf.toString('utf8');
  if (size < stat.size) {
    const nl = text.indexOf('\n');
    if (nl >= 0) text = text.slice(nl + 1);
  }
  return { text, size: stat.size, mtime: stat.mtimeMs };
}

function getLogTail(service, lines, raw) {
  const want = Math.max(20, Math.min(1000, Number(lines) || 200));
  let file = null;
  let filter = null;
  if (service === 'bridge') file = BRIDGE.stateLog;
  else if (service === 'bridge-stdout') file = path.join(LOG_DIR, 'bridge.stdout.log');
  else if (service === 'dashboard') file = DASHBOARD_LOG;
  else if (service === 'snowluma') file = latestSnowlumaLog();
  else if (service === 'snowluma-stdout') file = path.join(LOG_DIR, 'snowluma.stdout.log');
  else return { ok: false, error: '未知的日誌來源' };

  if (!file || !fs.existsSync(file)) {
    return { ok: true, service, file: file ? path.basename(file) : null, lines: [], note: '目前沒有日誌檔' };
  }
  try {
    const { text, size, mtime } = tailText(file, service === 'snowluma' ? 1024 * 1024 : 512 * 1024);
    let all = text.split(/\r?\n/);
    if (service === 'snowluma' && !raw) {
      filter = (l) => !l.includes('UnknownElement') && !l.includes(' DEBUG ');
    }
    if (filter) all = all.filter(filter);
    const tail = all.filter(Boolean).slice(-want);
    return {
      ok: true,
      service,
      file: path.basename(file),
      totalBytes: size,
      mtime,
      lines: tail,
      filtered: !!filter,
    };
  } catch (error) {
    return { ok: false, error: String(error?.message ?? error) };
  }
}

/* ------------------------------ 反向代理（iframe 用） ------------------------------ */

function rewriteCsp(csp) {
  const parts = String(csp)
    .split(';')
    .map((s) => s.trim())
    .filter(Boolean)
    .filter((s) => !s.toLowerCase().startsWith('frame-ancestors'));
  parts.push(`frame-ancestors 'self' http://localhost:${PORT} http://127.0.0.1:${PORT}`);
  return parts.join('; ');
}

/* ------------------------------ SnowLuma WebUI 自動登入 ------------------------------ */
// SnowLuma 只存密碼雜湊，而且 session token 只放在記憶體（重啟就失效），前端把 token 放在 localStorage。
// 所以做法：管理員在控制台填一次密碼（存本機 snowluma-auth.json），代理在提供 HTML 時自動登入，
// 並在頁面最前面注入 localStorage.snowluma_token，嵌入的 WebUI 就不會再要求輸入密碼。
const SL_AUTH_FILE = path.join(ROOT, 'snowluma-auth.json');
let slAuth = { token: '', expiresAt: 0, checkedAt: 0, lastError: '', failedUntil: 0 };

function readSlPassword() {
  const j = safeReadJson(SL_AUTH_FILE, {}) || {};
  return String(j.password || '');
}

async function slTokenValid(token) {
  try {
    const r = await fetch(`http://127.0.0.1:${SNOWLUMA.webPort}/api/auth/state`, {
      headers: { 'x-snowluma-token': token }, signal: AbortSignal.timeout(4000),
    });
    return r.ok;
  } catch { return false; }
}

async function slLogin(force = false, passwordOverride = '') {
  const pw = passwordOverride || readSlPassword();
  if (!pw) { slAuth.lastError = '未設定密碼'; return ''; }
  if (!force && Date.now() < slAuth.failedUntil) return '';
  try {
    const r = await fetch(`http://127.0.0.1:${SNOWLUMA.webPort}/api/login`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ password: pw }), signal: AbortSignal.timeout(8000),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.success && d.token) {
      slAuth = { token: d.token, expiresAt: Date.now() + 23 * 3600 * 1000, checkedAt: Date.now(), lastError: '', failedUntil: 0 };
      return d.token;
    }
    slAuth.lastError = d.needsTotp ? '帳號已開 2FA，無法自動登入' : (d.message || `HTTP ${r.status}`);
    // SnowLuma 連錯 5 次會鎖 15 分鐘：密碼錯就停手 10 分鐘，避免自動重試把帳號鎖死。
    slAuth.failedUntil = Date.now() + (r.status === 401 ? 10 * 60 * 1000 : 60 * 1000);
    return '';
  } catch (error) {
    slAuth.lastError = '連不上 SnowLuma WebUI：' + String(error?.message ?? error);
    slAuth.failedUntil = Date.now() + 15 * 1000;
    return '';
  }
}

async function getSlToken() {
  if (!readSlPassword()) return '';
  const now = Date.now();
  if (slAuth.token && now < slAuth.expiresAt) {
    if (now - slAuth.checkedAt < 20000) return slAuth.token;
    if (await slTokenValid(slAuth.token)) { slAuth.checkedAt = now; return slAuth.token; }
    slAuth.token = '';
  }
  return slLogin(false);
}

function slAuthStatus() {
  return {
    configured: Boolean(readSlPassword()),
    loggedIn: Boolean(slAuth.token && Date.now() < slAuth.expiresAt),
    lastError: slAuth.lastError || '',
  };
}

function createFrameProxy({ name, listenPort, targetPort, injectToken = null }) {
  const targetHost = 'localhost';
  const targetOrigin = `http://${targetHost}:${targetPort}`;
  const proxyOrigin = `http://${targetHost}:${listenPort}`;

  const server = http.createServer(async (req, res) => {
    let injected = '';
    if (injectToken && req.method === 'GET' && String(req.headers.accept || '').includes('text/html')) {
      try { injected = await injectToken(); } catch { injected = ''; }
    }
    const headers = { ...req.headers };
    headers.host = `${targetHost}:${targetPort}`;
    if (headers.origin) headers.origin = targetOrigin;
    if (headers.referer) {
      try {
        const u = new URL(headers.referer);
        u.protocol = 'http:';
        u.hostname = targetHost;
        u.port = String(targetPort);
        headers.referer = u.toString();
      } catch {}
    }
    delete headers['accept-encoding'];
    headers['accept-encoding'] = 'identity';

    const upstream = http.request(
      { host: '127.0.0.1', port: targetPort, method: req.method, path: req.url, headers },
      (upRes) => {
        const out = { ...upRes.headers };
        delete out['x-frame-options'];
        delete out['x-content-security-policy'];
        delete out['x-webkit-csp'];
        if (out['content-security-policy']) {
          const csp = out['content-security-policy'];
          out['content-security-policy'] = Array.isArray(csp)
            ? csp.map(rewriteCsp).join(', ')
            : rewriteCsp(csp);
        }
        if (out['set-cookie']) {
          const cookies = Array.isArray(out['set-cookie']) ? out['set-cookie'] : [out['set-cookie']];
          out['set-cookie'] = cookies.map((c) => c.replace(/;\s*Domain=[^;]+/ig, ''));
        }
        if (out.location) {
          const loc = String(out.location);
          if (loc.startsWith(targetOrigin)) out.location = proxyOrigin + loc.slice(targetOrigin.length);
          else if (loc.startsWith(`http://127.0.0.1:${targetPort}`)) out.location = proxyOrigin + loc.slice(`http://127.0.0.1:${targetPort}`.length);
        }
        // hop-by-hop
        for (const h of ['connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'te', 'trailer', 'upgrade', 'transfer-encoding']) {
          delete out[h];
        }
        if (injected && /text\/html/i.test(String(out['content-type'] || ''))) {
          const chunks = [];
          upRes.on('data', (c) => chunks.push(c));
          upRes.on('end', () => {
            let html = Buffer.concat(chunks).toString('utf8');
            const tag = `<script>try{localStorage.setItem("snowluma_token",${JSON.stringify(injected)})}catch(e){}</script>`;
            html = /<head[^>]*>/i.test(html) ? html.replace(/<head[^>]*>/i, (m) => m + tag) : tag + html;
            const buf = Buffer.from(html, 'utf8');
            out['content-length'] = String(buf.length);
            out['cache-control'] = 'no-store';
            res.writeHead(upRes.statusCode || 200, out);
            res.end(buf);
          });
          upRes.on('error', () => { try { res.destroy(); } catch {} });
          return;
        }
        res.writeHead(upRes.statusCode || 502, out);
        upRes.pipe(res);
      }
    );

    upstream.on('error', (error) => {
      if (!res.headersSent) {
        res.writeHead(502, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' });
      }
      res.end(
        `<!doctype html><meta charset="utf-8"><body style="font-family:system-ui;background:#0d1420;color:#dbe7ff;padding:32px">` +
        `<h2 style="margin:0 0 8px">${name} 還沒起來（或連不上 127.0.0.1:${targetPort}）</h2>` +
        `<p style="opacity:.7">${String(error?.message ?? error).replace(/[<>&]/g, '')}</p>` +
        `<p>回到 <a href="http://localhost:${PORT}/" style="color:#63e6d4">QQBot 控制台</a> 看一下服務狀態。</p></body>`
      );
    });

    req.pipe(upstream);
  });

  server.on('clientError', (err, socket) => {
    try { socket.end('HTTP/1.1 400 Bad Request\r\n\r\n'); } catch {}
  });
  server.on('error', (error) => {
    journal(`代理 ${name}（port ${listenPort}）錯誤：${error.message}`);
  });

  server.listen(listenPort, '127.0.0.1', () => journal(`${name} iframe 代理已監聽 http://localhost:${listenPort}/ → 127.0.0.1:${targetPort}`));
  return server;
}

/* ------------------------------ HTTP API ------------------------------ */

function sendJson(res, statusCode, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(statusCode, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    'content-length': Buffer.byteLength(body),
  });
  res.end(body);
}

function readBody(req, limit = 1024 * 1024) {
  return new Promise((resolve, reject) => {
    let data = '';
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > limit) {
        reject(Object.assign(new Error('request body too large'), { statusCode: 413 }));
        req.destroy();
        return;
      }
      data += chunk.toString('utf8');
    });
    req.on('end', () => {
      if (!data.trim()) { resolve({}); return; }
      try { resolve(JSON.parse(data)); } catch { reject(Object.assign(new Error('invalid JSON body'), { statusCode: 400 })); }
    });
    req.on('error', reject);
  });
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
  '.json': 'application/json; charset=utf-8',
};

function serveStatic(req, res, pathname) {
  if (pathname === '/favicon.ico') { res.writeHead(204); res.end(); return; }
  let rel = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '');
  rel = decodeURIComponent(rel);
  const file = path.resolve(PUBLIC_DIR, rel);
  if (!file.startsWith(path.resolve(PUBLIC_DIR) + path.sep) && file !== path.resolve(PUBLIC_DIR, 'index.html')) {
    res.writeHead(403); res.end('forbidden'); return;
  }
  fs.readFile(file, (error, buf) => {
    if (error) {
      res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
      res.end('404 Not Found');
      return;
    }
    res.writeHead(200, {
      'content-type': MIME[path.extname(file).toLowerCase()] || 'application/octet-stream',
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
    });
    res.end(buf);
  });
}

function validOrigin(req) {
  const origin = req.headers.origin;
  if (!origin) return true; // curl 等本機工具
  return origin === `http://localhost:${PORT}` || origin === `http://127.0.0.1:${PORT}`;
}

async function handleAction(body) {
  const action = String(body.action ?? '');
  const target = String(body.target ?? 'all');
  if (!['start', 'stop', 'restart'].includes(action)) throw Object.assign(new Error('action 只能是 start / stop / restart'), { statusCode: 400 });
  let targets;
  if (target === 'all') targets = ['snowluma', 'bridge'];
  else if (target === 'qq') targets = ['snowluma', 'bridge'];
  else if (['snowluma', 'bridge', 'dsh'].includes(target)) targets = [target];
  else throw Object.assign(new Error('target 只能是 all / snowluma / bridge / dsh'), { statusCode: 400 });

  if (action === 'start') {
    for (const t of targets) {
      const s = svc[t];
      s.desired = true;
      s.lastError = null;
      s.attemptCount = 0;
      s.nextAttemptAt = 0;
      if (!HEALTH[t].up) s.downSince = Date.now() - 60000;
    }
    kickTick();
    journal(`收到啟動請求：${targets.join(', ')}`);
    return { ok: true, message: `已開始啟動 ${targets.map((t) => LABELS[t]).join('、')}`, targets };
  }

  if (action === 'stop') {
    await Promise.all(targets.map((t) => stopService(t)));
    journal(`收到停止請求：${targets.join(', ')}`);
    return { ok: true, message: `已停止 ${targets.map((t) => LABELS[t]).join('、')}`, targets };
  }

  // restart
  await Promise.all(targets.map((t) => stopService(t)));
  for (const t of targets) {
    const s = svc[t];
    s.desired = true;
    s.lastError = null;
    s.attemptCount = 0;
    s.nextAttemptAt = 0;
    s.downSince = Date.now() - 60000;
  }
  kickTick();
  journal(`收到重啟請求：${targets.join(', ')}`);
  return { ok: true, message: `已重新啟動 ${targets.map((t) => LABELS[t]).join('、')}`, targets };
}

async function handleDashboard(req, res) {
  const u = new URL(req.url, `http://localhost:${PORT}`);
  const pathname = u.pathname;

  if (pathname.startsWith('/api/')) {
    try {
      if (req.method === 'POST' && !validOrigin(req)) {
        sendJson(res, 403, { ok: false, error: 'forbidden origin' });
        return;
      }

      if (pathname === '/api/ping') {
        sendJson(res, 200, { ok: true, app: 'qqbot-start', version: APP_VERSION, time: Date.now() });
        return;
      }
      if (pathname === '/api/status' && req.method === 'GET') {
        sendJson(res, 200, buildStatus());
        return;
      }
      if (pathname === '/api/logs' && req.method === 'GET') {
        const service = u.searchParams.get('service') || 'bridge';
        const lines = Number(u.searchParams.get('lines') || 200);
        const raw = u.searchParams.get('raw') === '1';
        sendJson(res, 200, getLogTail(service, lines, raw));
        return;
      }
      if (pathname === '/api/plugins' && req.method === 'GET') {
        sendJson(res, 200, await buildPluginsPayload());
        return;
      }
      if (pathname === '/api/bot/status' && req.method === 'GET') {
        sendJson(res, 200, getBotTestStatus());
        return;
      }
      if (pathname === '/api/bot/account' && req.method === 'GET') {
        sendJson(res, 200, await getBoundBotQQ());
        return;
      }
      if (pathname === '/api/bot/test' && req.method === 'POST') {
        const body = await readBody(req);
        sendJson(res, 200, await runBotTest(body));
        return;
      }
      if (pathname === '/api/media/config' && req.method === 'GET') {
        sendJson(res, 200, await mediaPublicConfig());
        return;
      }
      if (pathname === '/api/conversation-settings' && req.method === 'GET') {
        sendJson(res, 200, await conversationBehaviorConfig());
        return;
      }
      if (pathname === '/api/conversation-settings' && req.method === 'POST') {
        const body = await readBody(req);
        sendJson(res, 200, await saveConversationBehavior(body));
        return;
      }
      if (pathname === '/api/media/policy' && req.method === 'POST') {
        const body = await readBody(req);
        sendJson(res, 200, await saveMediaPolicy(body));
        return;
      }
      if (pathname === '/api/media/secrets' && req.method === 'POST') {
        const body = await readBody(req);
        sendJson(res, 200, await saveMediaSecrets(body));
        return;
      }
      if (pathname === '/api/media/image-search' && req.method === 'POST') {
        const body = await readBody(req, 16 * 1024 * 1024);
        sendJson(res, 200, await runMediaImageSearch(body));
        return;
      }
      if (pathname === '/api/voice/config' && req.method === 'GET') {
        sendJson(res, 200, await runVoiceCli(['config'], 20000));
        return;
      }
      if (pathname === '/api/voice/config' && req.method === 'POST') {
        const body = await readBody(req, 1024 * 1024);
        sendJson(res, 200, await runVoiceWithJson('save', body, 20000));
        return;
      }
      if (pathname.startsWith('/api/voice/hunt/') && req.method === 'POST') {
        const body = await readBody(req, 256 * 1024);
        const cmdMap = { search: 'hunt-search', clips: 'hunt-clips', preview: 'hunt-preview', build: 'hunt-build', 'model-search': 'model-search', 'model-inspect': 'model-inspect', 'model-install': 'model-install' };
        const cmd = cmdMap[pathname.slice('/api/voice/hunt/'.length)];
        if (!cmd) { sendJson(res, 404, { ok: false, error: 'unknown hunt command' }); return; }
        // 大小與格式在 Python 端再驗證；這裡只負責轉送，並把 Python 的失敗原因原樣回給網頁。
        const d = await runVoiceWithJson(cmd, body, (cmd === 'hunt-build' || cmd === 'model-install') ? 900000 : 150000);
        sendJson(res, 200, d);
        return;
      }
      if (pathname === '/api/voice/sovits' && req.method === 'GET') {
        sendJson(res, 200, await runVoiceCli(['sovits-status'], 15000));
        return;
      }
      if (pathname === '/api/voice/sovits/start' && req.method === 'POST') {
        sendJson(res, 200, await runVoiceCli(['sovits-start'], 180000));
        return;
      }
      if (pathname === '/api/voice/sovits/stop' && req.method === 'POST') {
        sendJson(res, 200, await runVoiceCli(['sovits-stop'], 20000));
        return;
      }
      if (pathname === '/api/voice/edge-voices' && req.method === 'GET') {
        sendJson(res, 200, await runVoiceCli(['edge-voices'], 60000));
        return;
      }
      if (pathname === '/api/voice/test' && req.method === 'POST') {
        const body = await readBody(req, 1024 * 1024);
        const d = await runVoiceWithJson('test', body, 150000);
        if (!d.ok) { sendJson(res, 200, { ok: true, success: false, text: String(d.error || '失敗') }); return; }
        const b64 = fs.readFileSync(d.file).toString('base64');
        try { fs.unlinkSync(d.file); } catch {}
        sendJson(res, 200, { ok: true, success: true, audioBase64: b64, ext: d.ext });
        return;
      }
      if (pathname === '/api/qq/contacts' && req.method === 'GET') {
        // 直接向 SnowLuma OneBot HTTP 取好友 / 群清單（用 bridge config 裡同一組位址與 token），再合併目前白名單。
        const cfgObj = safeReadJson(BRIDGE.configFile, {}) || {};
        const sl = cfgObj.snowluma || {};
        const base = String(sl.httpUrl || 'http://127.0.0.1:3000').replace(/\/$/, '');
        const hdr = { 'content-type': 'application/json' };
        if (sl.accessToken) hdr.authorization = `Bearer ${sl.accessToken}`;
        const call = async (action) => {
          const r = await fetch(`${base}/${action}`, { method: 'POST', headers: hdr, body: '{}', signal: AbortSignal.timeout(20000) });
          const d = await r.json();
          if (!d || d.status === 'failed' || !Array.isArray(d.data)) throw new Error(`${action} 失敗：${d?.message || d?.wording || r.status}`);
          return d.data;
        };
        try {
          const [friends, groups] = await Promise.all([call('get_friend_list'), call('get_group_list')]);
          let wl = { allow: { private: [], groups: [] }, ownerQQ: null };
          try { wl = await bridgeApi('/api/whitelist'); } catch {}
          sendJson(res, 200, {
            ok: true,
            friends: friends.map((f) => ({ id: String(f.user_id), name: String(f.remark || f.nickname || f.user_id), nick: String(f.nickname || '') }))
              .sort((a, b) => a.name.localeCompare(b.name, 'zh')),
            groups: groups.map((g) => ({ id: String(g.group_id), name: String(g.group_remark || g.group_name || g.group_id), members: Number(g.member_count) || 0 }))
              .sort((a, b) => a.name.localeCompare(b.name, 'zh')),
            allow: { private: (wl.allow?.private || []).map(String), groups: (wl.allow?.groups || []).map(String) },
            ownerQQ: wl.ownerQQ == null ? null : String(wl.ownerQQ),
          });
        } catch (error) {
          sendJson(res, 200, { ok: false, error: String(error?.message ?? error) });
        }
        return;
      }
      if (pathname === '/api/qq/whitelist' && req.method === 'POST') {
        const body = await readBody(req, 256 * 1024);
        const pick = (a) => (Array.isArray(a) ? a.map((x) => String(x).replace(/\D/g, '')).filter(Boolean) : []);
        const payload = { allow: { private: pick(body.private), groups: pick(body.groups) } };
        const out = await bridgeApi('/api/whitelist', 'POST', payload, 10000);
        sendJson(res, 200, { ok: true, allow: out.allow });
        return;
      }
      if (pathname === '/api/snowluma/auth' && req.method === 'GET') {
        sendJson(res, 200, { ok: true, ...slAuthStatus() });
        return;
      }
      if (pathname === '/api/snowluma/auth' && req.method === 'POST') {
        const body = await readBody(req, 16 * 1024);
        if (body.clear === true) {
          try { fs.unlinkSync(SL_AUTH_FILE); } catch {}
          slAuth = { token: '', expiresAt: 0, checkedAt: 0, lastError: '', failedUntil: 0 };
          sendJson(res, 200, { ok: true, ...slAuthStatus() });
          return;
        }
        const pw = String(body.password ?? '');
        if (!pw) throw Object.assign(new Error('請輸入 SnowLuma WebUI 密碼'), { statusCode: 400 });
        const token = await slLogin(true, pw);
        if (!token) { sendJson(res, 200, { ok: false, error: '登入失敗：' + (slAuth.lastError || '未知') }); return; }
        atomicWriteText(SL_AUTH_FILE, JSON.stringify({ password: pw, savedAt: new Date().toISOString() }, null, 2));
        sendJson(res, 200, { ok: true, ...slAuthStatus() });
        return;
      }
      if (pathname === '/api/comfy/status' && req.method === 'GET') {
        sendJson(res, 200, await runComfyCli(['status'], 20000));
        return;
      }
      if (pathname === '/api/comfy/start' && req.method === 'POST') {
        sendJson(res, 200, await runComfyCli(['start'], 150000));
        return;
      }
      if (pathname === '/api/comfy/jobs' && req.method === 'GET') {
        sendJson(res, 200, await runComfyCli(['jobs'], 15000));
        return;
      }
      if (pathname === '/api/comfy/stop' && req.method === 'POST') {
        sendJson(res, 200, await runComfyCli(['stop'], 30000));
        return;
      }
      if (pathname === '/api/comfy/generate' && req.method === 'POST') {
        const body = await readBody(req, 48 * 1024 * 1024);
        sendJson(res, 200, await runComfyDraw(body));
        return;
      }
      if (pathname === '/api/pixiv/login/start' && req.method === 'POST') {
        sendJson(res, 200, await pixivAuthCommand('start'));
        return;
      }
      if (pathname === '/api/pixiv/login/browser' && req.method === 'POST') {
        sendJson(res, 200, await pixivBrowserLogin());
        return;
      }
      if (pathname === '/api/pixiv/login/browser-status' && req.method === 'GET') {
        sendJson(res, 200, pixivBrowserStatus());
        return;
      }
      if (pathname === '/api/pixiv/login/complete' && req.method === 'POST') {
        const body = await readBody(req);
        const result = await pixivAuthCommand('complete', { codeOrUrl: String(body.codeOrUrl ?? body.url ?? body.code ?? '') });
        if (result && result.ok) result.config = await mediaPublicConfig();
        sendJson(res, 200, result);
        return;
      }
      if (pathname === '/api/pixiv/verify' && req.method === 'POST') {
        sendJson(res, 200, await pixivAuthCommand('verify'));
        return;
      }
      if (pathname === '/api/mai-web/query' && req.method === 'POST') {
        const body = await readBody(req);
        const result = await runMaiWebQuery(body);
        sendJson(res, 200, result);
        return;
      }
      if (pathname === '/api/mai-web/url' && req.method === 'POST') {
        const body = await readBody(req);
        const result = await runMaiWebUrl(body);
        sendJson(res, 200, result);
        return;
      }
      if (pathname === '/api/model' && req.method === 'GET') {
        await refreshLiveCatalog(u.searchParams.get('refresh') === '1');
        sendJson(res, 200, { ok: true, model: readModelState(), lastApply: lastModelApply });
        return;
      }
      if (pathname === '/api/model/fallbacks' && req.method === 'GET') {
        try {
          const d = await bridgeApi('/api/dsh/model', 'GET', undefined, 6000);
          sendJson(res, 200, { ok: true, fallbacks: d.fallbacks || [], retryPrimaryMinutes: d.retryPrimaryMinutes || 10, failover: d.failover || null, primary: { provider: d.provider, model: d.model } });
        } catch (error) {
          sendJson(res, 200, { ok: false, error: String(error?.message ?? error) });
        }
        return;
      }
      if (pathname === '/api/model/fallbacks' && req.method === 'POST') {
        const body = await readBody(req, 64 * 1024);
        await refreshLiveCatalog();
        const cat = readModelState();
        const fb = [];
        for (const f of Array.isArray(body.fallbacks) ? body.fallbacks : []) {
          const prov = cat.providers.find((x) => x.id === f?.provider);
          if (!prov) throw Object.assign(new Error(`未知的 provider：${f?.provider}`), { statusCode: 400 });
          if (!prov.models.some((m) => m.id === f?.model)) throw Object.assign(new Error(`provider ${f.provider} 沒有 model「${f.model}」`), { statusCode: 400 });
          fb.push({ provider: f.provider, model: f.model });
        }
        const out = await bridgeApi('/api/dsh/fallbacks', 'POST', { fallbacks: fb, retryPrimaryMinutes: body.retryPrimaryMinutes }, 10000);
        sendJson(res, 200, { ok: true, ...out });
        return;
      }
      if (pathname === '/api/model' && req.method === 'POST') {
        const body = await readBody(req);
        const result = await saveModelSelection(body);
        sendJson(res, 200, result);
        return;
      }
      if (pathname === '/api/action' && req.method === 'POST') {
        const body = await readBody(req);
        const result = await handleAction(body);
        sendJson(res, 200, result);
        return;
      }
      if (pathname === '/api/shutdown' && req.method === 'POST') {
        sendJson(res, 200, { ok: true, message: '正在停止 QQ 服務並關閉控制台…' });
        setTimeout(() => { void shutdown('HTTP /api/shutdown'); }, 80);
        return;
      }
      sendJson(res, 404, { ok: false, error: 'not found' });
      return;
    } catch (error) {
      const code = Number(error?.statusCode) || 500;
      if (code >= 500) journal(`API 錯誤 ${pathname}：`, error);
      sendJson(res, code, { ok: false, error: String(error?.message ?? error) });
      return;
    }
  }

  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.writeHead(405, { 'content-type': 'text/plain; charset=utf-8' });
    res.end('Method Not Allowed');
    return;
  }
  serveStatic(req, res, pathname);
}

/* ------------------------------ 關機 ------------------------------ */

let dashboardServer = null;
let proxyServers = [];

async function shutdown(reason = 'unknown') {
  if (shuttingDown) return;
  shuttingDown = true;
  journal(`關閉控制台（${reason}）…`);
  if (tickTimer) { try { clearInterval(tickTimer); } catch {} }
  try {
    await Promise.all([stopService('snowluma'), stopService('bridge')]);
  } catch (error) {
    journal('關閉時停止服務出錯：', error);
  }
  for (const server of [dashboardServer, ...proxyServers]) {
    try { server?.close(); } catch {}
  }
  setTimeout(() => process.exit(0), 300);
}

/* ------------------------------ 啟動 ------------------------------ */

async function listenAsync(server, port, label) {
  await new Promise((resolve, reject) => {
    const onError = (error) => reject(error);
    server.once('error', onError);
    server.listen(port, '127.0.0.1', () => {
      server.removeListener('error', onError);
      resolve();
    });
  });
  journal(`${label} 已監聽 127.0.0.1:${port}`);
}

async function main() {
  journal(`===== QQBot 控制台啟動 v${APP_VERSION}（pid ${process.pid}）=====`);
  journal(`設定：dashboard=${PORT} bridgeProxy=${BRIDGE_PROXY_PORT} snowlumaProxy=${SNOWLUMA_PROXY_PORT}`);

  dashboardServer = http.createServer((req, res) => {
    handleDashboard(req, res).catch((error) => {
      journal('未處理的請求錯誤：', error);
      try { if (!res.headersSent) { res.writeHead(500); res.end('internal error'); } else res.end(); } catch {}
    });
  });

  try {
    await listenAsync(dashboardServer, PORT, 'QQBot 控制台');
  } catch (error) {
    const msg = `[${localStamp()}] 控制台埠 ${PORT} 無法監聽：${error.message}`;
    console.error(msg);
    try { fs.appendFileSync(path.join(LOG_DIR, 'server-error.log'), msg + '\n'); } catch {}
    process.exit(1);
  }

  try {
    proxyServers.push(createFrameProxy({ name: 'qq-bridge 控制台', listenPort: BRIDGE_PROXY_PORT, targetPort: BRIDGE.port }));
    proxyServers.push(createFrameProxy({ name: 'SnowLuma WebUI', listenPort: SNOWLUMA_PROXY_PORT, targetPort: SNOWLUMA.webPort, injectToken: getSlToken }));
  } catch (error) {
    journal('代理啟動失敗：', error);
  }

  // 開機守護：預設把 QQ 服務（SnowLuma + bridge）拉起來；已跑的就只監控。
  if (settings.autoStart !== false) {
    for (const name of ['snowluma', 'bridge']) {
      svc[name].desired = true;
      svc[name].downSince = Date.now() - 60000;
    }
  }
  svc.dsh.desired = false;

  // 若 DSH 已經在跑，之後視為「可被守護」？不主動改状态，只顯示 running。
  tickTimer = setInterval(() => { void tick(); }, 2500);
  // DSH 模型目錄（含 Kiro 等插件 provider）要保持新鮮：/api/status 同步讀快取，沒人刷新就會退回只剩 yml 裡的 provider。
  // 取不到時（例如 bridge 剛重啟）保留上一份有效目錄，不會把 Kiro 清掉。
  void refreshLiveCatalog(true);
  // 啟動初期 bridge 可能還沒起來：前 2 分鐘每 5 秒試一次，之後每 30 秒刷新。
  const catBoot = setInterval(() => { void refreshLiveCatalog(true); }, 5000);
  setTimeout(() => clearInterval(catBoot), 120000).unref?.();
  setInterval(() => { void refreshLiveCatalog(true); }, 30000).unref?.();
  void tick();
  journal('QQBot 控制台就緒：' + DASHBOARD_BASE + '/');
}

process.on('uncaughtException', (error) => journal('uncaughtException：', error));
process.on('unhandledRejection', (error) => journal('unhandledRejection：', error));

main().catch((error) => {
  journal('主程序啟動失敗：', error);
  process.exit(1);
});
