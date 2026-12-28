#!/usr/bin/env node
/**
 * 把 mai-web MCP 接進 DSH desktop profile（可重跑；已存在就不重複加）。
 *   - cordis.patch.yml 加 id: mcp-mai-web 的 insert 操作
 *   - qq-agent-presets 的 SAFE_PREFIXES 加 mcp__mai-web__
 * 改完要「完全退出 DSH Desktop 再重開」才生效（本腳本不會幫你重啟）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const HERE = path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'));
const QQB = 'D:\\QQbot\\QQbridge';
const PATCH = 'C:\\Users\\YOUR_NAME\\.dsh\\profiles\\desktop\\cordis.patch.yml';
const RESTRICT = path.join(QQB, 'plugins', 'qq-agent-presets', 'qq-tool-restrict.mjs');
const BACKUPS = 'D:\\QQbot\\QQbotStart\\backups';
const VENV_PY = path.join(HERE, '.venv', 'Scripts', 'python.exe');
const SERVER = path.join(HERE, 'server.py');

const req = createRequire(path.join(QQB, 'package.json'));
const yaml = req('js-yaml');

const stamp = (() => { const d = new Date(); const p = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}${p(d.getMonth()+1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`; })();
fs.mkdirSync(BACKUPS, { recursive: true });

for (const f of [VENV_PY, SERVER]) {
  if (!fs.existsSync(f)) { console.error('缺少：' + f); process.exit(1); }
}

// --- 1) cordis.patch.yml ---
let text = fs.readFileSync(PATCH, 'utf8');
if (text.includes('id: mcp-mai-web')) {
  console.log('cordis.patch.yml 已有 mcp-mai-web，跳過');
} else {
  const marker = '# === qq-bridge MCP END ===';
  if (!text.includes(marker)) { console.error('cordis.patch.yml 找不到 MCP END 標記'); process.exit(1); }
  fs.copyFileSync(PATCH, path.join(BACKUPS, `cordis.patch.yml.${stamp}.maiweb.bak`));
  const block = [
    '- insert:',
    '    - id: mcp-mai-web',
    "      name: '@deepseek-ai/dsh-mcp-client'",
    '      config:',
    '        serverName: mai-web',
    '        transport: stdio',
    `        command: '${VENV_PY.replace(/'/g, "''")}'`,
    '        args:',
    `          - '${SERVER.replace(/'/g, "''")}'`,
    '        env:',
    "          PYTHONUTF8: '1'",
    "          PYTHONIOENCODING: 'utf-8'",
    '        toolCallTimeoutMs: 158000',
    '',
  ].join('\n');
  text = text.replace(marker, block + '\n' + marker);
  // fail-safe：寫之前先 parse
  const doc = yaml.load(text);
  if (!Array.isArray(doc) || !JSON.stringify(doc).includes('mcp-mai-web')) { console.error('YAML 驗證失敗，已取消'); process.exit(1); }
  fs.writeFileSync(PATCH, text, 'utf8');
  console.log('已加入 cordis.patch.yml：mcp-mai-web（備份已存 backups/）');
}

// --- 2) qq-tool-restrict.mjs 白名單 ---
let rtext = fs.readFileSync(RESTRICT, 'utf8');
if (rtext.includes("'mcp__mai-web__'")) {
  console.log('qq-tool-restrict SAFE_PREFIXES 已有 mcp__mai-web__，跳過');
} else {
  fs.copyFileSync(RESTRICT, path.join(BACKUPS, `qq-tool-restrict.mjs.${stamp}.bak`));
  rtext = rtext.replace("  'mcp__web-search-safe__',\n]", "  'mcp__web-search-safe__',\n  // local_mai-web MCP 移植版（QQbotStart\\mai-web-mcp）\n  'mcp__mai-web__',\n]");
  if (!rtext.includes("'mcp__mai-web__'")) { console.error('改 whitelist 失敗（找不到插入點）'); process.exit(1); }
  fs.writeFileSync(RESTRICT, rtext, 'utf8');
  console.log('已加入 qq-tool-restrict.mjs 的白名單 mcp__mai-web__（備份已存 backups/）');
}

console.log('完成。請「完全退出 DSH Desktop 再重開」，新的 MCP server 與工具白名單才會載入。');
