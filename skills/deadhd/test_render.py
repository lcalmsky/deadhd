#!/usr/bin/env python3
"""render.py 의 렌더 결과와 입력 검증을 확인한다."""
import base64
import functools
import hashlib
import http.server
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
RENDER = os.path.join(HERE, 'render.py')
STATE = os.path.join(HERE, 'state.py')
HUB = os.path.join(HERE, 'hub.py')
SERVE = os.path.join(HERE, 'serve.py')
TEMPLATE = os.path.join(HERE, 'template.html')
HUB_TEMPLATE = os.path.join(HERE, 'hub.html')
THEMES_CSS = os.path.join(HERE, 'themes.css')
EXAMPLE = os.path.join(HERE, 'example.json')
MISSING_CONFIG = os.path.join(tempfile.gettempdir(), 'deadhd-no-such-config', 'config.json')
# 테스트 렌더가 사용자의 실제 허브(/tmp/deadhd-hub.html)를 덮어쓰지 않게 임시 경로로 돌린다.
TEST_HUB = os.path.join(tempfile.gettempdir(), 'deadhd-test-hub.html')

EXTRA_THEMES = ('neon', 'synthwave', 'matrix', 'nord', 'paper', 'sakura', 'ink')
FONT_PRESETS = (
    'pretendard', 'noto-sans', 'plex-sans', 'gothic-a1', 'nanum-gothic', 'noto-serif',
    'nanum-myeongjo', 'hahmlet', 'gowun-batang', 'do-hyeon', 'black-han-sans',
)
THEME_TOKENS = (
    '--bg', '--bg-2', '--card', '--card-line', '--ink', '--ink-2', '--ink-3',
    '--done', '--done-2', '--done-deep', '--now', '--now-2', '--now-deep', '--now-hi',
    '--side', '--side-hi', '--left', '--blocked', '--blocked-2', '--blocked-deep',
    '--track', '--tip', '--count-end', '--scroll', '--scroll-hover',
    '--glow-a', '--glow-b', '--glow-c',
)


def run_render(data_path, out_path, theme=None, config_path=None, env_extra=None, session=None,
               view=None, page=False):
    env = dict(os.environ)
    env['DEADHD_CONFIG'] = config_path if config_path is not None else MISSING_CONFIG
    # 세션·이력·상태가 이 테스트를 실행한 세션에서 새어 들어오지 않게 한다.
    for key in ('XDG_CONFIG_HOME', 'CLAUDE_CODE_SESSION_ID', 'DEADHD_STATE_DIR', 'DEADHD_HISTORY'):
        env.pop(key, None)
    env['DEADHD_HUB'] = TEST_HUB
    if env_extra:
        env.update(env_extra)
    cmd = [sys.executable, RENDER]
    if theme is not None:
        cmd += ['--theme', theme]
    if view is not None:
        cmd += ['--view', view]
    if page:
        cmd += ['--page']
    if session is not None:
        cmd += ['--session', session]
    cmd += [data_path, out_path]
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def run_state(payload, state_dir, env_extra=None, raw=None):
    env = dict(os.environ)
    env['DEADHD_CONFIG'] = MISSING_CONFIG
    env.pop('XDG_CONFIG_HOME', None)
    env['DEADHD_STATE_DIR'] = state_dir
    env['DEADHD_HUB'] = TEST_HUB
    if env_extra:
        env.update(env_extra)
    text = raw if raw is not None else json.dumps(payload, ensure_ascii=False)
    return subprocess.run([sys.executable, STATE], input=text, capture_output=True, text=True, env=env)


def run_off(state_dir, args=(), env_extra=None):
    env = dict(os.environ)
    env['DEADHD_CONFIG'] = MISSING_CONFIG
    env.pop('XDG_CONFIG_HOME', None)
    env.pop('CLAUDE_CODE_SESSION_ID', None)
    env['DEADHD_STATE_DIR'] = state_dir
    env['DEADHD_HUB'] = TEST_HUB
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, STATE, '--off', *args], capture_output=True, text=True, env=env)


def load_state_symbol(name):
    """state.py 를 import 하면 sys.path 와 __pycache__ 를 건드려야 해서 소스만 실행해 꺼낸다."""
    namespace = {'__name__': 'state_under_test', '__file__': STATE}
    with open(STATE, encoding='utf-8') as f:
        exec(compile(f.read(), STATE, 'exec'), namespace)
    return namespace[name]


VALID_SESSION_ID = load_state_symbol('valid_session_id')
REPLY_TAIL = load_state_symbol('reply_tail')
REPLY_TAIL_CHARS = load_state_symbol('REPLY_TAIL_CHARS')


def run_place_of(cwd, env_extra=None):
    """hub.py 를 import 하면 이 테스트 프로세스의 sys.path 와 sys.modules 를 건드려 따로 띄운다."""
    env = dict(os.environ)
    # hub.py 자체의 .pyc 는 import 하는 쪽이 먼저 쓰므로 스킬 폴더에 남지 않게 막는다.
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if env_extra:
        env.update(env_extra)
    code = ('import json, sys; sys.path.insert(0, %r); import hub; '
            'print(json.dumps(hub.place_of(%r), ensure_ascii=False))' % (HERE, cwd))
    r = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def load_example():
    with open(EXAMPLE, encoding='utf-8') as f:
        return json.load(f)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def html_tag(html):
    m = re.search(r'<html[^>]*>', html)
    assert m is not None, '<html> 태그를 찾지 못했다'
    return m.group(0)


def data_block(html):
    m = re.search(r'<script id="progress-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, '데이터 script 블록을 찾지 못했다'
    return m.group(1)


def parse_block(block):
    return json.loads(block.replace('<\\/', '</').replace('<\\!--', '<!--'))


NODE = shutil.which('node')

# 렌더된 HTML 의 본문 스크립트를 그대로 실행해 linkify 가 만든 <a> 를 꺼낸다.
# 링크 동작은 스크립트 전체가 돌아야 만들어지므로, 스크립트가 요구하는 만큼의
# 가짜 DOM 만 node 쪽에 세우고 함수 정의를 줄 번호로 잘라내지 않는다.
LINKIFY_HARNESS = r'''
const fs = require('fs');
const code0 = fs.readFileSync(process.argv[2], 'utf8');
const rawData = fs.readFileSync(process.argv[3], 'utf8');

function textOf(n) {
  if (n.tag === '#text') return n.text;
  let s = '';
  for (const k of n.children) s += textOf(k);
  return s;
}

function textNode(s) {
  const n = new El('#text');
  n.text = String(s);
  return n;
}

const DOC_ROOT = { docRoot: true };
function setParent(child, parent) {
  Object.defineProperty(child, 'parentNode', { value: parent, writable: true, configurable: true, enumerable: false });
}

function El(tag) {
  this.tag = tag;
  this.tagName = tag === '#text' ? '#text' : tag.toUpperCase();
  this.nodeType = tag === '#text' ? 3 : 1;
  this.children = [];
  this.attrs = {};
  this.dataset = {};
  this.hidden = false;
  this.text = '';
  this.id = '';
  this.href = null;
  this._cls = '';
  const self = this;
  this.style = { setProperty: function (k, v) { this[k] = v; } };
  const classes = function () { return self._cls ? self._cls.split(' ').filter(Boolean) : []; };
  this.classList = {
    add: function (c) { if (!classes().includes(c)) self._cls = classes().concat(c).join(' '); },
    remove: function (c) { self._cls = classes().filter(x => x !== c).join(' '); },
    contains: function (c) { return classes().includes(c); },
    toggle: function (c, force) {
      const on = force === undefined ? !classes().includes(c) : !!force;
      if (on) this.add(c); else this.remove(c);
      return on;
    }
  };
}

Object.defineProperty(El.prototype, 'className', {
  get: function () { return this._cls; },
  set: function (v) { this._cls = String(v); }
});

// Chrome 은 문서에 붙지 않았거나 조상이 display:none 인 요소에 넣은 scrollLeft 를 무시한다.
Object.defineProperty(El.prototype, 'scrollLeft', {
  get: function () { return this._scrollLeft || 0; },
  set: function (v) {
    let n = this;
    while (n && !n.docRoot) {
      if (n.hidden === true) return;
      n = n.parentNode;
    }
    if (!n) return;
    Object.defineProperty(this, '_scrollLeft', { value: Number(v) || 0, writable: true, configurable: true });
  }
});

Object.defineProperty(El.prototype, 'textContent', {
  get: function () { return textOf(this); },
  set: function (v) {
    v = String(v);
    this.children = v === '' ? [] : [textNode(v)];
  }
});

El.prototype.appendChild = function (c) {
  if (c.tag === '#fragment') {
    for (const k of c.children) { this.children.push(k); setParent(k, this); }
    return c;
  }
  this.children.push(c);
  setParent(c, this);
  return c;
};
El.prototype.setAttribute = function (k, v) {
  this.attrs[k] = String(v);
  if (k === 'class') this._cls = String(v);
};
El.prototype.addEventListener = function (type, fn) { (this._on || (this._on = {}))[type] = fn; };
El.prototype.click = function () { const fn = this._on && this._on.click; if (fn) fn(); };
El.prototype.keydown = function (key) {
  const fn = this._on && this._on.keydown;
  if (fn) fn({ key: key, preventDefault: function () { this.defaultPrevented = true; } });
};
El.prototype.focus = function () {};
El.prototype.remove = function () {};
El.prototype.getBoundingClientRect = function () { return { left: 0, top: 0, width: 0, height: 0 }; };
El.prototype.querySelector = function () { return null; };

function makeDocument(raw) {
  const byId = new Map();
  const queries = new Map();
  const doc = {
    body: new El('body'),
    createElement: function (t) { return new El(t); },
    createElementNS: function (ns, t) { return new El(t); },
    createTextNode: function (t) { return textNode(t); },
    createDocumentFragment: function () { return new El('#fragment'); },
    addEventListener: function (type, fn) { (doc._on || (doc._on = {}))[type] = fn; },
    getElementById: function (id) {
      if (!byId.has(id)) { const e = new El('div'); e.id = id; setParent(e, doc.body); byId.set(id, e); }
      return byId.get(id);
    },
    querySelector: function (sel) {
      if (!queries.has(sel)) { const e = new El('div'); e.sel = sel; setParent(e, doc.body); queries.set(sel, e); }
      return queries.get(sel);
    }
  };
  setParent(doc.body, DOC_ROOT);
  doc.getElementById('progress-data').textContent = raw;
  doc._byId = byId;
  doc._queries = queries;
  return doc;
}

function serialize(n) {
  if (n.tag === '#text') return { t: '#text', text: n.text };
  const o = { t: n.tagName, text: textOf(n) };
  if (n.id) o.id = n.id;
  if (n.className) o.cls = n.className;
  if (n.href != null) o.href = n.href;
  if (n.sel) o.sel = n.sel;
  if (n.hidden) o.hidden = true;
  if (n.innerHTML != null) o.html = n.innerHTML;
  if (n.scrollLeft) o.scrollLeft = n.scrollLeft;
  if (n.dataset && Object.keys(n.dataset).length) o.data = Object.assign({}, n.dataset);
  if (n.attrs && Object.keys(n.attrs).length) o.attrs = Object.assign({}, n.attrs);
  const style = {};
  for (const k in n.style) { if (typeof n.style[k] !== 'function') style[k] = n.style[k]; }
  if (Object.keys(style).length) o.style = style;
  if (n.children.length) o.kids = n.children.map(serialize);
  return o;
}

const probeSrc = "\n  globalThis.__linkProbe = { httpHref: httpHref, linkElInfo: function (h) { var n = linkEl(h, document.createTextNode('t'), 'lnk'); return { tag: n.tagName, href: n.href == null ? null : n.href }; }, fmtClock: function (t, v) { return fmtClock(t, v); }, fmtDur: fmtDur, compactRender: function (v, oe, chip) { vst.v = v; vst.oe = oe; vst.chip = chip; return RENDER[v](); }, i18nKeys: (function () { function flat(o, p) { var out = []; Object.keys(o).forEach(function (k) { var v = o[k], q = p ? p + '.' + k : k; if (v && typeof v === 'object') out = out.concat(flat(v, q)); else out.push(q); }); return out.sort(); } return { ko: flat(I18N.ko, ''), en: flat(I18N.en, '') }; })() };\n";
const idx = code0.lastIndexOf('})();');
if (idx < 0) throw new Error('IIFE 끝을 찾지 못했다');
const code = code0.slice(0, idx) + probeSrc + code0.slice(idx);

// 인자 없는 new Date() 와 Date.now 만 고정 시각으로 바꾼다. 인자가 있으면 실제 Date 그대로다.
function fixClock(iso) {
  const RealDate = Date;
  const fixedMs = new RealDate(iso).getTime();
  function FixedDate(...args) {
    if (!new.target) return new RealDate(fixedMs).toString();
    return args.length === 0 ? new RealDate(fixedMs) : new RealDate(...args);
  }
  FixedDate.prototype = RealDate.prototype;
  FixedDate.now = function () { return fixedMs; };
  FixedDate.parse = RealDate.parse;
  FixedDate.UTC = RealDate.UTC;
  globalThis.Date = FixedDate;
}

const fixedNow = process.argv[5] || '';
if (fixedNow) fixClock(fixedNow);

// 갱신 루프를 돌리려면 location·fetch·setTimeout 을 갈아 끼워야 한다. 스크립트는 이 셋을 전역 식별자로만 부른다.
const realSetTimeout = setTimeout;
const cases = process.argv[4] ? JSON.parse(fs.readFileSync(process.argv[4], 'utf8')) : null;
const refresh = (cases && cases.refresh) || null;

const doc = makeDocument(rawData);
if (process.argv[6]) doc.getElementById('flow').clientWidth = Number(process.argv[6]);
// ownCode 는 지금 돌리는 스크립트의 원본이다. 이게 있어야 「템플릿이 바뀌면 재로드」 분기가 산다.
if (refresh && refresh.currentScript) doc.currentScript = { textContent: code0 };
if (refresh && refresh.hidden) doc.hidden = true;
const ss = {
  _m: {},
  getItem: function (k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; },
  setItem: function (k, v) { this._m[k] = String(v); }
};
const seed = process.argv[7] ? JSON.parse(fs.readFileSync(process.argv[7], 'utf8')) : null;
if (seed) Object.assign(ss._m, seed);

// 짧은 스파클 타이머도 여기 모인다. 갱신 타이머(15초)만 골라 쓴다.
const timers = [];
const fakeSetTimeout = function (fn, ms) { timers.push({ fn: fn, ms: ms, done: false }); return timers.length; };
const pendingTimers = () => timers.filter(t => t.ms === 15000 && !t.done).length;
let reloads = 0;
const fakeLocation = refresh && refresh.location
  ? Object.assign({}, refresh.location, { reload: function () { reloads++; } })
  : undefined;
const fetched = [];
const pages = (refresh && refresh.pages) || [];
let pageIndex = 0;
const fakeFetch = function (url, opts) {
  fetched.push({ url: url, opts: opts || null });
  const page = pages[pageIndex++];
  if (page === null || page === undefined) return Promise.reject(new Error('offline'));
  if (typeof page === 'object') return Promise.resolve({ ok: false, status: page.status, text: function () { return Promise.resolve(''); } });
  return Promise.resolve({ ok: true, status: 200, text: function () { return Promise.resolve(String(page)); } });
};
const run = new Function('document', 'matchMedia', 'sessionStorage', 'location', 'fetch', 'setTimeout', code);
run(doc, function () { return { matches: false, addEventListener: function () {} }; }, ss,
    fakeLocation, fakeFetch, fakeSetTimeout);

const probe = globalThis.__linkProbe;
function info(h) { return probe.linkElInfo(h); }

const nodes = {};
for (const entry of doc._byId) {
  if (entry[0] === 'progress-data') continue;
  nodes[entry[0]] = serialize(entry[1]);
}

// 클릭 한 번으로 상태가 store 에 남는지 보려면 핸들러를 실제로 불러야 한다.
function matchesClick(n, spec) {
  if (spec.cls && !(n.className || '').split(' ').includes(spec.cls)) return false;
  if (spec.text != null && textOf(n) !== spec.text) return false;
  if (spec.lane != null && (n.dataset || {}).lane !== spec.lane) return false;
  return true;
}
function findNodes(spec) {
  const found = [];
  for (const entry of doc._byId) {
    if (entry[0] === 'progress-data') continue;
    (function walk(n) {
      if (matchesClick(n, spec)) found.push(n);
      for (const kid of n.children) walk(kid);
    })(entry[1]);
  }
  return found;
}
function pickNode(spec, what) {
  const node = findNodes(spec)[spec.nth || 0];
  if (!node) throw new Error(what + ' 노드를 찾지 못했다: ' + JSON.stringify(spec));
  return node;
}
function clickSpec(spec) { pickNode(spec, '클릭할').click(); }
for (const spec of (cases && cases.clicks) || []) clickSpec(spec);

// 포커스와 키 입력은 클릭과 같은 노드 찾기 규칙을 쓴다.
function focusinSpec(spec) {
  const node = pickNode(spec, '포커스를 보낼');
  const fn = doc._on && doc._on.focusin;
  if (fn) fn({ target: node });
}
for (const spec of (cases && cases.focusins) || []) focusinSpec(spec);
for (const spec of (cases && cases.keys) || []) pickNode(spec, '키를 보낼').keydown(spec.key);

// nodes 는 클릭 전 스냅숏이라, 클릭이 바꾼 상태는 여기서 한 번 더 뜬다.
const nodesAfter = {};
for (const entry of doc._byId) {
  if (entry[0] === 'progress-data') continue;
  nodesAfter[entry[0]] = serialize(entry[1]);
}

const fmt = cases ? {
  clock: (cases.clock || []).map(c => probe.fmtClock(c[0], c[1])),
  dur: (cases.dur || []).map(m => probe.fmtDur(m))
} : null;

const sleep = ms => new Promise(resolve => realSetTimeout(resolve, ms));

function snapshot() {
  const now = {};
  for (const entry of doc._byId) {
    if (entry[0] === 'progress-data') continue;
    now[entry[0]] = serialize(entry[1]);
  }
  const notice = doc.getElementById('notice');
  const compact = doc.getElementById('compact');
  return {
    nodes: now,
    storage: Object.assign({}, ss._m),
    notice: { text: notice.textContent, hidden: !!notice.hidden },
    reloads: reloads,
    fetched: fetched.slice(),
    pending: pendingTimers(),
    compact: compact.innerHTML == null ? null : compact.innerHTML
  };
}

// 갱신은 setTimeout 체인이라 가짜 타이머를 하나씩 돌려야 진행된다. fetch 프로미스 체인은 0ms 대기로 흘린다.
(async () => {
  const ticks = [];
  if (refresh) {
    for (const spec of (refresh.toggles || [])) {
      doc.getElementById('compact')._on.toggle({ target: { dataset: { g: spec.g }, open: spec.open } });
    }
    if (refresh.flowScroll != null) doc.getElementById('flow').scrollLeft = refresh.flowScroll;
    for (let i = 0; i < pages.length; i++) {
      const timer = timers.filter(t => t.ms === 15000 && !t.done).pop();
      if (!timer) { ticks.push({ scheduled: false, pending: pendingTimers(), fetched: fetched.slice(), reloads: reloads }); break; }
      timer.done = true;
      timer.fn();
      await sleep(0);
      await sleep(0);
      ticks.push(snapshot());
    }
    if (refresh.visibility) {
      doc.hidden = false;
      const fn = doc._on && doc._on.visibilitychange;
      if (fn) fn();
      await sleep(0);
      await sleep(0);
      ticks.push(snapshot());
    }
  }
  process.stdout.write(JSON.stringify({
    fmt: fmt,
    compact: cases && cases.compact ? probe.compactRender(cases.compact.v, cases.compact.oe, cases.compact.chip) : null,
    probe: {
      httpHref_javascript: probe.httpHref('javascript:alert(1)'),
      httpHref_http: probe.httpHref('http://ok.test/x'),
      httpHref_upper: probe.httpHref('HTTPS://OK.test/y'),
      httpHref_null: probe.httpHref(null),
      link_javascript: info('javascript:alert(1)'),
      link_data: info('data:text/html,x'),
      link_ftp: info('ftp://example.com/x'),
      link_mailto: info('mailto:a@b.c'),
      link_http: info('http://ok.test/x'),
      link_upper: info('HTTPS://OK.test/y'),
      link_null: info(null),
      link_number: info(123),
      i18nKeys: probe.i18nKeys
    },
    nodes: nodes,
    nodesAfter: nodesAfter,
    storage: ss._m,
    queried: Array.from(doc._queries.keys()),
    refresh: { ticks: ticks, reloads: reloads, fetched: fetched, pending: pendingTimers() }
  }));
})();
'''


def script_block(html):
    # 데이터 블록 안에 script 태그 글자가 들어 있으면 그것까지 블록으로 세게 된다. 브라우저는
    # 그 글자를 데이터로만 읽으므로, 데이터 요소를 걷어낸 뒤 본문 블록을 찾는다.
    body = re.sub(r'<script id="[^"]*" type="application/json">.*?</script>', '', html, flags=re.S)
    # 머리말의 테마 부트스트랩은 화면을 그리는 본문 스크립트가 아니므로 세지 않는다.
    body = re.sub(r'<script id="theme-boot">.*?</script>', '', body, flags=re.S)
    blocks = re.findall(r'<script>(.*?)</script>', body, re.S)
    assert len(blocks) == 1, '본문 script 블록이 정확히 하나가 아니다: %d개' % len(blocks)
    return blocks[0]


# 렌더된 허브 HTML 의 스크립트를 그대로 실행해 만든 DOM 을 꺼낸다.
HUB_HARNESS = r'''
const fs = require('fs');
const code = fs.readFileSync(process.argv[2], 'utf8');
const rawData = fs.readFileSync(process.argv[3], 'utf8');

function textOf(n) {
  if (n.tag === '#text') return n.text;
  let s = '';
  for (const k of n.children) s += textOf(k);
  return s;
}

function textNode(s) {
  const n = new El('#text');
  n.text = String(s);
  return n;
}

function El(tag) {
  this.tag = tag;
  this.tagName = tag === '#text' ? '#text' : tag.toUpperCase();
  this.nodeType = tag === '#text' ? 3 : 1;
  this.children = [];
  this.attrs = {};
  this.dataset = {};
  this.hidden = false;
  this.text = '';
  this.id = '';
  this.href = null;
  this._cls = '';
  const self = this;
  this.style = { setProperty: function (k, v) { this[k] = v; } };
  this.classList = { add: function (c) { self._cls = self._cls ? self._cls + ' ' + c : c; } };
}

Object.defineProperty(El.prototype, 'className', {
  get: function () { return this._cls; },
  set: function (v) { this._cls = String(v); }
});

Object.defineProperty(El.prototype, 'textContent', {
  get: function () { return textOf(this); },
  set: function (v) {
    v = String(v);
    this.children = v === '' ? [] : [textNode(v)];
  }
});

El.prototype.appendChild = function (c) {
  if (c.tag === '#fragment') {
    for (const k of c.children) this.children.push(k);
    return c;
  }
  this.children.push(c);
  return c;
};
El.prototype.setAttribute = function (k, v) {
  this.attrs[k] = String(v);
  if (k === 'class') this._cls = String(v);
};
El.prototype.addEventListener = function (type, fn) { (this._on || (this._on = {}))[type] = fn; };
El.prototype.focus = function () {};

function makeDocument(raw) {
  const byId = new Map();
  const queries = new Map();
  const doc = {
    createElement: function (t) { return new El(t); },
    createElementNS: function (ns, t) { return new El(t); },
    createTextNode: function (t) { return textNode(t); },
    createDocumentFragment: function () { return new El('#fragment'); },
    addEventListener: function (type, fn) { (doc._on || (doc._on = {}))[type] = fn; },
    getElementById: function (id) {
      if (!byId.has(id)) { const e = new El('div'); e.id = id; byId.set(id, e); }
      return byId.get(id);
    },
    querySelector: function (sel) {
      if (!queries.has(sel)) queries.set(sel, new El('div'));
      return queries.get(sel);
    }
  };
  doc.getElementById('hub-data').textContent = raw;
  doc._byId = byId;
  doc._queries = queries;
  return doc;
}

function serialize(n) {
  if (n.tag === '#text') return { t: '#text', text: n.text };
  const o = { t: n.tagName, text: textOf(n) };
  if (n.id) o.id = n.id;
  if (n.className) o.cls = n.className;
  if (n.href != null) o.href = n.href;
  if (n.hidden) o.hidden = true;
  if (n.attrs && Object.keys(n.attrs).length) o.attrs = Object.assign({}, n.attrs);
  const style = {};
  for (const k in n.style) { if (typeof n.style[k] !== 'function') style[k] = n.style[k]; }
  if (Object.keys(style).length) o.style = style;
  if (n.children.length) o.kids = n.children.map(serialize);
  return o;
}

function fixClock(iso) {
  const RealDate = Date;
  const fixedMs = new RealDate(iso).getTime();
  function FixedDate(...args) {
    if (!new.target) return new RealDate(fixedMs).toString();
    return args.length === 0 ? new RealDate(fixedMs) : new RealDate(...args);
  }
  FixedDate.prototype = RealDate.prototype;
  FixedDate.now = function () { return fixedMs; };
  FixedDate.parse = RealDate.parse;
  FixedDate.UTC = RealDate.UTC;
  globalThis.Date = FixedDate;
}

const fixedNow = process.argv[4] || '';
if (fixedNow) fixClock(fixedNow);

// 세션 페이지 하네스와 같은 방식으로 location·fetch·setTimeout 을 갈아 끼운다.
const realSetTimeout = setTimeout;
const refresh = process.argv[7] ? JSON.parse(fs.readFileSync(process.argv[7], 'utf8')) : null;

const ss = {
  _m: {},
  getItem: function (k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; },
  setItem: function (k, v) { this._m[k] = String(v); }
};
const seed = process.argv[5] ? JSON.parse(fs.readFileSync(process.argv[5], 'utf8')) : null;
if (seed) Object.assign(ss._m, seed);

const doc = makeDocument(rawData);
if (refresh && refresh.currentScript) doc.currentScript = { textContent: code };
if (refresh && refresh.hidden) doc.hidden = true;
const timers = [];
const fakeSetTimeout = function (fn, ms) { timers.push({ fn: fn, ms: ms, done: false }); return timers.length; };
const pendingTimers = () => timers.filter(t => t.ms === 15000 && !t.done).length;
let reloads = 0;
const fakeLocation = refresh && refresh.location
  ? Object.assign({}, refresh.location, { reload: function () { reloads++; } })
  : undefined;
const fetched = [];
const pages = (refresh && refresh.pages) || [];
let pageIndex = 0;
const fakeFetch = function (url, opts) {
  fetched.push({ url: url, opts: opts || null });
  const page = pages[pageIndex++];
  if (page === null || page === undefined) return Promise.reject(new Error('offline'));
  if (typeof page === 'object') return Promise.resolve({ ok: false, status: page.status, text: function () { return Promise.resolve(''); } });
  return Promise.resolve({ ok: true, status: 200, text: function () { return Promise.resolve(String(page)); } });
};
new Function('document', 'sessionStorage', 'location', 'fetch', 'setTimeout', code)(
  doc, ss, fakeLocation, fakeFetch, fakeSetTimeout);

// 포커스가 들어온 것처럼 만들어 focusin 처리기가 남긴 기록을 본다.
function findNode(cls, text) {
  for (const entry of doc._byId) {
    if (entry[0] === 'hub-data') continue;
    const hit = (function walk(n) {
      if ((n.className || '').split(' ').includes(cls) && (text == null || textOf(n) === text)) return n;
      for (const kid of n.children) { const r = walk(kid); if (r) return r; }
      return null;
    })(entry[1]);
    if (hit) return hit;
  }
  return null;
}
const focusinAt = process.argv[6] ? JSON.parse(process.argv[6]) : null;
if (focusinAt) {
  const node = findNode(focusinAt.cls, focusinAt.text == null ? null : focusinAt.text);
  if (!node) throw new Error('포커스를 보낼 노드를 찾지 못했다: ' + JSON.stringify(focusinAt));
  const fn = doc._on && doc._on.focusin;
  if (fn) fn({ target: node });
}

const nodes = {};
for (const entry of doc._byId) {
  if (entry[0] === 'hub-data') continue;
  nodes[entry[0]] = serialize(entry[1]);
}

const sleep = ms => new Promise(resolve => realSetTimeout(resolve, ms));

function snapshot() {
  const now = {};
  for (const entry of doc._byId) {
    if (entry[0] === 'hub-data') continue;
    now[entry[0]] = serialize(entry[1]);
  }
  const notice = doc.getElementById('notice');
  return {
    nodes: now,
    storage: Object.assign({}, ss._m),
    notice: { text: notice.textContent, hidden: !!notice.hidden },
    reloads: reloads,
    fetched: fetched.slice(),
    pending: pendingTimers()
  };
}

// 세션 페이지 하네스와 같은 규칙으로 15초 타이머를 하나씩 돌린다.
(async () => {
  const ticks = [];
  if (refresh) {
    for (let i = 0; i < pages.length; i++) {
      const timer = timers.filter(t => t.ms === 15000 && !t.done).pop();
      if (!timer) { ticks.push({ scheduled: false, pending: pendingTimers(), fetched: fetched.slice(), reloads: reloads }); break; }
      timer.done = true;
      timer.fn();
      await sleep(0);
      await sleep(0);
      ticks.push(snapshot());
    }
  }
  process.stdout.write(JSON.stringify({
    nodes: nodes,
    storage: ss._m,
    queried: Array.from(doc._queries.keys()),
    refresh: { ticks: ticks, reloads: reloads, fetched: fetched, pending: pendingTimers() }
  }));
})();
'''


def hub_data_block(html):
    m = re.search(r'<script id="hub-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, '허브 데이터 script 블록을 찾지 못했다'
    return m.group(1)


def run_hub(state_dir, hub_path=None, theme=None, font=None, out=None, env_extra=None,
            clean=False):
    env = dict(os.environ)
    env['DEADHD_CONFIG'] = MISSING_CONFIG
    env.pop('XDG_CONFIG_HOME', None)
    env['DEADHD_STATE_DIR'] = state_dir
    env['DEADHD_HUB'] = hub_path if hub_path is not None else TEST_HUB
    if env_extra:
        env.update(env_extra)
    cmd = [sys.executable, HUB]
    if clean:
        cmd.append('--clean')
    if theme is not None:
        cmd += ['--theme', theme]
    if font is not None:
        cmd += ['--font', font]
    if out is not None:
        cmd.append(out)
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def run_hub_harness(html, fixed_now=None, storage=None, focusin=None, refresh=None):
    with tempfile.TemporaryDirectory(prefix='progress-hub-') as d:
        for name, text in (('harness.js', HUB_HARNESS), ('script.js', script_block(html)),
                           ('data.txt', hub_data_block(html))):
            with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                f.write(text)
        env = dict(os.environ, TZ='Asia/Seoul')
        cmd = [NODE, os.path.join(d, 'harness.js'), os.path.join(d, 'script.js'),
               os.path.join(d, 'data.txt'), fixed_now or '']
        if storage is not None:
            path = os.path.join(d, 'storage.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(storage, f, ensure_ascii=False)
            cmd.append(path)
        else:
            cmd.append('')
        cmd.append(json.dumps(focusin, ensure_ascii=False) if focusin is not None else '')
        if refresh is not None:
            path = os.path.join(d, 'refresh.json')
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(refresh, f, ensure_ascii=False)
            cmd.append(path)
        else:
            cmd.append('')
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=d, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def run_linkify_harness(html, cases=None, fixed_now=None, flow_width=None, storage=None):
    with tempfile.TemporaryDirectory(prefix='progress-linkify-') as d:
        files = {}
        for name, text in (
            ('harness.js', LINKIFY_HARNESS),
            ('script.js', script_block(html)),
            ('data.txt', data_block(html)),
        ):
            path = os.path.join(d, name)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text)
            files[name] = path
        cmd = [NODE, files['harness.js'], files['script.js'], files['data.txt']]
        env = dict(os.environ)
        cases_path = ''
        if cases is not None:
            cases_path = os.path.join(d, 'cases.json')
            with open(cases_path, 'w', encoding='utf-8') as f:
                json.dump(cases, f, ensure_ascii=False)
        storage_path = ''
        if storage is not None:
            storage_path = os.path.join(d, 'storage.json')
            with open(storage_path, 'w', encoding='utf-8') as f:
                json.dump(storage, f, ensure_ascii=False)
        # fmtClock 은 로컬 날짜를 보므로 실행 시차를 고정해 기대값을 결정적으로 만든다.
        if cases is not None or fixed_now is not None:
            env['TZ'] = 'Asia/Seoul'
        cmd += [cases_path, fixed_now or '', str(flow_width or ''), storage_path]
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=d, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def iter_nodes(node):
    yield node
    for kid in node.get('kids', ()):
        yield from iter_nodes(kid)


class TemplateLinkifyTest(unittest.TestCase):
    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-linkify-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_data(self, data):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return run_linkify_harness(f.read())

    def links(self, result):
        found = []
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if node['t'] == 'A':
                    found.append((node.get('href'), node['text']))
        return found

    def body_texts(self, result):
        card = result['nodes'].get('cards', {})
        return [n['text'] for n in iter_nodes(card) if n['t'] == 'P']

    def data_with_text(self, text, links=None, evidence=None):
        item = {'id': 'a', 'label': 'L', 'state': 'done', 'body': text}
        if evidence is not None:
            item['evidence'] = evidence
        data = {'title': 'T', 'items': [item]}
        if links is not None:
            data['links'] = links
        return data

    def test_longest_key_wins_and_boundaries_hold(self):
        text = 'SHOP-130 와 SHOP-13 그리고 SHOP-1300'
        links = {'SHOP-13': 'https://x.test/13', 'SHOP-130': 'https://x.test/130'}
        result = self.run_data(self.data_with_text(text, links))
        self.assertEqual(self.links(result), [
            ('https://x.test/130', 'SHOP-130'),
            ('https://x.test/13', 'SHOP-13'),
        ])
        self.assertIn(text, self.body_texts(result))

    def test_adjacent_word_chars_are_not_linked(self):
        text = 'xSHOP-13 그리고 SHOP-13_a'
        links = {'SHOP-13': 'https://x.test/13'}
        result = self.run_data(self.data_with_text(text, links))
        self.assertEqual(self.links(result), [])

    def test_regex_special_keys_match_only_themselves(self):
        text = 'shop-api#4120 와 a.b(1) 와 xshop-api#4120 그리고 a.b(1)2'
        links = {'shop-api#4120': 'https://gh.test/4120', 'a.b(1)': 'https://gh.test/ab1'}
        result = self.run_data(self.data_with_text(text, links))
        self.assertEqual(self.links(result), [
            ('https://gh.test/4120', 'shop-api#4120'),
            ('https://gh.test/ab1', 'a.b(1)'),
        ])
        self.assertIn(text, self.body_texts(result))

    def test_bare_url_drops_trailing_punctuation(self):
        text = '자세한 건 https://example.com/a?b=1. 참고'
        result = self.run_data(self.data_with_text(text))
        self.assertEqual(self.links(result), [
            ('https://example.com/a?b=1', 'https://example.com/a?b=1'),
        ])
        self.assertIn(text, self.body_texts(result))

    def test_url_links_work_without_links_map(self):
        text = 'SHOP-9999 그리고 https://example.com/x 참고'
        for links in (None, {}):
            with self.subTest(links=links):
                result = self.run_data(self.data_with_text(text, links))
                self.assertEqual(self.links(result), [
                    ('https://example.com/x', 'https://example.com/x'),
                ])

    def test_non_http_href_makes_no_anchor(self):
        result = self.run_data(self.data_with_text('평범한 본문', {}))
        probe = result['probe']
        self.assertIsNone(probe['httpHref_javascript'])
        self.assertIsNone(probe['httpHref_null'])
        self.assertEqual(probe['httpHref_http'], 'http://ok.test/x')
        self.assertEqual(probe['httpHref_upper'], 'HTTPS://OK.test/y')
        for key in ('link_javascript', 'link_data', 'link_ftp', 'link_mailto', 'link_null', 'link_number'):
            with self.subTest(href=key):
                self.assertNotEqual(probe[key]['tag'], 'A')
                self.assertIsNone(probe[key]['href'])
        self.assertEqual(probe['link_http'], {'tag': 'A', 'href': 'http://ok.test/x'})
        self.assertEqual(probe['link_upper'], {'tag': 'A', 'href': 'HTTPS://OK.test/y'})

    def ask_texts(self, result):
        found = []
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if node['t'] == 'P' and node.get('cls') == 'ask':
                    found.append(node['text'])
        return found

    def paragraph_texts(self, result):
        found = []
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if node['t'] == 'P':
                    found.append(node['text'])
        return found

    def blocked_item(self, **extra):
        item = {'id': 'a', 'label': 'L', 'state': 'blocked', 'body': '권한이 없다'}
        item.update(extra)
        return {'title': 'T', 'items': [item]}

    def test_blocked_card_draws_the_ask_beside_the_body(self):
        result = self.run_data(self.blocked_item(ask='권한을 승인해 주세요'))
        self.assertEqual(self.ask_texts(result), ['할 일 권한을 승인해 주세요'])
        # 막힌 카드는 #cards 가 아니라 #blocked 에 그려지므로 본문도 거기서 본다.
        self.assertEqual(self.paragraph_texts(result), ['권한이 없다', '할 일 권한을 승인해 주세요'])

    def test_blocked_card_without_an_ask_draws_no_ask(self):
        self.assertEqual(self.ask_texts(self.run_data(self.blocked_item())), [])

    def test_ask_on_a_step_that_is_not_blocked_is_not_drawn(self):
        result = self.run_data({'title': 'T', 'items': [
            {'id': 'a', 'label': 'L', 'state': 'now', 'body': '확인 중', 'ask': '확인해 주세요'},
        ]})
        self.assertEqual(self.ask_texts(result), [])

    def test_evidence_href_text_does_not_nest_anchor(self):
        links = {'SHOP-13': 'https://x.test/13'}
        evidence = [{'text': 'SHOP-13 티켓 확인', 'href': 'https://tracker.test/9'}]
        result = self.run_data(self.data_with_text('증거는 아래와 같다', links, evidence))
        anchors = [
            node for tree in result['nodes'].values()
            for node in iter_nodes(tree) if node['t'] == 'A'
        ]
        self.assertEqual(len(anchors), 1)
        anchor = anchors[0]
        self.assertEqual(anchor.get('href'), 'https://tracker.test/9')
        self.assertEqual(anchor['text'], 'SHOP-13 티켓 확인')
        self.assertFalse(any(n['t'] == 'A' for n in iter_nodes(anchor) if n is not anchor))


FIXED_NOW = '2026-10-03T10:00:00+09:00'


def mini_item(iid, state, **extra):
    item = {'id': iid, 'label': iid.upper(), 'state': state}
    item.update(extra)
    return item


class EtaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-eta-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def render(self, items, extra=None, now=FIXED_NOW):
        data = {'title': 'T', 'items': items}
        if extra:
            data.update(extra)
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out, env_extra={'DEADHD_NOW': now} if now else {})
        if r.returncode != 0:
            return r, None
        with open(out, encoding='utf-8') as f:
            return r, parse_block(data_block(f.read()))

    def render_file(self, path):
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return parse_block(data_block(f.read()))

    def render_with_mtime(self, items, mtime):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'title': 'T', 'items': items}, f, ensure_ascii=False)
        os.utime(path, (mtime, mtime))
        return path, self.render_file(path)

    def payload(self, items, **kwargs):
        r, parsed = self.render(items, **kwargs)
        self.assertEqual(r.returncode, 0, r.stderr)
        return parsed

    def test_eta_sums_now_and_left_estimates_without_side(self):
        items = [
            mini_item('a', 'done'),
            mini_item('b', 'now', estimate=30),
            mini_item('c', 'left', estimate=15),
            mini_item('d', 'side', estimate=999),
        ]
        parsed = self.payload(items)
        self.assertEqual(parsed['eta'], '2026-10-03T10:45:00+09:00')
        self.assertEqual(parsed['renderedAt'], FIXED_NOW)

    def test_eta_absent_when_blocked(self):
        items = [mini_item('a', 'now', estimate=30), mini_item('b', 'blocked')]
        self.assertNotIn('eta', self.payload(items))

    def test_eta_absent_when_any_pending_estimate_missing(self):
        for items in (
            [mini_item('a', 'now'), mini_item('b', 'left', estimate=15)],
            [mini_item('a', 'now', estimate=30), mini_item('b', 'left')],
        ):
            with self.subTest(items=items):
                self.assertNotIn('eta', self.payload(items))

    def test_eta_absent_when_nothing_pending(self):
        for items in ([mini_item('a', 'done')], [mini_item('a', 'side', estimate=30)]):
            with self.subTest(items=items):
                self.assertNotIn('eta', self.payload(items))

    def test_input_eta_and_rendered_at_are_replaced(self):
        items = [mini_item('a', 'now', estimate=30)]
        stale = '1999-01-01T00:00:00+09:00'
        parsed = self.payload(items, extra={'eta': stale, 'renderedAt': stale})
        self.assertEqual(parsed['eta'], '2026-10-03T10:30:00+09:00')
        self.assertEqual(parsed['renderedAt'], FIXED_NOW)

    def test_zulu_timestamps_are_accepted(self):
        items = [mini_item('a', 'done', startedAt='2026-10-02T22:35:00Z', doneAt='2026-10-03T01:35:00Z')]
        self.assertNotIn('eta', self.payload(items))

    def test_started_at_without_offset_is_rejected(self):
        items = [mini_item('a', 'done', startedAt='2026-10-02T22:35:00')]
        r, _ = self.render(items)
        self.assertEqual(r.returncode, 1)
        self.assertIn('items[0].startedAt', r.stderr)
        self.assertIn('시차', r.stderr)

    def test_unparsable_timestamp_is_rejected(self):
        items = [mini_item('a', 'done', doneAt='yesterday')]
        r, _ = self.render(items)
        self.assertEqual(r.returncode, 1)
        self.assertIn('items[0].doneAt', r.stderr)

    def test_done_before_started_is_rejected(self):
        items = [mini_item('a', 'done', startedAt='2026-10-03T10:00:00+09:00', doneAt='2026-10-03T09:00:00+09:00')]
        r, _ = self.render(items)
        self.assertEqual(r.returncode, 1)
        self.assertIn('items[0]', r.stderr)
        self.assertIn('doneAt', r.stderr)

    def test_bad_estimate_is_rejected(self):
        for value in (0, -3, True, '5'):
            with self.subTest(estimate=value):
                items = [mini_item('a', 'left', estimate=value)]
                r, _ = self.render(items)
                self.assertEqual(r.returncode, 1)
                self.assertIn('items[0].estimate', r.stderr)

    def test_non_finite_or_oversized_estimate_is_rejected(self):
        for value in (float('nan'), float('inf'), 525601, 1e30):
            with self.subTest(estimate=repr(value)):
                items = [mini_item('a', 'left', estimate=value)]
                r, _ = self.render(items)
                self.assertEqual(r.returncode, 1)
                self.assertIn('items[0].estimate', r.stderr)
                self.assertNotIn('Traceback', r.stderr)

    def test_started_at_alone_is_accepted(self):
        items = [mini_item('a', 'now', startedAt='2026-10-03T09:00:00+09:00', estimate=30)]
        self.assertEqual(self.payload(items)['eta'], '2026-10-03T10:30:00+09:00')

    def test_eta_baseline_is_the_data_file_mtime(self):
        mtime = 1759500000
        _, parsed = self.render_with_mtime(
            [mini_item('a', 'now', estimate=30), mini_item('b', 'left', estimate=15)], mtime
        )
        base = datetime.fromtimestamp(mtime).astimezone()
        self.assertEqual(parsed['dataAt'], base.isoformat(timespec='seconds'))
        self.assertEqual(parsed['eta'], (base + timedelta(minutes=45)).isoformat(timespec='seconds'))

    def test_eta_does_not_move_when_only_the_render_time_changes(self):
        path, first = self.render_with_mtime([mini_item('a', 'now', estimate=30)], 1759500000)
        time.sleep(1.05)
        second = self.render_file(path)
        self.assertNotEqual(second['renderedAt'], first['renderedAt'])
        self.assertEqual(second['dataAt'], first['dataAt'])
        self.assertEqual(second['eta'], first['eta'])


class TemplateTimeFormatTest(unittest.TestCase):
    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-fmt-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_cases(self, cases, extra=None):
        data = {'title': 'T', 'items': [mini_item('a', 'done')]}
        if extra:
            data.update(extra)
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return run_linkify_harness(f.read(), cases)['fmt']

    def test_fmt_clock(self):
        stamp = '2026-10-03T01:00:00+09:00'
        cases = {'clock': [
            ['2026-10-03T03:52:00+09:00', stamp],
            ['2026-10-04T03:52:00+09:00', stamp],
            ['2026-10-05T04:57:00+09:00', stamp],
            ['2026-10-01T04:57:00+09:00', stamp],
            ['2026-09-07T04:57:00+09:00', stamp],
            ['2026-10-04T00:05:00+09:00', '2026-10-03T23:59:00+09:00'],
            ['2026-10-04T00:05:00+09:00', '2026-10-04T00:01:00+09:00'],
        ]}
        self.assertEqual(self.run_cases(cases)['clock'], [
            '03:52', '내일 03:52', '10.05 04:57', '10.01 04:57', '9.07 04:57',
            '내일 00:05', '00:05',
        ])

    def test_fmt_dur(self):
        cases = {'dur': [59, 60, 70, 1439, 1440, 1560]}
        self.assertEqual(
            self.run_cases(cases)['dur'],
            ['59분', '1시간', '1시간 10분', '23시간 59분', '1일', '1일 2시간'],
        )

    def test_fmt_en(self):
        stamp = '2026-10-03T01:00:00+09:00'
        cases = {
            'clock': [
                ['2026-10-03T03:52:00+09:00', stamp],
                ['2026-10-04T03:52:00+09:00', stamp],
                ['2026-10-05T04:57:00+09:00', stamp],
                ['2026-09-07T04:57:00+09:00', stamp],
            ],
            'dur': [59, 60, 70, 1439, 1440, 1560],
        }
        fmt = self.run_cases(cases, extra={'lang': 'en'})
        self.assertEqual(fmt['clock'], ['03:52', 'Tomorrow 03:52', '10/05 04:57', '9/07 04:57'])
        self.assertEqual(fmt['dur'], ['59m', '1h', '1h 10m', '23h 59m', '1d', '1d 2h'])


class TemplateDomStateTest(unittest.TestCase):
    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-dom-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def render_dom(self, items, extra=None, now=FIXED_NOW, view=FIXED_NOW, flow_width=None):
        data = {'title': 'T', 'items': items}
        if extra:
            data.update(extra)
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out, env_extra={'DEADHD_NOW': now})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return run_linkify_harness(f.read(), fixed_now=view, flow_width=flow_width)

    def find(self, result, cls):
        found = []
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if cls in (node.get('cls') or '').split():
                    found.append(node)
        return found

    def by_id(self, result, iid):
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if (node.get('data') or {}).get('id') == iid:
                    return node
        self.fail('그래프 노드를 찾지 못했다: ' + iid)

    def when_text(self, result, iid):
        for kid in self.by_id(result, iid).get('kids', ()):
            if 'when' in (kid.get('cls') or '').split():
                return kid['cls'], kid['text']
        return None

    def test_eta_line_same_day_and_next_day(self):
        same = self.find(self.render_dom([mini_item('a', 'now', estimate=30)]), 'eta')
        self.assertEqual([n['cls'] for n in same], ['eta'])
        self.assertEqual([n['text'] for n in same], ['완료 예상 10:30'])

        nxt = self.find(self.render_dom([mini_item('a', 'now', estimate=1080)]), 'eta')
        self.assertEqual([n['text'] for n in nxt], ['완료 예상 내일 04:00'])

    def test_eta_past_gets_class_and_suffix(self):
        result = self.render_dom(
            [mini_item('a', 'now', estimate=30)], view='2026-10-03T11:00:00+09:00'
        )
        eta = self.find(result, 'eta')
        self.assertEqual([n['cls'] for n in eta], ['eta past'])
        self.assertEqual([n['text'] for n in eta], ['완료 예상 10:30 (지남)'])

    def test_eta_absent_without_estimate(self):
        self.assertEqual(self.find(self.render_dom([mini_item('a', 'done')]), 'eta'), [])

    def test_tally_calls_the_remaining_steps_남음(self):
        result = self.render_dom([mini_item('a', 'done'), mini_item('b', 'left'), mini_item('c', 'side')])
        tally = result['nodes']['tally']
        self.assertEqual(
            [(k['text'], [d.get('cls') for d in k['kids'] if d['t'] == 'I']) for k in tally['kids']],
            [('완료 1', ['done']), ('병행 1', ['side']), ('남음 1', ['left'])],
        )

    def test_node_when_texts(self):
        items = [
            mini_item('a', 'done', startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T10:30:00+09:00'),
            mini_item('b', 'now', startedAt='2026-10-03T09:30:00+09:00', estimate=30),
            mini_item('c', 'left', estimate=45),
            mini_item('d', 'side', estimate=90),
            mini_item('e', 'left'),
        ]
        result = self.render_dom(items)
        self.assertEqual(self.when_text(result, 'a'), ('when', '1시간 30분'))
        self.assertEqual(self.when_text(result, 'b'), ('when when-now', '~10:30'))
        self.assertEqual(self.when_text(result, 'c'), ('when', '~45분'))
        self.assertEqual(self.when_text(result, 'd'), ('when', '~1시간 30분'))
        self.assertIsNone(self.when_text(result, 'e'))

    def test_now_card_etime_rows(self):
        result = self.render_dom(
            [mini_item('a', 'now', startedAt='2026-10-03T09:00:00+09:00', estimate=30)]
        )
        etime = self.find(result, 'etime')
        self.assertEqual(len(etime), 1)
        rows = [k for k in etime[0]['kids'] if 'etime-row' in (k.get('cls') or '').split()]
        self.assertEqual(len(rows), 2)
        self.assertEqual([s['text'] for s in rows[0]['kids']], ['시작 09:00', '완료 예상 10:30'])
        self.assertEqual(rows[1]['kids'][0]['text'], '경과 1시간')

    def test_now_card_etime_clamps_future_start(self):
        result = self.render_dom(
            [mini_item('a', 'now', startedAt='2026-10-03T11:00:00+09:00', estimate=30)]
        )
        rows = [k for k in self.find(result, 'etime')[0]['kids'] if 'etime-row' in (k.get('cls') or '').split()]
        self.assertEqual(rows[1]['kids'][0]['text'], '경과 0분')

    def test_past_node_when_gets_suffix_and_class(self):
        result = self.render_dom(
            [mini_item('a', 'now', startedAt='2026-10-03T09:00:00+09:00', estimate=30)],
            view='2026-10-03T11:00:00+09:00'
        )
        cls, text = self.when_text(result, 'a')
        self.assertEqual(text, '~10:30 (지남)')
        self.assertIn('when-past', cls.split())
        self.assertIn('when-now', cls.split())

    def test_lane_band_height_follows_time_rows(self):
        with_time = [
            mini_item('a', 'done', lane=0, startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T10:00:00+09:00'),
            mini_item('b', 'left', lane=1, estimate=30),
        ]
        bands = self.find(self.render_dom(with_time, {'lanes': ['L1', 'L2']}), 'lane-band')
        self.assertEqual([b['style']['height'] for b in bands], ['190px', '190px'])

        without_time = [mini_item('a', 'done', lane=0), mini_item('b', 'left', lane=1)]
        bands = self.find(self.render_dom(without_time, {'lanes': ['L1', 'L2']}), 'lane-band')
        self.assertEqual([b['style']['height'] for b in bands], ['156px', '156px'])

        no_label_time = [
            mini_item('a', 'done', startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T10:00:00+09:00'),
            mini_item('b', 'left', estimate=30),
        ]
        bands = self.find(self.render_dom(no_label_time), 'lane-band')
        self.assertEqual([b['style']['height'] for b in bands], ['176px'])

        no_label = [mini_item('a', 'done'), mini_item('b', 'left')]
        bands = self.find(self.render_dom(no_label), 'lane-band')
        self.assertEqual([b['style']['height'] for b in bands], ['142px'])

    def test_lane_band_state_classes(self):
        items = [
            mini_item('a', 'now', lane=0),
            mini_item('b', 'done', lane=1),
            mini_item('c', 'left', lane=2),
            mini_item('d', 'done', lane=3),
            mini_item('e', 'blocked', lane=3),
        ]
        result = self.render_dom(items, {'lanes': ['L1', 'L2', 'L3', 'L4']})
        classes = [(b.get('cls') or '').split() for b in self.find(result, 'lane-band')]
        self.assertEqual(len(classes), 4)
        self.assertIn('live', classes[0])
        self.assertIn('done', classes[1])
        self.assertEqual([c for c in classes[2] if c != 'lane-band'], [])
        self.assertIn('blocked', classes[3])

    def test_lane_label_pushes_nodes_down(self):
        item = [mini_item('a', 'left', lane=0)]
        labeled = self.by_id(self.render_dom(item, {'lanes': ['L1']}), 'a')['style']['top']
        plain = self.by_id(self.render_dom(item), 'a')['style']['top']
        self.assertEqual(labeled, '76px')
        self.assertEqual(plain, '62px')
        self.assertEqual(int(labeled[:-2]) - int(plain[:-2]), 14)

    def test_edges_keep_lane_auto_connections(self):
        items = [
            mini_item('a', 'done', lane=0),
            mini_item('b', 'left', lane=0),
            mini_item('c', 'left', lane=0),
            mini_item('d', 'left', lane=1),
        ]
        result = self.render_dom(items, {'lanes': ['L1', 'L2'], 'edges': [['a', 'd']]})
        self.assertEqual(len(self.find(result, 'edge')), 3)

    def test_edges_duplicate_auto_pair_drawn_once(self):
        items = [
            mini_item('a', 'done', lane=0),
            mini_item('b', 'left', lane=0),
            mini_item('c', 'left', lane=0),
        ]
        result = self.render_dom(items, {'edges': [['a', 'b']]})
        self.assertEqual(len(self.find(result, 'edge')), 2)

    def test_edges_draw_without_flow_decoration(self):
        items = [
            mini_item('a', 'done', lane=0),
            mini_item('b', 'done', lane=0),
            mini_item('c', 'now', lane=0),
            mini_item('d', 'left', lane=0),
        ]
        extra = {'edges': [['a', 'b'], ['b', 'c'], ['c', 'd']]}
        result = self.render_dom(items, extra)
        self.assertEqual(len(self.find(result, 'edge')), 3)
        self.assertEqual(len(self.find(result, 'edge-flow')), 0)

    def test_single_lane_gets_band_without_label(self):
        result = self.render_dom([mini_item('a', 'done'), mini_item('b', 'now')])
        bands = self.find(result, 'lane-band')
        self.assertEqual([(b.get('cls') or '').split() for b in bands], [['lane-band', 'live']])
        self.assertEqual(self.find(result, 'lane-label'), [])

    def test_unnamed_lane_band_has_no_label(self):
        items = [mini_item('a', 'done', lane=0), mini_item('b', 'left', lane=1)]
        result = self.render_dom(items, {'lanes': ['L1']})
        self.assertEqual(len(self.find(result, 'lane-band')), 2)
        self.assertEqual([n['text'] for n in self.find(result, 'lane-label')], ['L1'])

    def test_object_lanes_and_string_lane_place_items(self):
        items = [mini_item('a', 'done', lane='msa'), mini_item('b', 'left', lane='mfe')]
        lanes = [{'id': 'msa', 'label': 'msa 서버·콘솔'}, {'id': 'mfe', 'label': 'mfe fo-chat'}]
        result = self.render_dom(items, {'lanes': lanes})
        labels = [n['text'] for n in self.find(result, 'lane-label')]
        self.assertEqual(labels, ['msa 서버·콘솔', 'mfe fo-chat'])
        self.assertEqual([self.by_id(result, i)['style']['top'] for i in ('a', 'b')],
                         ['76px', '240px'])

    def test_edge_between_waiting_steps_is_left(self):
        items = [mini_item('a', 'now'), mini_item('b', 'left'), mini_item('c', 'left')]
        result = self.render_dom(items, {'edges': [['a', 'b'], ['b', 'c']]})
        classes = [(e.get('cls') or '').split() for e in self.find(result, 'edge')]
        self.assertEqual(classes, [['edge', 'left'], ['edge', 'left']])

    def test_edge_across_two_columns_turns_at_gap_before_destination(self):
        items = [mini_item('a', 'done', lane=0, col=3), mini_item('b', 'left', lane=1, col=5)]
        result = self.render_dom(items, {'edges': [['a', 'b']]})
        edges = self.find(result, 'edge')
        self.assertEqual(len(edges), 1)
        d = edges[0]['attrs']['d']
        self.assertRegex(d, r'^M[\d.]+ [\d.]+ L[\d.]+ [\d.]+ C')
        ctrl = re.search(r'C([\d.]+) [\d.]+, ([\d.]+)', d)
        self.assertIsNotNone(ctrl)
        self.assertEqual(ctrl.group(1), ctrl.group(2))
        dest_x = 75 + 5 * 150
        self.assertAlmostEqual(float(ctrl.group(1)), dest_x - 75, delta=1)

    def test_edge_across_two_columns_with_middle_node_keeps_s_curve(self):
        items = [
            mini_item('a', 'done', lane=0, col=3),
            mini_item('c', 'left', lane=0, col=4),
            mini_item('b', 'left', lane=1, col=5),
        ]
        result = self.render_dom(items, {'edges': [['a', 'b']]})
        curved = [e for e in self.find(result, 'edge') if 'C' in e['attrs']['d']]
        self.assertEqual(len(curved), 1)
        self.assertNotIn('L', curved[0]['attrs']['d'])

    def test_edge_across_one_column_keeps_s_curve(self):
        items = [mini_item('a', 'done', lane=0, col=3), mini_item('b', 'left', lane=1, col=4)]
        result = self.render_dom(items, {'edges': [['a', 'b']]})
        edges = self.find(result, 'edge')
        self.assertEqual(len(edges), 1)
        self.assertIn('C', edges[0]['attrs']['d'])
        self.assertNotIn('L', edges[0]['attrs']['d'])

    def test_same_lane_edge_stays_straight(self):
        items = [mini_item('a', 'done', lane=0, col=3), mini_item('b', 'left', lane=0, col=4)]
        result = self.render_dom(items)
        edges = self.find(result, 'edge')
        self.assertEqual(len(edges), 1)
        self.assertIn('L', edges[0]['attrs']['d'])
        self.assertNotIn('C', edges[0]['attrs']['d'])

    def test_column_width_falls_back_without_layout(self):
        result = self.render_dom([mini_item('a', 'now'), mini_item('b', 'left')])
        self.assertEqual(self.by_id(result, 'a')['style']['width'], '134px')

    def test_column_width_fits_flow_card(self):
        seven = [mini_item(c, 'left') for c in 'abcdefg']
        cases = [
            (1006, [mini_item('a', 'now'), mini_item('b', 'left')], '134px'),
            (1006, seven, '123px'),
            (600, seven, '102px'),
        ]
        for width, items, expected in cases:
            with self.subTest(width=width, cols=len(items)):
                result = self.render_dom(items, flow_width=width)
                self.assertEqual(self.by_id(result, 'a')['style']['width'], expected)

    def test_now_node_has_no_orbit_decoration(self):
        result = self.render_dom([mini_item('a', 'now')])
        fnode = self.by_id(result, 'a')
        circle = next(k for k in fnode['kids'] if 'node' in (k.get('cls') or '').split())
        self.assertEqual(
            [k.get('cls') for k in circle.get('kids', []) if 'orbit' in (k.get('cls') or '').split()],
            [],
        )

    def test_english_labels(self):
        result = self.render_dom([mini_item('a', 'done')], extra={'lang': 'en'})
        self.assertEqual(result['nodes']['eyebrowText']['text'], 'All steps done')
        self.assertEqual(result['nodes']['countLabel']['text'], 'done')
        self.assertEqual([s['text'] for s in result['nodes']['tally']['kids']], ['Done 1'])
        self.assertIn('✓Completed', [n['text'] for n in self.find(result, 'done')])

    def test_english_eta_overdue(self):
        result = self.render_dom(
            [mini_item('a', 'now', estimate=30)], extra={'lang': 'en'}, view='2026-10-03T11:00:00+09:00'
        )
        self.assertEqual([n['text'] for n in self.find(result, 'eta')], ['ETA 10:30 (overdue)'])

    def test_change_with_only_text_is_drawn(self):
        note = '15:40 사용자 결정: 폴러 주기를 60초에서 10분으로 바꿈'
        result = self.render_dom([mini_item('a', 'done')], {'changes': [{'text': note}]})
        texts = [n['text'] for tree in result['nodes'].values() for n in iter_nodes(tree)]
        self.assertIn(note, texts)


DEMOS = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'docs', 'demos')
LANE_OBJECTS = [{'id': 'msa', 'label': 'msa 서버·콘솔'}, {'id': 'mfe', 'label': 'mfe fo-chat'}]


class LaneShapeTest(unittest.TestCase):
    """lanes 의 두 형식과 item 의 lane·col 검증, 템플릿이 읽는 형식으로의 정규화를 본다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-lane-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.count = 0

    def render(self, data):
        self.count += 1
        path = os.path.join(self.tmp, 'data%d.json' % self.count)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out%d.html' % self.count)
        return path, out, run_render(path, out)

    def payload(self, data):
        path, out, r = self.render(data)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return parse_block(data_block(f.read()))

    def rejected(self, data, needle):
        path, out, r = self.render(data)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(needle, r.stderr)
        self.assertFalse(os.path.exists(out))

    def lane_data(self, lanes, items):
        return {'title': 'T', 'lanes': lanes, 'items': items}

    def test_object_lanes_and_string_lane_are_normalized(self):
        items = [mini_item('a', 'now', lane='msa'), mini_item('b', 'left', lane='mfe')]
        data = self.lane_data(LANE_OBJECTS, items)
        path, out, r = self.render(data)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), data, '입력 파일이 바뀌었다')
        with open(out, encoding='utf-8') as f:
            parsed = parse_block(data_block(f.read()))
        self.assertEqual(parsed['lanes'], ['msa 서버·콘솔', 'mfe fo-chat'])
        self.assertEqual([it['lane'] for it in parsed['items']], [0, 1])

    def test_lane_object_without_id_matches_label(self):
        lanes = [{'label': '서버'}, {'id': 'web', 'label': '웹'}]
        items = [mini_item('a', 'done', lane='서버'), mini_item('b', 'left', lane='web')]
        parsed = self.payload(self.lane_data(lanes, items))
        self.assertEqual(parsed['lanes'], ['서버', '웹'])
        self.assertEqual([it['lane'] for it in parsed['items']], [0, 1])

    def test_string_lanes_and_integer_lane_are_kept(self):
        items = [mini_item('a', 'done', lane='병행', col=2), mini_item('b', 'left', lane=0)]
        parsed = self.payload(self.lane_data(['본선', '병행'], items))
        self.assertEqual(parsed['lanes'], ['본선', '병행'])
        self.assertEqual([it['lane'] for it in parsed['items']], [1, 0])
        self.assertEqual(parsed['items'][0]['col'], 2)

    def test_integer_lane_without_lanes_is_kept(self):
        parsed = self.payload({'title': 'T', 'items': [mini_item('a', 'done', lane=3)]})
        self.assertEqual(parsed['items'][0]['lane'], 3)
        self.assertNotIn('lanes', parsed)

    def test_lanes_shape_is_validated(self):
        cases = (
            ('not a list', 5, 'lanes 가 배열이 아니다'),
            ('bool element', [True], 'lanes[0] 가 문자열·숫자·객체가 아니다'),
            ('array element', [[1]], 'lanes[0] 가 문자열·숫자·객체가 아니다'),
            ('object without label', [{'id': 'a'}], 'lanes[0].label 이 문자열이 아니다'),
            ('object with empty id', [{'label': 'a', 'id': ''}], 'lanes[0].id 가 비어 있지 않은 문자열이 아니다'),
            ('duplicate id', [{'label': 'a', 'id': 'x'}, {'label': 'b', 'id': 'x'}],
             'lanes 의 id 가 중복된다'),
        )
        for name, lanes, needle in cases:
            with self.subTest(case=name):
                self.rejected(self.lane_data(lanes, [mini_item('a', 'done')]), needle)

    def test_string_and_null_lanes_are_normalized(self):
        parsed = self.payload(self.lane_data(['x', None], [mini_item('a', 'done')]))
        self.assertEqual(parsed['lanes'], ['x', ''])

    def test_number_lanes_become_names(self):
        parsed = self.payload(self.lane_data(['x', 2, 1.0], [mini_item('a', 'done')]))
        self.assertEqual(parsed['lanes'], ['x', '2', '1'])

    def test_item_lane_is_validated(self):
        cases = (
            ('negative', -1, '0 이상의 정수가 아니다'),
            ('fraction', 0.5, '0 이상의 정수가 아니다'),
            ('bool', True, '0 이상의 정수가 아니다'),
            ('unknown name', '없음', '없는 레인을 가리킨다'),
            ('unknown id', 'nope', '없는 레인을 가리킨다'),
            ('numeric string without a matching name', '1', '없는 레인을 가리킨다'),
        )
        for name, lane, needle in cases:
            with self.subTest(case=name):
                self.rejected(self.lane_data(['본선', '병행'], [mini_item('a', 'done', lane=lane)]), needle)

    def test_integer_valued_float_lane_becomes_index(self):
        parsed = self.payload(self.lane_data(['본선', '병행'], [mini_item('a', 'done', lane=1.0)]))
        self.assertIsInstance(parsed['items'][0]['lane'], int)
        self.assertEqual(parsed['items'][0]['lane'], 1)

    def test_string_lane_matches_id_before_name(self):
        lanes = [{'id': 'a', 'label': 'b'}, {'id': 'b', 'label': 'a'}]
        parsed = self.payload(self.lane_data(lanes, [mini_item('a', 'done', lane='a')]))
        self.assertEqual(parsed['items'][0]['lane'], 0)

    def test_duplicate_lane_names_take_the_first(self):
        parsed = self.payload(self.lane_data(['x', 'x'], [mini_item('a', 'done', lane='x')]))
        self.assertEqual(parsed['items'][0]['lane'], 0)

    def test_integer_lane_beyond_lanes_still_renders(self):
        payload = self.payload(self.lane_data(['본선'], [mini_item('a', 'done', lane=2)]))
        self.assertEqual(payload['lanes'], ['본선'])
        self.assertEqual(payload['items'][0]['lane'], 2)

    def test_string_lane_without_lanes_is_rejected(self):
        self.rejected({'title': 'T', 'items': [mini_item('a', 'done', lane='본선')]},
                      'lane 이 문자열인데 lanes 가 없다')

    def test_item_col_is_validated(self):
        for name, col in (('negative', -1), ('fraction', 1.5), ('bool', True),
                          ('string', 'a'), ('empty string', '')):
            with self.subTest(case=name):
                self.rejected(self.lane_data(['본선'], [mini_item('a', 'done', col=col)]),
                              'col 이 0 이상의 정수가 아니다')

    def test_integer_valued_float_and_digit_string_col_become_int(self):
        items = [mini_item('a', 'done', col=2.0), mini_item('b', 'left', col='2')]
        parsed = self.payload(self.lane_data(['본선'], items))
        for it, expected in zip(parsed['items'], (2, 2)):
            self.assertIsInstance(it['col'], int)
            self.assertEqual(it['col'], expected)

    def test_demo_data_still_renders(self):
        for directory in (DEMOS, os.path.join(DEMOS, 'en')):
            self.assertTrue(sorted(pathlib.Path(directory).glob('*.json')), directory)
        paths = sorted(pathlib.Path(DEMOS).glob('*.json')) + sorted(pathlib.Path(DEMOS, 'en').glob('*.json'))
        paths.append(pathlib.Path(EXAMPLE))
        for i, path in enumerate(paths):
            with self.subTest(data=str(path)):
                r = run_render(str(path), os.path.join(self.tmp, 'demo%d.html' % i))
                self.assertEqual(r.returncode, 0, r.stderr)


class ItemAskTest(unittest.TestCase):
    """막힘 항목의 `ask` 가 문자열일 때만 통과하고, 다른 상태의 ask 는 막지 않는지 본다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-ask-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.count = 0

    def render(self, items):
        self.count += 1
        path = os.path.join(self.tmp, 'data%d.json' % self.count)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'title': 'T', 'items': items}, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out%d.html' % self.count)
        return out, run_render(path, out)

    def test_non_string_ask_is_rejected(self):
        for value in (5, ['a'], {'text': 'a'}, True):
            with self.subTest(ask=value):
                out, r = self.render([mini_item('a', 'blocked', ask=value)])
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn('items[0].ask 가 문자열이 아니다', r.stderr)
                self.assertFalse(os.path.exists(out))

    def test_string_ask_passes_on_any_state(self):
        for state in ('blocked', 'now', 'left'):
            with self.subTest(state=state):
                out, r = self.render([mini_item('a', state, ask='확인해 주세요')])
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_empty_ask_passes(self):
        out, r = self.render([mini_item('a', 'blocked', ask='')])
        self.assertEqual(r.returncode, 0, r.stderr)


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write_data(self, data, name='data.json'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        return path

    def out(self, name='out.html'):
        return os.path.join(self.tmp, name)

    def test_example_renders_without_placeholders(self):
        out = self.out()
        r = run_render(EXAMPLE, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'rendered: ' + out)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertNotIn('__PROGRESS_DATA__', html)
        self.assertNotIn('__PROGRESS_TITLE__', html)
        self.assertNotIn('__THEME_CSS__', html)
        self.assertIn('SHOP-128 진행 상황', html)

    def test_input_data_file_is_left_untouched(self):
        path = self.write_data(load_example())
        with open(path, 'rb') as f:
            before = f.read()
        r = run_render(path, self.out())
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_render_leaves_no_bytecode_in_skill_dir(self):
        skill = os.path.join(self.tmp, 'skill')
        os.mkdir(skill)
        for name in ('render.py', 'state.py', 'config.py', 'hub.py', 'serve.py',
                     'template.html', 'hub.html', 'themes.css'):
            shutil.copy(os.path.join(HERE, name), skill)
        env = dict(os.environ)
        env.pop('PYTHONDONTWRITEBYTECODE', None)
        for key in ('CLAUDE_CODE_SESSION_ID', 'DEADHD_STATE_DIR', 'DEADHD_HISTORY'):
            env.pop(key, None)
        env['DEADHD_CONFIG'] = MISSING_CONFIG
        env['DEADHD_HUB'] = os.path.join(self.tmp, 'hub.html')
        r = subprocess.run([sys.executable, os.path.join(skill, 'render.py'), EXAMPLE, self.out()],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(skill, '__pycache__')))

    def test_render_survives_a_missing_hub_module(self):
        skill = os.path.join(self.tmp, 'skill-no-hub')
        os.mkdir(skill)
        for name in ('render.py', 'state.py', 'config.py', 'serve.py',
                     'template.html', 'hub.html', 'themes.css'):
            shutil.copy(os.path.join(HERE, name), skill)
        env = dict(os.environ)
        for key in ('CLAUDE_CODE_SESSION_ID', 'DEADHD_STATE_DIR', 'DEADHD_HISTORY'):
            env.pop(key, None)
        env['DEADHD_CONFIG'] = MISSING_CONFIG
        hub = os.path.join(self.tmp, 'hub.html')
        env['DEADHD_HUB'] = hub
        out = self.out()
        r = subprocess.run([sys.executable, os.path.join(skill, 'render.py'), EXAMPLE, out],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertIn('SHOP-128 진행 상황', html)
        self.assertNotIn('hubHref', parse_block(data_block(html)))
        self.assertFalse(os.path.exists(hub))

    def test_page_refreshes_by_script_not_meta_reload(self):
        # 문서 재로드는 펼침·스크롤·포커스를 되돌리고 aria-live 를 무력화한다. 갱신은 스크립트가 데이터만 받아 한다.
        out = self.out()
        self.assertEqual(run_render(EXAMPLE, out).returncode, 0)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertNotIn('http-equiv="refresh"', html)
        self.assertIn('const REFRESH_MS = 15000;', script_block(html))

    def test_star_button_links_to_repo(self):
        out = self.out()
        self.assertEqual(run_render(EXAMPLE, out).returncode, 0)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertIn('class="star-btn" href="https://github.com/lcalmsky/deadhd" target="_blank" rel="noopener"', html)

    def test_existing_title_is_preserved(self):
        out = self.out()
        with open(out, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html><head><title>[vault2] 나만의 제목 · 진행 상황</title></head></html>')
        r = run_render(EXAMPLE, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertIn('<title>[vault2] 나만의 제목 · 진행 상황</title>', html)
        self.assertNotIn('SHOP-128 진행 상황', html)

    def test_script_end_tag_in_data_does_not_close_early(self):
        data = load_example()
        data['items'][0]['body'] = '본문 </script><script>window.__x=1</script> 끝'
        data['footer'] = '<!-- 주석 -->'
        out = self.out()
        path = self.write_data(data)
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        block = data_block(html)
        self.assertNotIn('</script>', block)
        self.assertIn('<\\/script>', block)
        parsed = parse_block(block)
        self.assertIn('</script>', parsed['items'][0]['body'])
        self.assertIn('<!-- 주석 -->', parsed['footer'])
        self.assertEqual(html.count('<script id="progress-data"'), 1)

    def test_now_twice_is_rejected(self):
        data = load_example()
        data['items'][3]['state'] = 'now'
        data['items'][4]['state'] = 'now'
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('now', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_unknown_edge_id_is_rejected(self):
        data = load_example()
        data['edges'] = data['edges'] + [['s2v', 'nope']]
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_bad_state_is_rejected(self):
        data = load_example()
        data['items'][0]['state'] = 'finished'
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('finished', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_non_string_goal_is_rejected(self):
        data = load_example()
        data['goal'] = 1
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('goal', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_duplicate_id_and_empty_items_are_rejected(self):
        data = load_example()
        data['items'][1]['id'] = data['items'][0]['id']
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('중복', r.stderr)

        empty = load_example()
        empty['items'] = []
        r = run_render(self.write_data(empty, 'empty.json'), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('items', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_failed_render_leaves_existing_out_untouched(self):
        out = self.out()
        self.assertEqual(run_render(EXAMPLE, out).returncode, 0)
        with open(out, encoding='utf-8') as f:
            before = f.read()
        broken = load_example()
        broken['items'][0]['state'] = 'nope'
        r = run_render(self.write_data(broken), out)
        self.assertEqual(r.returncode, 1)
        with open(out, encoding='utf-8') as f:
            self.assertEqual(f.read(), before)

    def test_links_and_meta_object_carry_into_page(self):
        data = load_example()
        data['links'] = {'SHOP-999': 'https://example.atlassian.net/browse/SHOP-999'}
        data['meta'] = ['webhook-retry-20261001', {'text': 'staging', 'href': 'https://example.com/deploy/1'}]
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            parsed = parse_block(data_block(f.read()))
        self.assertEqual(parsed['links'], {'SHOP-999': 'https://example.atlassian.net/browse/SHOP-999'})
        self.assertEqual(parsed['meta'][1], {'text': 'staging', 'href': 'https://example.com/deploy/1'})

    def test_links_value_must_be_http_url(self):
        data = load_example()
        data['links'] = {'SHOP-130': 'javascript:alert(1)'}
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('links[SHOP-130]', r.stderr)
        self.assertIn('http(s)', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_links_must_be_object(self):
        data = load_example()
        data['links'] = ['https://example.com']
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('links', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_links_key_must_not_be_empty(self):
        data = load_example()
        data['links'] = {'': 'https://example.com'}
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('links', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_hrefs_must_be_http_urls(self):
        def bad_key_href(d):
            d['keyHref'] = 'javascript:alert(1)'

        def bad_meta_href(d):
            d['meta'] = [{'text': 'staging', 'href': 'ftp://example.com/deploy'}]

        def bad_evidence_href(d):
            d['items'][1]['evidence'][0]['href'] = 'mailto:ops@example.com'

        def bad_substep_href(d):
            d['items'][3]['substeps'][0]['href'] = 'file:///etc/passwd'

        def bad_changes_evidence_href(d):
            d['changes'][0]['evidence'] = [{'text': '측정 대시보드', 'href': 'javascript:alert(1)'}]

        cases = (
            ('keyHref', bad_key_href, 'keyHref'),
            ('meta[0].href', bad_meta_href, 'meta[0].href'),
            ('items[1].evidence[0].href', bad_evidence_href, 'items[1].evidence[0].href'),
            ('items[3].substeps[0].href', bad_substep_href, 'items[3].substeps[0].href'),
            ('changes[0].evidence[0].href', bad_changes_evidence_href, 'changes[0].evidence[0].href'),
        )
        for name, mutate, where in cases:
            with self.subTest(case=name):
                data = load_example()
                mutate(data)
                out = self.out()
                r = run_render(self.write_data(data), out)
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn(where, r.stderr)
                self.assertFalse(os.path.exists(out))

    def test_meta_entry_must_be_string_or_text_object(self):
        data = load_example()
        data['meta'] = ['ok', 3]
        out = self.out()
        r = run_render(self.write_data(data), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('meta[1]', r.stderr)
        self.assertFalse(os.path.exists(out))

        data = load_example()
        data['meta'] = [{'href': 'https://example.com/deploy'}]
        r = run_render(self.write_data(data, 'meta2.json'), out)
        self.assertEqual(r.returncode, 1)
        self.assertIn('meta[0].text', r.stderr)

    def test_template_defines_source_icons(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            tpl = f.read()
        for name in ('i-run', 'i-chat', 'i-doc', 'i-link', 'i-chart'):
            with self.subTest(icon=name):
                self.assertIn('<symbol id="%s"' % name, tpl)

    def test_template_has_single_data_slot(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            tpl = f.read()
        self.assertEqual(tpl.count('__PROGRESS_DATA__'), 1)
        self.assertEqual(tpl.count('__PROGRESS_TITLE__'), 1)
        self.assertEqual(tpl.count('__THEME_CSS__'), 1)


class RenderThemeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-theme-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, 'config.json')

    def save_theme(self, value):
        with open(self.config, 'w', encoding='utf-8') as f:
            json.dump({'theme': value}, f)

    def render(self, theme=None, config_path=None):
        out = os.path.join(self.tmp, 'out.html')
        return run_render(EXAMPLE, out, theme=theme, config_path=config_path), out

    def rendered_tag(self, out):
        with open(out, encoding='utf-8') as f:
            return html_tag(f.read())

    def test_theme_dark_sets_html_attribute(self):
        r, out = self.render(theme='dark')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="dark">')

    def test_theme_light_sets_html_attribute(self):
        r, out = self.render(theme='light')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="light">')

    def test_theme_system_leaves_html_untouched(self):
        r, out = self.render(theme='system')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko">')

    def test_saved_theme_applies_without_flag(self):
        self.save_theme('dark')
        r, out = self.render(config_path=self.config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="dark">')

    def test_flag_beats_saved_theme(self):
        self.save_theme('light')
        r, out = self.render(theme='dark', config_path=self.config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="dark">')

    def test_saved_system_leaves_html_untouched(self):
        self.save_theme('system')
        r, out = self.render(config_path=self.config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko">')

    def test_invalid_theme_flag_exits_1(self):
        r, out = self.render(theme='nope')
        self.assertEqual(r.returncode, 1)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_theme_ink_sets_html_attribute(self):
        r, out = self.render(theme='ink')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="ink">')

    def test_extra_themes_set_html_attribute(self):
        for theme in EXTRA_THEMES:
            with self.subTest(theme=theme):
                r, out = self.render(theme=theme)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.rendered_tag(out), '<html lang="ko" data-theme="%s">' % theme)


class RenderFontTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-font-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, 'config.json')
        self.out = os.path.join(self.tmp, 'out.html')

    def save_font(self, value):
        with open(self.config, 'w', encoding='utf-8') as f:
            json.dump({'font': value}, f)

    def run_render(self, argv, config_path=None):
        env = dict(os.environ)
        env['DEADHD_CONFIG'] = config_path if config_path is not None else MISSING_CONFIG
        for key in ('XDG_CONFIG_HOME', 'CLAUDE_CODE_SESSION_ID', 'DEADHD_STATE_DIR', 'DEADHD_HISTORY'):
            env.pop(key, None)
        env['DEADHD_HUB'] = TEST_HUB
        return subprocess.run([sys.executable, RENDER, *argv], capture_output=True, text=True, env=env)

    def render(self, *flags, config_path=None):
        return self.run_render([*flags, EXAMPLE, self.out], config_path=config_path)

    def rendered_tag(self):
        with open(self.out, encoding='utf-8') as f:
            return html_tag(f.read())

    def test_font_flag_sets_html_attribute(self):
        r = self.render('--font', 'do-hyeon')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(), '<html lang="ko" data-font="do-hyeon">')

    def test_theme_and_font_flags_in_either_order(self):
        orders = (
            ('--theme', 'dark', '--font', 'pretendard'),
            ('--font', 'pretendard', '--theme', 'dark'),
        )
        for flags in orders:
            with self.subTest(flags=flags):
                r = self.render(*flags)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.rendered_tag(), '<html lang="ko" data-theme="dark" data-font="pretendard">')

    def test_font_default_leaves_html_untouched(self):
        r = self.render('--font', 'default')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(), '<html lang="ko">')

    def test_invalid_font_flag_exits_1(self):
        r = self.render('--font', 'nope')
        self.assertEqual(r.returncode, 1)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_saved_font_applies_without_flag(self):
        self.save_font('hahmlet')
        r = self.render(config_path=self.config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(), '<html lang="ko" data-font="hahmlet">')

    def test_flag_beats_saved_font(self):
        self.save_font('hahmlet')
        r = self.render('--font', 'do-hyeon', config_path=self.config)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rendered_tag(), '<html lang="ko" data-font="do-hyeon">')

    def test_font_flag_without_value_exits_1(self):
        r = self.run_render(['--font'])
        self.assertEqual(r.returncode, 1)


class LangTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-lang-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def render(self, data, theme=None):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        return run_render(path, out, theme=theme), out

    def read(self, out):
        with open(out, encoding='utf-8') as f:
            return f.read()

    def test_lang_en_switches_html_and_title(self):
        data = load_example()
        data['lang'] = 'en'
        r, out = self.render(data)
        self.assertEqual(r.returncode, 0, r.stderr)
        html = self.read(out)
        self.assertEqual(html_tag(html), '<html lang="en">')
        self.assertIn('<title>SHOP-128 Progress</title>', html)

    def test_lang_en_with_theme_sets_both_attributes(self):
        data = load_example()
        data['lang'] = 'en'
        r, out = self.render(data, theme='dark')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(html_tag(self.read(out)), '<html lang="en" data-theme="dark">')

    def test_bad_lang_exits_1(self):
        for value in ('fr', 7):
            with self.subTest(value=value):
                data = load_example()
                data['lang'] = value
                r, out = self.render(data)
                self.assertEqual(r.returncode, 1)
                self.assertIn('lang', r.stderr)
                self.assertFalse(os.path.exists(out))


class TemplateI18NTest(unittest.TestCase):
    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-i18n-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_ko_en_key_sets_match(self):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'title': 'T', 'items': [mini_item('a', 'done')]}, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            keys = run_linkify_harness(f.read())['probe']['i18nKeys']
        self.assertEqual(keys['ko'], keys['en'])


COMPACT_KEYS = (
    'viewNav', 'viewFull', 'viewStrip', 'viewTimeline', 'viewTile',
    'orientAuto', 'orientAutoTitle', 'orientLand', 'orientPort',
    'remainingTime', 'nowRemaining', 'statesLabel', 'stepListLabel',
)


class CompactViewTest(unittest.TestCase):
    """보기 전환 툴바와 컴팩트 자리가 렌더 결과에 들어가는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-compact-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def render(self):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def test_view_toolbar_and_compact_slot_in_output(self):
        html = self.render()
        self.assertIn('<div class="viewbar" role="toolbar"', html)
        self.assertIn('id="views"', html)
        self.assertIn('<div id="compact" hidden></div>', html)
        for view in ('full', 'a', 'b', 'c'):
            with self.subTest(view=view):
                self.assertIn('data-v="%s"' % view, html)
        for orient in ('auto', 'land', 'port'):
            with self.subTest(orient=orient):
                self.assertIn('data-o="%s"' % orient, html)

    def test_toolbar_sits_between_background_and_main(self):
        html = self.render()
        self.assertLess(html.index('class="stars"'), html.index('class="viewbar"'))
        self.assertLess(html.index('id="compact"'), html.index('<main>'))

    def test_viewbar_sits_in_content_width_with_star_button(self):
        html = self.render()
        viewbar = re.search(r'\.viewbar \{[^}]*\}', html).group(0)
        star = re.search(r'\.star-btn \{[^}]*\}', html).group(0)
        self.assertNotIn('position: fixed', viewbar)
        self.assertNotIn('position: fixed', star)
        self.assertLess(html.index('class="viewbar"'), html.index('class="star-btn"'))
        self.assertLess(html.index('class="star-btn"'), html.index('id="compact"'))
        port = re.search(r'\.viewbar\[data-o="port"\] \{[^}]*\}', html).group(0)
        land = re.search(r'\.viewbar\[data-o="land"\] \{[^}]*\}', html).group(0)
        self.assertIn('max-width: 520px', port)
        self.assertIn('max-width: 1100px', land)


class TemplateCompactTest(unittest.TestCase):
    """템플릿 스크립트가 툴바 문구를 언어에 맞추고 보기 하나를 그리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-compact-dom-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def harness(self, data, cases=None):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return run_linkify_harness(f.read(), cases)

    def compact(self, data, view, oe='port', chip='done'):
        return self.harness(data, {'compact': {'v': view, 'oe': oe, 'chip': chip}})['compact']

    def test_toolbar_labels_follow_language(self):
        cases = {
            'ko': (['원본', '스트립', '타임라인', '타일'], ['자동', '가로', '세로'], '보기'),
            'en': (['Original', 'Strip', 'Timeline', 'Tiles'], ['Auto', 'Landscape', 'Portrait'], 'View'),
        }
        for lang, (views, orients, nav) in cases.items():
            with self.subTest(lang=lang):
                data = {'title': 'T', 'items': [mini_item('a', 'done')]}
                if lang == 'en':
                    data['lang'] = 'en'
                nodes = self.harness(data)['nodes']
                self.assertEqual([nodes[k]['text'] for k in ('v-full', 'v-a', 'v-b', 'v-c')], views)
                self.assertEqual([nodes[k]['text'] for k in ('o-auto', 'o-land', 'o-port')], orients)
                self.assertEqual(nodes['viewbar']['attrs']['aria-label'], nav)

    def test_original_view_is_selected_by_default(self):
        nodes = self.harness({'title': 'T', 'items': [mini_item('a', 'done')]})['nodes']
        self.assertEqual(
            {k: nodes[k]['attrs']['aria-pressed'] for k in ('v-full', 'v-a', 'v-b', 'v-c')},
            {'v-full': 'true', 'v-a': 'false', 'v-b': 'false', 'v-c': 'false'},
        )
        self.assertEqual(nodes['o-auto']['attrs']['aria-pressed'], 'true')

    def test_viewbar_has_no_orientation_in_original_view(self):
        nodes = self.harness({'title': 'T', 'items': [mini_item('a', 'done')]})['nodes']
        self.assertNotIn('o', nodes['viewbar'].get('data', {}))

    def test_each_view_renders_its_layout(self):
        data = {'title': 'T', 'items': [
            mini_item('a', 'done'),
            mini_item('b', 'now', estimate=30),
            mini_item('c', 'left', estimate=15),
            mini_item('d', 'side', estimate=60),
        ]}
        for view, marker in (('a', 'class="ca-strip"'), ('b', 'class="cb-tl"'), ('c', 'class="cc-tiles"')):
            with self.subTest(view=view):
                self.assertIn(marker, self.compact(data, view))

    def test_each_view_draws_status_icons_from_the_sprite(self):
        data = {'title': 'T', 'items': [
            mini_item('a', 'done'),
            mini_item('b', 'now', estimate=30),
            mini_item('c', 'left', estimate=15),
            mini_item('d', 'side', estimate=60),
        ]}
        for view in ('a', 'b', 'c'):
            with self.subTest(view=view):
                drawn = self.compact(data, view)
                self.assertIn('<use href="#st-', drawn)
                self.assertNotIn('class="cx-dot', drawn)

    def test_compact_card_shows_the_ask_of_a_blocked_step(self):
        stuck = {'id': 'a', 'label': 'L', 'state': 'blocked', 'body': '권한이 없다'}
        drawn = self.compact({'title': 'T', 'items': [dict(stuck, ask='권한을 승인해 주세요')]}, 'a')
        self.assertIn('<p class="cx-ask"><b>할 일</b> 권한을 승인해 주세요</p>', drawn)
        self.assertNotIn('cx-ask', self.compact({'title': 'T', 'items': [stuck]}, 'a'))

    def test_compact_view_escapes_data(self):
        data = {'title': 'T', 'items': [{
            'id': 'a', 'label': '<img src=x onerror=alert(1)>', 'state': 'now', 'estimate': 30,
            'title': 'T<b>i</b>', 'body': '</script><b>x</b>',
            'substeps': [{'label': '<i>s</i>', 'state': 'done'}],
            'evidence': [{'text': '<u>e</u>'}],
        }]}
        html = self.compact(data, 'a')
        for raw in ('</script>', '<img', '<b>x<', '<i>s<', '<u>e<', '<b>i<'):
            with self.subTest(raw=raw):
                self.assertNotIn(raw, html)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', html)
        self.assertIn('&lt;/script&gt;&lt;b&gt;x&lt;/b&gt;', html)

    def test_compact_keys_are_translated(self):
        keys = self.harness({'title': 'T', 'items': [mini_item('a', 'done')]})['probe']['i18nKeys']
        self.assertEqual(keys['ko'], keys['en'])
        for key in COMPACT_KEYS:
            with self.subTest(key=key):
                self.assertIn(key, keys['ko'])


class TemplateThemeTest(unittest.TestCase):
    def setUp(self):
        with open(THEMES_CSS, encoding='utf-8') as f:
            self.tpl = f.read()

    def test_extra_theme_blocks_exist_once(self):
        for theme in EXTRA_THEMES:
            selector = ':root[data-theme="%s"]' % theme
            with self.subTest(theme=theme):
                own = [rule for rule in css_rules(self.tpl)
                       if not rule[2] and selector_members(rule[0]) == [selector]]
                shared = [rule for rule in css_rules(self.tpl)
                          if not rule[2] and len(selector_members(rule[0])) > 1
                          and selector in selector_members(rule[0])]
                self.assertEqual(len(own), 1)
                self.assertEqual(len(shared), 1)

    def test_theme_blocks_come_after_the_shared_panel_block(self):
        rules = css_rules(self.tpl)
        shared_at = next(i for i, (selector_list, _, nested) in enumerate(rules)
                         if not nested and ':root[data-theme="dark"]' in selector_members(selector_list))
        for theme in EXTRA_THEMES:
            selector = ':root[data-theme="%s"]' % theme
            own_at = next(i for i, (selector_list, _, nested) in enumerate(rules)
                          if not nested and selector_members(selector_list) == [selector])
            with self.subTest(theme=theme):
                self.assertGreater(own_at, shared_at)

    def test_theme_blocks_carry_the_shared_tokens(self):
        for theme in EXTRA_THEMES:
            tokens = theme_tokens(self.tpl, ':root[data-theme="%s"]' % theme)
            for token in THEME_TOKENS:
                with self.subTest(theme=theme, token=token):
                    self.assertIn(token, tokens)

    def test_css_rules_do_not_hardcode_state_colors(self):
        body = re.sub(r':root[^{]*\{[^}]*\}', '', self.tpl)
        for color in ('#059669', '#f97316', '#dc2626'):
            with self.subTest(color=color):
                self.assertNotIn(color, body)

    def test_rendered_page_carries_variable_block(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-theme-css-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(EXAMPLE, out, theme='dark')
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertIn(':root[data-theme="dark"]', html)
        self.assertIn('--bg: #07080d', html)

    def test_neat_theme_renders_with_its_own_tokens(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-theme-neat-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(EXAMPLE, out, theme='neat')
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        self.assertIn('data-theme="neat"', html)
        self.assertIn(':root[data-theme="neat"]', html)
        self.assertIn('--bg:#f7f7f8', html)
        self.assertIn('--card:#ffffff', html)
        self.assertIn('--now:#50b4ff', html)

    def test_stall_swatch_is_hatched_as_well_as_colored(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            tpl = f.read()
        rule = re.search(r'\.bd-stack i\.stall, \.bd-legend i\.stall \{(.*?)\}', tpl, re.S)
        self.assertIsNotNone(rule, '정체 견본 규칙을 찾지 못했다')
        self.assertIn('repeating-linear-gradient', rule.group(1))
        self.assertIn('var(--bd-stall)', rule.group(1))

    def test_named_theme_decoration_selectors_are_gone(self):
        for path in (TEMPLATE, HUB_TEMPLATE):
            with open(path, encoding='utf-8') as f:
                text = f.read()
            # OS 다크 블록의 `:not([data-theme="..."])` 는 테마 장식이 아니라 제외 조건이다.
            stripped = re.sub(r':not\(\[data-theme="[^"]+"\]\)', '', text)
            with self.subTest(path=os.path.basename(path)):
                for theme in EXTRA_THEMES:
                    self.assertNotIn('[data-theme="%s"]' % theme, stripped)
                self.assertNotIn('text-shadow', text)
        with open(TEMPLATE, encoding='utf-8') as f:
            tpl = f.read()
        self.assertIn('.tally i.done { background: var(--done); }', tpl)
        self.assertIn('dot.className = k;', tpl)
        self.assertNotIn('dot.style.background', tpl)


def srgb_channel(value):
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(color):
    h = color.lstrip('#')
    if len(h) == 3:
        h = ''.join(ch * 2 for ch in h)
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * srgb_channel(r) + 0.7152 * srgb_channel(g) + 0.0722 * srgb_channel(b)


def contrast_ratio(a, b):
    la, lb = relative_luminance(a), relative_luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def block_vars(block):
    return dict(re.findall(r'(--[\w-]+):\s*([^;]+);', block))


def merge_tokens(*layers):
    merged = {}
    for layer in layers:
        merged.update(layer)
    return merged


def css_rules(text):
    """CSS 를 (선택자 목록, 본문, @media·@supports 안쪽 여부) 로 나눈다."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    rules, stack, start = [], [], 0
    for m in re.finditer(r'[{}]', text):
        chunk, start = text[start:m.start()], m.end()
        if m.group() == '{':
            stack.append(chunk.strip())
            continue
        selector = stack.pop() if stack else ''
        if selector:
            rules.append((selector, chunk, bool(stack)))
    return rules


def selector_members(selector_list):
    return [s.strip() for s in selector_list.split(',')]


def theme_tokens(css, selector):
    """그 테마에 실제로 적용되는 토큰: 항상 걸리는 :root 규칙과 선택자 목록에 테마가 든 규칙을 합친다."""
    merged = {}
    for selector_list, body, nested in css_rules(css):
        if nested or selector_list.startswith('@'):
            continue
        members = selector_members(selector_list)
        if selector in members or ':root' in members:
            merged.update(block_vars(body))
    return merged


def css_rules_in_context(text):
    """CSS 를 (선택자, 본문, 감싼 @규칙 목록) 순서대로 나눈다."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    rules, stack, start = [], [], 0
    for m in re.finditer(r'[{}]', text):
        chunk, start = text[start:m.start()], m.end()
        prelude = chunk.strip()
        if m.group() == '{':
            stack.append(prelude)
            continue
        if not stack:
            continue
        inner = stack.pop()
        if inner.startswith('@'):
            continue
        rules.append((inner, chunk, [s for s in stack if s.startswith('@')]))
    return rules


def selector_matches_root(rule_selector, theme_selector):
    """`:root` 계열 선택자가 data-theme 값과 맞는지 본다."""
    m = re.search(r'\[data-theme="([^"]+)"\]', theme_selector)
    theme = m.group(1) if m else None
    if theme is not None and re.search(r':not\(\[data-theme\]\)', rule_selector):
        return False
    for negated in re.findall(r':not\(\[data-theme="([^"]+)"\]\)', rule_selector):
        if theme == negated:
            return False
    bare = re.sub(r':not\(\[data-theme="[^"]+"\]\)', '', rule_selector)
    bare = re.sub(r':not\(\[data-theme\]\)', '', bare)
    positive = re.search(r'\[data-theme="([^"]+)"\]', bare)
    if positive:
        return theme == positive.group(1)
    return True


def theme_tokens_os(css, selector, os_dark=False):
    """OS 다크일 때 prefers-color-scheme: dark 블록까지 합쳐 그 테마에 걸리는 토큰을 낸다."""
    merged = {}
    for selector_list, body, contexts in css_rules_in_context(css):
        if any(not c.startswith('@media') for c in contexts):
            continue
        if contexts and (not os_dark or
                         not all('prefers-color-scheme: dark' in c for c in contexts)):
            continue
        if any(selector_matches_root(s, selector) for s in selector_members(selector_list)):
            merged.update(block_vars(body))
    return merged


class ThemeContrastTest(unittest.TestCase):
    """보조 글자색이 실제로 보이는 바탕(유리 판 토큰이 덮은 system 포함) 위에서 기준을 넘는지 확인한다."""

    def themes(self):
        with open(THEMES_CSS, encoding='utf-8') as f:
            css = f.read()
        base = block_vars(re.search(r':root \{(.*?)\}', css, re.S).group(1))
        glass = css[css.index('유리 판 토큰'):]
        glass_light = block_vars(re.search(r':root \{(.*?)\}', glass, re.S).group(1))
        media = re.search(
            r'@media \(prefers-color-scheme: dark\) \{\s*:root:where\(:not\(\[data-theme="light"\]\)[^{]*\{(.*?)\}',
            css, re.S).group(1)
        glass_media = re.search(
            r'@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme\]\) \{(.*?)\}',
            glass, re.S).group(1)
        themes = {'system light': merge_tokens(base, glass_light),
                  'system dark': merge_tokens(base, glass_light, block_vars(media),
                                              block_vars(glass_media))}
        for theme in EXTRA_THEMES:
            themes[theme] = theme_tokens(css, ':root[data-theme="%s"]' % theme)
        return themes

    def test_page_background_is_a_flat_color(self):
        # 대비는 바탕이 그라디언트가 아니어야 한 값으로 계산할 수 있다.
        for name, tokens in self.themes().items():
            with self.subTest(theme=name):
                self.assertRegex(tokens['--bg'], r'^#[0-9a-fA-F]{3,6}$')

    def test_secondary_text_meets_aa_on_the_page_background(self):
        themes = self.themes()
        self.assertEqual(len(themes), 2 + len(EXTRA_THEMES))
        for name, tokens in sorted(themes.items()):
            bg = tokens['--bg']
            limits = (('--ink-2', 4.5), ('--ink-3', 3.0))
            for token, limit in limits:
                with self.subTest(theme=name, token=token):
                    self.assertGreaterEqual(
                        contrast_ratio(tokens[token], bg), limit,
                        '%s 의 %s %s 이 바탕 %s 에서 %s:1 에 못 미친다'
                        % (name, token, tokens[token], bg, limit))


class TemplateFontTest(unittest.TestCase):
    def setUp(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            self.tpl = f.read()
        with open(THEMES_CSS, encoding='utf-8') as f:
            self.css = f.read()

    def test_preset_rules_exist_once_with_heading_vars(self):
        for preset in FONT_PRESETS:
            with self.subTest(preset=preset):
                rule = '[data-font="%s"] body {' % preset
                self.assertEqual(self.css.count(rule), 1)
                body = self.css.split(rule, 1)[1].split('}', 1)[0]
                for var in ('--f-head', '--head-w', '--head-ls'):
                    self.assertIn(var, body)

    def test_google_fonts_link_lists_new_families(self):
        m = re.search(r'<link href="https://fonts\.googleapis\.com/css2\?[^"]*"', self.tpl)
        self.assertIsNotNone(m, 'Google Fonts 링크를 찾지 못했다')
        link = m.group(0)
        for family in ('Noto+Sans+KR', 'Noto+Serif+KR', 'IBM+Plex+Sans+KR', 'Gothic+A1',
                       'Nanum+Gothic', 'Nanum+Myeongjo', 'Hahmlet'):
            with self.subTest(family=family):
                self.assertIn(family, link)

    def test_pretendard_link_present(self):
        self.assertIn('pretendardvariable.css', self.tpl)

    def test_presets_come_after_shared_theme_font_line(self):
        self.assertGreater(
            self.css.index('[data-font="pretendard"] body {'),
            self.css.index('[data-theme] body {'),
        )


FONT_VARS = ('--f-body', '--f-head', '--head-w', '--head-ls')
BODY_SELECTOR = re.compile(r'^(?:(:root|html))?((?:\[[^\]]+\])*)\s*body$')


def style_text(html):
    return '\n'.join(re.findall(r'<style[^>]*>(.*?)</style>', html, re.S))


def body_font_vars(html):
    """<html> 속성으로 body 에 걸리는 글꼴 변수를 명시도와 순서로 고른다.

    글꼴 변수를 선언한 최상위 규칙만 본다. 그런 규칙의 선택자를 해석하지 못하면 실패한다.
    """
    tag = re.search(r'<html([^>]*)>', html).group(1)
    attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
    css = re.sub(r'/\*.*?\*/', '', style_text(html), flags=re.S)
    # @media·@supports 같은 묶음 안의 규칙은 건너뛴다. 묶음 안에 글꼴 변수가 있으면 실패한다.
    top, depth, buf = [], 0, ''
    for ch in css:
        if ch == '{':
            if depth == 0:
                head = buf.strip()
                buf = ''
            else:
                buf += ch
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                top.append((head, buf))
                buf = ''
            else:
                buf += ch
        else:
            buf += ch
    picked = {}
    for order, (head, body) in enumerate(top):
        if head.startswith('@'):
            if any(v + ':' in body.replace(' ', '') for v in FONT_VARS):
                raise AssertionError('묶음 규칙 안에 글꼴 변수가 있다: %s' % head)
            continue
        decls = dict((k.strip(), v.strip()) for k, _, v in
                     (d.partition(':') for d in body.split(';') if ':' in d))
        if not any(v in decls for v in FONT_VARS):
            continue
        for var in FONT_VARS:
            if '!important' in decls.get(var, ''):
                raise AssertionError('글꼴 변수에 !important 가 있어 명시도로 고를 수 없다: %s' % head)
        for sel in (x.strip() for x in head.split(',')):
            m = BODY_SELECTOR.match(sel)
            if m is None:
                raise AssertionError('글꼴 변수를 선언한 선택자를 해석하지 못했다: %s' % sel)
            ok = True
            for cond in re.findall(r'\[([^\]]+)\]', m.group(2)):
                name, _, value = cond.partition('=')
                if name not in attrs or (value and value.strip('"') != attrs[name]):
                    ok = False
            if not ok:
                continue
            spec = (len(re.findall(r'\[', m.group(2))) + (1 if m.group(1) == ':root' else 0),
                    1 + (1 if m.group(1) == 'html' else 0), order)
            for var in FONT_VARS:
                if var in decls and (var not in picked or spec >= picked[var][0]):
                    picked[var] = (spec, decls[var])
    vals = {k: v for k, (_, v) in picked.items()}
    if vals.get('--f-head') == 'var(--f-body)':
        vals['--f-head'] = vals.get('--f-body')
    return vals


class SystemThemeFontTest(unittest.TestCase):
    """system 은 data-theme 이 없어도 다른 테마와 같은 Pretendard 를 쓰고, 프리셋은 계속 이긴다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-sysfont-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def env(self):
        env = dict(os.environ)
        env['DEADHD_CONFIG'] = MISSING_CONFIG
        for key in ('XDG_CONFIG_HOME', 'CLAUDE_CODE_SESSION_ID', 'DEADHD_STATE_DIR', 'DEADHD_HISTORY'):
            env.pop(key, None)
        env['DEADHD_HUB'] = os.path.join(self.tmp, 'hub.html')
        return env

    def page(self, *flags):
        out = os.path.join(self.tmp, 'page.html')
        r = subprocess.run([sys.executable, RENDER, *flags, EXAMPLE, out],
                           capture_output=True, text=True, env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def hub(self, *flags):
        out = os.path.join(self.tmp, 'hub-out.html')
        env = self.env()
        env['DEADHD_STATE_DIR'] = os.path.join(self.tmp, 'state')
        r = subprocess.run([sys.executable, HUB, *flags, out], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def assert_pretendard(self, vals):
        for var in ('--f-body', '--f-head'):
            self.assertIn('Pretendard', vals.get(var, ''), var)
            self.assertNotIn('Gowun', vals.get(var, ''), var)
        self.assertEqual(vals.get('--head-w'), '700')
        self.assertEqual(vals.get('--head-ls'), '-.02em')

    def test_system_page_and_hub_use_pretendard(self):
        for name, render in (('page', self.page), ('hub', self.hub)):
            with self.subTest(target=name):
                html = render('--theme', 'system')
                self.assertNotIn('data-theme', re.search(r'<html[^>]*>', html).group(0))
                self.assert_pretendard(body_font_vars(html))

    def test_system_matches_dark_fonts(self):
        for name, render in (('page', self.page), ('hub', self.hub)):
            with self.subTest(target=name):
                dark = body_font_vars(render('--theme', 'dark'))
                self.assert_pretendard(dark)
                self.assertEqual(body_font_vars(render('--theme', 'system')), dark)

    def test_every_theme_uses_pretendard_by_default(self):
        for theme in ('system', 'light', 'dark', 'neat') + EXTRA_THEMES:
            for name, render in (('page', self.page), ('hub', self.hub)):
                with self.subTest(theme=theme, target=name):
                    self.assert_pretendard(body_font_vars(render('--theme', theme)))

    def test_body_font_family_reads_the_font_variable(self):
        for name, render in (('page', self.page), ('hub', self.hub)):
            with self.subTest(target=name):
                css = re.sub(r'/\*.*?\*/', '', style_text(render('--theme', 'system')), flags=re.S)
                rules = [b for h, b in re.findall(r'(?:^|})\s*([^{}@]+?)\s*\{([^{}]*)\}', css)
                         if h.strip() == 'body' and 'font-family' in b]
                self.assertTrue(rules, 'body 의 font-family 규칙을 찾지 못했다')
                for body in rules:
                    family = re.search(r'font-family\s*:\s*([^;]+)', body).group(1)
                    self.assertTrue(family.strip().startswith('var(--f-body)'), family)
                    self.assertNotIn('!important', family)

    def test_font_preset_still_wins_under_system(self):
        for name, render in (('page', self.page), ('hub', self.hub)):
            with self.subTest(target=name):
                vals = body_font_vars(render('--theme', 'system', '--font', 'do-hyeon'))
                self.assertEqual(vals.get('--f-head'), '"Do Hyeon"')
                self.assertEqual(vals.get('--head-w'), '400')
                self.assertIn('Pretendard', vals.get('--f-body', ''))


class ServeScriptTest(unittest.TestCase):
    """serve.py 가 규칙에 맞는 파일만 127.0.0.1 로 제공하는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-serve-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.port = free_port()
        self.env = dict(os.environ)
        self.env['DEADHD_SERVE_ROOT'] = self.tmp
        self.env['DEADHD_PORT'] = str(self.port)
        self.env['DEADHD_CONFIG'] = MISSING_CONFIG
        self.env.pop('XDG_CONFIG_HOME', None)
        self.addCleanup(self.stop_server)
        self.write('deadhd-page.html', '<!doctype html><html><body>hi</body></html>')

    def write(self, name, text='<!doctype html><html></html>'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def serve(self, *args):
        return subprocess.run([sys.executable, SERVE] + list(args),
                              capture_output=True, text=True, env=self.env)

    def stop_server(self):
        self.serve('--stop')
        self.wait_down()

    def fetch(self, path, host=None, method='GET', data=None, headers=None):
        request = urllib.request.Request(
            'http://127.0.0.1:%d%s' % (self.port, path), method=method, data=data)
        if host is not None:
            request.add_header('Host', host)
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=3) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, dict(e.headers), e.read()
            finally:
                e.close()

    def wait_down(self, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.fetch('/healthz')
            except Exception:
                return True
            time.sleep(0.05)
        return False

    def daemon_count(self):
        r = subprocess.run(['pgrep', '-f', SERVE + ' --daemon'],
                           capture_output=True, text=True)
        if r.returncode not in (0, 1):
            return None
        return len(r.stdout.split())

    def test_serves_a_rule_file_without_caching(self):
        r = self.serve('--ensure')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'base: http://127.0.0.1:%d/' % self.port)
        status, headers, body = self.fetch('/deadhd-page.html')
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('Content-Type'), 'text/html; charset=utf-8')
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertIn(b'hi', body)

    def test_other_names_are_not_found(self):
        self.write('other.html')
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/other.html')[0], 404)
        self.assertEqual(self.fetch('/deadhd-missing.html')[0], 404)

    def test_parent_traversal_is_not_found(self):
        os.makedirs(os.path.join(self.tmp, 'sub'), exist_ok=True)
        self.write(os.path.join('sub', 'deadhd-page.html'))
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/../deadhd-page.html')[0], 404)
        self.assertEqual(self.fetch('/sub/deadhd-page.html')[0], 404)

    def test_symlink_outside_the_root_is_not_found(self):
        outside = tempfile.mkdtemp(prefix='progress-serve-outside-')
        self.addCleanup(shutil.rmtree, outside, True)
        secret = os.path.join(outside, 'deadhd-secret.html')
        with open(secret, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html><body>secret</body></html>')
        os.symlink(secret, os.path.join(self.tmp, 'deadhd-link.html'))
        self.assertEqual(self.serve('--ensure').returncode, 0)
        status, _, body = self.fetch('/deadhd-link.html')
        self.assertEqual(status, 404)
        self.assertNotIn(b'secret', body)
        self.assertEqual(self.serve('--url', os.path.join(self.tmp, 'deadhd-link.html')).returncode, 2)

    def test_foreign_host_is_forbidden(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/deadhd-page.html', host='evil.test')[0], 403)
        self.assertEqual(self.fetch('/healthz', host='evil.test')[0], 403)
        self.assertEqual(self.fetch('/deadhd-page.html', host='127.0.0.1')[0], 200)
        self.assertEqual(self.fetch('/deadhd-page.html', host='localhost:%d' % self.port)[0], 200)

    def test_healthz_answers_ok(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        status, _, body = self.fetch('/healthz')
        self.assertEqual(status, 200)
        self.assertEqual(body.strip(), b'ok')

    def test_post_outside_quit_is_method_not_allowed(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/deadhd-page.html', method='POST', data=b'')[0], 405)

    def test_quit_stops_the_server(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/quit', method='POST', data=b'',
                                     headers={'X-Deadhd': 'stop'})[0], 200)
        self.assertTrue(self.wait_down(), '서버가 /quit 뒤에도 살아 있다')
        self.assertEqual(self.serve('--stop').stdout.strip(), 'stopped: none')

    def test_quit_without_the_stop_header_is_forbidden(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        self.assertEqual(self.fetch('/quit', method='POST', data=b'')[0], 403)
        self.assertEqual(self.fetch('/healthz')[0], 200)
        self.assertEqual(self.fetch('/quit', method='POST', data=b'',
                                     headers={'X-Deadhd': 'nope'})[0], 403)
        self.assertEqual(self.fetch('/healthz')[0], 200)
        self.assertEqual(self.fetch('/quit', method='POST', data=b'',
                                     headers={'X-Deadhd': 'stop'})[0], 200)
        self.assertTrue(self.wait_down(), '서버가 /quit 뒤에도 살아 있다')

    def test_ensure_does_not_start_a_second_server(self):
        before = self.daemon_count()
        first = self.serve('--ensure')
        self.assertEqual(first.returncode, 0, first.stderr)
        started = self.daemon_count()
        second = self.serve('--ensure')
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), 'base: http://127.0.0.1:%d/' % self.port)
        if before is not None and started is not None:
            self.assertEqual(started, before + 1)
            self.assertEqual(self.daemon_count(), started)

    def test_stop_without_a_server_says_none(self):
        self.assertEqual(self.serve('--stop').stdout.strip(), 'stopped: none')

    def test_url_prints_the_address_of_a_rule_file(self):
        page = os.path.join(self.tmp, 'deadhd-page.html')
        r = self.serve('--url', page)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'http://127.0.0.1:%d/deadhd-page.html' % self.port)

    def test_url_rejects_paths_outside_the_rule(self):
        cases = (self.write('other.html'), os.path.join(self.tmp, 'sub', 'deadhd-page.html'))
        for path in cases:
            with self.subTest(path=path):
                r = self.serve('--url', path)
                self.assertEqual(r.returncode, 2)
                self.assertFalse(r.stdout.strip())

    def test_daemon_on_a_busy_port_exits_zero(self):
        self.assertEqual(self.serve('--ensure').returncode, 0)
        r = self.serve('--daemon')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')


class OpenScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-open-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, 'config', 'config.json')

    def write_file(self, name, text='<!doctype html><html></html>'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def fake_orca_dir(self, created=None, rc=0, log=None):
        d = os.path.join(self.tmp, 'bin')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'orca')
        lines = ['#!/bin/sh']
        if log is not None:
            lines.append('printf "%%s\\n" "$*" >> %s' % shlex.quote(log))
        if created is not None:
            lines.append('if [ "$1 $2" = "tab create" ]; then printf %s '
                         + shlex.quote(created) + '; fi')
        lines.append('exit %d' % rc)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        os.chmod(path, 0o755)
        return d

    def stub_open(self, rc=0, log=None):
        d = os.path.join(self.tmp, 'bin')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'open')
        lines = ['#!/bin/sh']
        if log is not None:
            lines.append('printf "%%s\\n" "$*" >> %s' % shlex.quote(log))
        lines.append('exit %d' % rc)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        os.chmod(path, 0o755)
        return path

    def browser_env(self, stub, **extra):
        env = dict(self.serve_env()[2])
        env['DEADHD_OPEN_BIN'] = stub
        env.update(extra)
        return env

    def save_config(self, value, key='open'):
        os.makedirs(os.path.dirname(self.config), exist_ok=True)
        with open(self.config, 'w', encoding='utf-8') as f:
            json.dump({key: value}, f)
        return self.config

    def serve_env(self):
        root = os.path.join(self.tmp, 'serve')
        os.makedirs(root, exist_ok=True)
        port = free_port()
        env = {'DEADHD_SERVE_ROOT': root, 'DEADHD_PORT': str(port)}
        stop_env = dict(os.environ)
        stop_env.update(env)
        self.addCleanup(subprocess.run, [sys.executable, SERVE, '--stop'],
                        capture_output=True, text=True, env=stop_env)
        return root, port, env

    def run_open(self, path, worktree_id=None, path_prefix=None, mode=None, config=None,
                 dry=True, env_extra=None, term_program=None):
        env = dict(os.environ)
        env['DEADHD_CONFIG'] = self.config if config is None else config
        env.pop('XDG_CONFIG_HOME', None)
        env.pop('PROGRESS_OPEN_DRY', None)
        env.pop('DEADHD_OPEN_BIN', None)
        env.pop('ORCA_WORKTREE_ID', None)
        env.pop('TERM_PROGRAM', None)
        if dry:
            env['PROGRESS_OPEN_DRY'] = '1'
        if worktree_id is not None:
            env['ORCA_WORKTREE_ID'] = worktree_id
        if term_program is not None:
            env['TERM_PROGRAM'] = term_program
        if path_prefix is not None:
            env['PATH'] = path_prefix + os.pathsep + env.get('PATH', '')
        if env_extra:
            env.update(env_extra)
        cmd = ['bash', os.path.join(HERE, 'open.sh')]
        if mode is not None:
            cmd += ['--mode', mode]
        cmd.append(path)
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    def test_auto_opens_the_browser(self):
        page = self.write_file('page.html')
        stub = self.stub_open()
        r = self.run_open(page, dry=False, env_extra=self.browser_env(stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)

    def test_dry_opens_the_browser(self):
        page = self.write_file('page.html')
        r = self.run_open(page)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)
        self.assertIn('dry: /usr/bin/open', r.stdout)

    def test_worktree_id_inside_orca_opens_a_tab(self):
        page = self.write_file('page.html')
        r = self.run_open(page, worktree_id='wt-1', path_prefix=self.fake_orca_dir())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)

    def test_term_program_orca_opens_a_tab(self):
        page = self.write_file('page.html')
        r = self.run_open(page, term_program='Orca', path_prefix=self.fake_orca_dir())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)

    def test_tab_create_targets_session_workspace(self):
        page = self.write_file('page.html')
        wt = 'repo-1::/work/app::workspace:2'
        r = self.run_open(page, worktree_id=wt, path_prefix=self.fake_orca_dir())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--worktree id:' + wt, r.stdout)

    def test_mode_orca_without_worktree_id_omits_worktree(self):
        page = self.write_file('page.html')
        r = self.run_open(page, path_prefix=self.fake_orca_dir(), mode='orca')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)
        self.assertNotIn('--worktree', r.stdout)

    def test_tab_create_then_switch_brings_tab_forward(self):
        page = self.write_file('page.html')
        wt = 'repo-1::/work/app::workspace:2'
        log = os.path.join(self.tmp, 'orca.log')
        d = self.fake_orca_dir(
            created=json.dumps({'ok': True, 'result': {'browserPageId': 'page-7'}}),
            log=log)
        r = self.run_open(page, worktree_id=wt, path_prefix=d, dry=False,
                          env_extra=self.serve_env()[2])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)
        with open(log, encoding='utf-8') as f:
            calls = f.read().splitlines()
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].startswith('tab create'), calls)
        self.assertIn('--worktree id:' + wt, calls[0])
        self.assertEqual(calls[1], 'tab switch --page page-7 --focus --json')

    def test_tab_create_without_page_id_skips_switch(self):
        page = self.write_file('page.html')
        log = os.path.join(self.tmp, 'orca.log')
        d = self.fake_orca_dir(created='not json', log=log)
        r = self.run_open(page, worktree_id='wt-1', path_prefix=d, dry=False,
                          env_extra=self.serve_env()[2])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)
        with open(log, encoding='utf-8') as f:
            calls = f.read().splitlines()
        self.assertEqual(len(calls), 1, calls)

    def test_orca_installed_outside_orca_opens_the_browser(self):
        page = self.write_file('page.html')
        log = os.path.join(self.tmp, 'orca.log')
        d = self.fake_orca_dir(log=log)
        stub = self.stub_open()
        r = self.run_open(page, path_prefix=d, dry=False,
                          env_extra=dict(self.serve_env()[2], DEADHD_OPEN_BIN=stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)
        self.assertFalse(os.path.exists(log))

    def test_saved_browser_wins_inside_orca(self):
        page = self.write_file('page.html')
        self.save_config('browser')
        log = os.path.join(self.tmp, 'orca.log')
        d = self.fake_orca_dir(log=log)
        stub = self.stub_open()
        r = self.run_open(page, worktree_id='wt-1', path_prefix=d, dry=False,
                          env_extra=dict(self.serve_env()[2], DEADHD_OPEN_BIN=stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)
        self.assertFalse(os.path.exists(log))

    def test_saved_orca_opens_a_tab(self):
        page = self.write_file('page.html')
        self.save_config('orca')
        r = self.run_open(page, path_prefix=self.fake_orca_dir())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: orca-tab', r.stdout)

    def test_browser_failure_falls_back_to_claude_artifact(self):
        page = self.write_file('page.html')
        stub = self.stub_open(rc=1)
        r = self.run_open(page, dry=False, env_extra=self.browser_env(stub))
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact ' + page)
        self.assertIn('skip: browser open exited 1', r.stderr)

    def test_browser_opens_the_page_over_http(self):
        root, port, env = self.serve_env()
        page = os.path.join(root, 'deadhd-x.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html></html>')
        log = os.path.join(self.tmp, 'open.log')
        stub = self.stub_open(log=log)
        r = self.run_open(page, dry=False, env_extra=dict(env, DEADHD_OPEN_BIN=stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'opened: browser ' + page)
        with open(log, encoding='utf-8') as f:
            opened = f.read().strip()
        self.assertEqual(opened, 'http://127.0.0.1:%d/deadhd-x.html' % port)

    def test_orca_opens_the_page_over_http(self):
        root, port, env = self.serve_env()
        page = os.path.join(root, 'deadhd-x.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html></html>')
        r = self.run_open(page, mode='orca', dry=False,
                          path_prefix=self.fake_orca_dir(), env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            'opened: orca-tab ' + page,
            'url: http://127.0.0.1:%d/deadhd-x.html' % port,
        ])

    def test_orca_failure_falls_back_to_the_browser(self):
        page = self.write_file('page.html')
        d = self.fake_orca_dir(rc=1)
        stub = self.stub_open()
        r = self.run_open(page, mode='orca', path_prefix=d, dry=False,
                          env_extra=dict(self.serve_env()[2], DEADHD_OPEN_BIN=stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('skip: orca-tab', r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)

    def test_missing_file_exits_2(self):
        r = self.run_open(os.path.join(self.tmp, 'nope.html'))
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip())

    def test_dry_url_encodes_space(self):
        page = self.write_file('a b.html')
        r = self.run_open(page)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in r.stdout.splitlines() if l.startswith('dry: ')]
        self.assertTrue(lines, r.stdout)
        self.assertIn('%20', lines[0])

    def test_mode_browser_opens_the_browser(self):
        page = self.write_file('page.html')
        stub = self.stub_open()
        r = self.run_open(page, mode='browser', dry=False,
                          env_extra=self.browser_env(stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)

    def test_mode_desktop_prints_path(self):
        page = self.write_file('page.html')
        r = self.run_open(page, mode='desktop')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'opened: desktop ' + page)

    def test_saved_desktop_applies_without_mode(self):
        page = self.write_file('page.html')
        self.save_config('desktop')
        r = self.run_open(page)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'opened: desktop ' + page)

    def test_mode_argument_beats_saved_config(self):
        page = self.write_file('page.html')
        self.save_config('desktop')
        r = self.run_open(page, mode='browser')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('desktop', r.stdout)
        self.assertIn('opened: browser', r.stdout)

    def test_mode_browser_beats_saved_orca(self):
        page = self.write_file('page.html')
        self.save_config('orca')
        stub = self.stub_open()
        r = self.run_open(page, worktree_id='wt-1', path_prefix=self.fake_orca_dir(),
                          mode='browser', dry=False,
                          env_extra=dict(self.serve_env()[2], DEADHD_OPEN_BIN=stub))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('opened: browser ' + page, r.stdout)

    def test_invalid_mode_exits_2(self):
        page = self.write_file('page.html')
        r = self.run_open(page, mode='nope')
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip())

    def test_desktop_prints_the_http_url(self):
        root, port, env = self.serve_env()
        page = os.path.join(root, 'deadhd-x.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html></html>')
        r = self.run_open(page, mode='desktop', dry=False, env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            'opened: desktop ' + page,
            'url: http://127.0.0.1:%d/deadhd-x.html' % port,
        ])

    def test_page_outside_the_serving_rule_keeps_the_file_url(self):
        page = self.write_file('page.html')
        _, _, env = self.serve_env()
        r = self.run_open(page, mode='desktop', dry=False, env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('skip: serve', r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            'opened: desktop ' + page,
            'url: file://' + page,
        ])


class ConfigScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-config-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'nested', 'config.json')

    def run_config(self, *args):
        env = dict(os.environ)
        env['DEADHD_CONFIG'] = self.path
        env.pop('XDG_CONFIG_HOME', None)
        return subprocess.run(
            [sys.executable, os.path.join(HERE, 'config.py'), *args],
            capture_output=True, text=True, env=env,
        )

    def test_get_reports_unset_when_file_missing(self):
        r = self.run_config('get', 'open')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'unset')

    def test_set_then_get_returns_value(self):
        r = self.run_config('set', 'open', 'orca')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: open=orca', r.stdout)
        self.assertEqual(self.run_config('get', 'open').stdout.strip(), 'orca')

    def test_set_invalid_value_exits_2(self):
        r = self.run_config('set', 'open', 'nope')
        self.assertEqual(r.returncode, 2)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(self.path))

    def test_set_preserves_other_keys(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'open': 'auto', 'keep': 'me'}, f)
        r = self.run_config('set', 'open', 'browser')
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.path, encoding='utf-8') as f:
            data = json.load(f)
        self.assertEqual(data, {'open': 'browser', 'keep': 'me'})

    def test_unknown_saved_value_is_unset_with_warning(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'open': 'weird'}, f)
        r = self.run_config('get', 'open')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), 'unset')
        self.assertTrue(r.stderr.strip())

    def test_theme_get_reports_unset_when_file_missing(self):
        r = self.run_config('get', 'theme')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'unset')

    def test_theme_set_then_get_returns_value(self):
        r = self.run_config('set', 'theme', 'dark')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: theme=dark', r.stdout)
        self.assertEqual(self.run_config('get', 'theme').stdout.strip(), 'dark')

    def test_theme_set_invalid_value_exits_2(self):
        r = self.run_config('set', 'theme', 'nope')
        self.assertEqual(r.returncode, 2)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(self.path))

    def test_theme_set_accepts_extra_theme(self):
        r = self.run_config('set', 'theme', 'neon')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: theme=neon', r.stdout)
        self.assertEqual(self.run_config('get', 'theme').stdout.strip(), 'neon')

    def test_theme_set_preserves_open_value(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump({'open': 'orca'}, f)
        r = self.run_config('set', 'theme', 'light')
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.path, encoding='utf-8') as f:
            data = json.load(f)
        self.assertEqual(data, {'open': 'orca', 'theme': 'light'})

    def test_font_set_then_get_returns_value(self):
        r = self.run_config('set', 'font', 'pretendard')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: font=pretendard', r.stdout)
        self.assertEqual(self.run_config('get', 'font').stdout.strip(), 'pretendard')

    def test_font_set_invalid_value_exits_2(self):
        r = self.run_config('set', 'font', 'nope')
        self.assertEqual(r.returncode, 2)
        self.assertIn('nope', r.stderr)
        self.assertFalse(os.path.exists(self.path))

    def test_view_get_reports_unset_when_file_missing(self):
        r = self.run_config('get', 'view')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'unset')

    def test_view_set_then_get_returns_value(self):
        self.assertEqual(self.run_config('set', 'view', 'statusline').returncode, 0)
        self.assertEqual(self.run_config('get', 'view').stdout.strip(), 'statusline')

    def test_view_set_invalid_value_exits_2(self):
        self.assertEqual(self.run_config('set', 'view', 'paper').returncode, 2)

    def test_view_set_preserves_open_value(self):
        self.assertEqual(self.run_config('set', 'open', 'desktop').returncode, 0)
        self.assertEqual(self.run_config('set', 'view', 'band').returncode, 0)
        self.assertEqual(self.run_config('get', 'open').stdout.strip(), 'desktop')

    def test_hud_get_reports_unset_when_file_missing(self):
        r = self.run_config('get', 'hud')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'unset')

    def test_hud_set_then_get_returns_value(self):
        r = self.run_config('set', 'hud', 'off')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: hud=off', r.stdout)
        self.assertEqual(self.run_config('get', 'hud').stdout.strip(), 'off')

    def test_hud_set_invalid_value_exits_2(self):
        r = self.run_config('set', 'hud', 'maybe')
        self.assertEqual(r.returncode, 2)
        self.assertIn('maybe', r.stderr)
        self.assertFalse(os.path.exists(self.path))

    def test_hud_set_preserves_view_value(self):
        self.assertEqual(self.run_config('set', 'view', 'band').returncode, 0)
        self.assertEqual(self.run_config('set', 'hud', 'off').returncode, 0)
        self.assertEqual(self.run_config('get', 'view').stdout.strip(), 'band')

    def test_divider_get_reports_unset_when_file_missing(self):
        r = self.run_config('get', 'divider')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'unset')

    def test_divider_set_then_get_returns_value(self):
        r = self.run_config('set', 'divider', 'on')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('saved: divider=on', r.stdout)
        self.assertEqual(self.run_config('get', 'divider').stdout.strip(), 'on')

    def test_divider_set_invalid_value_exits_2(self):
        r = self.run_config('set', 'divider', 'yes')
        self.assertEqual(r.returncode, 2)
        self.assertIn('yes', r.stderr)
        self.assertFalse(os.path.exists(self.path))

    def test_divider_set_preserves_hud_value(self):
        self.assertEqual(self.run_config('set', 'hud', 'off').returncode, 0)
        self.assertEqual(self.run_config('set', 'divider', 'on').returncode, 0)
        self.assertEqual(self.run_config('get', 'hud').stdout.strip(), 'off')

    def test_unknown_key_exits_2(self):
        self.assertEqual(self.run_config('get', 'nope').returncode, 2)
        self.assertEqual(self.run_config('set', 'nope', 'dark').returncode, 2)

    def test_path_prints_config_path(self):
        r = self.run_config('path')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), self.path)

    def test_usage_error_exits_2(self):
        self.assertEqual(self.run_config('get').returncode, 2)
        self.assertEqual(self.run_config().returncode, 2)


class ShareScriptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-share-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = os.path.join(self.tmp, 'config', 'config.json')

    def write_file(self, name='page.html'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('<!doctype html><html></html>')
        return path

    def make_im(self, out, rc=0, log_path=None, err=None):
        d = os.path.join(self.tmp, 'bin')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'im')
        lines = ['#!/bin/sh']
        if log_path is not None:
            lines.append('printf "%%s\\n" "$*" >> %s' % shlex.quote(log_path))
        lines.append('printf "%%s\\n" %s' % shlex.quote(out))
        if err is not None:
            lines.append('printf "%%s\\n" %s >&2' % shlex.quote(err))
        lines.append('exit %d' % rc)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        os.chmod(path, 0o755)
        return path

    def make_orca(self, out, rc=0, log_path=None):
        d = os.path.join(self.tmp, 'orca-bin')
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'orca')
        lines = ['#!/bin/sh']
        if log_path is not None:
            lines.append('printf "%%s\\n" "$*" >> %s' % shlex.quote(log_path))
        lines.append('printf "%%s\\n" %s' % shlex.quote(out))
        lines.append('exit %d' % rc)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        os.chmod(path, 0o755)
        return d

    def bare_path(self):
        d = os.path.join(self.tmp, 'bare-bin')
        os.makedirs(d, exist_ok=True)
        for tool in ('bash', 'python3'):
            link = os.path.join(d, tool)
            if not os.path.exists(link):
                os.symlink(shutil.which(tool), link)
        return d

    def save_config(self, value, key='share'):
        os.makedirs(os.path.dirname(self.config), exist_ok=True)
        with open(self.config, 'w', encoding='utf-8') as f:
            json.dump({key: value}, f)
        return self.config

    def run_share(self, args, im=None, path_prefix=None, worktree_id=None,
                  term_program=None, env_extra=None):
        env = dict(os.environ)
        env['DEADHD_CONFIG'] = self.config
        env.pop('XDG_CONFIG_HOME', None)
        env.pop('DEADHD_IM_BIN', None)
        env.pop('ORCA_WORKTREE_ID', None)
        env.pop('TERM_PROGRAM', None)
        if im is not None:
            env['DEADHD_IM_BIN'] = im
        if worktree_id is not None:
            env['ORCA_WORKTREE_ID'] = worktree_id
        if term_program is not None:
            env['TERM_PROGRAM'] = term_program
        if path_prefix is not None:
            env['PATH'] = path_prefix + os.pathsep + env.get('PATH', '')
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            ['bash', os.path.join(HERE, 'share.sh')] + list(args),
            capture_output=True, text=True, env=env,
        )

    def test_success_prints_share_url(self):
        page = self.write_file()
        im = self.make_im('{"url":"https://im.example/a"}')
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://im.example/a')

    def imshare_name(self, page):
        log = os.path.join(self.tmp, 'args-%s.log' % os.path.basename(page))
        im = self.make_im('{"url":"https://im.example/b"}', log_path=log)
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(log, encoding='utf-8') as f:
            recorded = f.read().strip()
        return recorded.rsplit('--name ', 1)[1].strip()

    def test_push_names_the_file_slug(self):
        page = self.write_file('deadhd-My Task!.html')
        self.assertEqual(self.imshare_name(page), 'deadhd-my-task-%s'
                         % hashlib.sha1('My Task!'.encode('utf-8')).hexdigest()[:6])

    def test_korean_base_gets_a_hashed_name(self):
        page = self.write_file('deadhd-세션.html')
        self.assertEqual(self.imshare_name(page), 'deadhd-x-%s'
                         % hashlib.sha1('세션'.encode('utf-8')).hexdigest()[:6])

    def test_sanitized_underscore_and_hyphen_get_different_names(self):
        under = self.imshare_name(self.write_file('deadhd-a_b.html'))
        hyphen = self.imshare_name(self.write_file('deadhd-a-b.html'))
        self.assertNotEqual(under, hyphen)
        self.assertEqual(hyphen, 'deadhd-a-b')

    def test_ascii_name_that_survives_sanitizing_keeps_its_name(self):
        page = self.write_file('deadhd-shop-128.html')
        self.assertEqual(self.imshare_name(page), 'deadhd-shop-128')

    def test_update_pushes_the_same_name(self):
        page = self.write_file('deadhd-a-b.html')
        log = os.path.join(self.tmp, 'args.log')
        im = self.make_im('{"url":"https://im.example/c"}', log_path=log)
        r = self.run_share(['--update', page], im=im)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(log, encoding='utf-8') as f:
            recorded = f.read().strip()
        self.assertEqual(recorded, 'share push %s --name deadhd-a-b' % page)

    def test_multiline_json_stdout_with_stderr_warning_shares_the_url(self):
        page = self.write_file()
        im = self.make_im(
            '{\n  "url": "https://share.example/x/",\n  "files": 1\n}',
            err='warning: noisy', rc=0,
        )
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://share.example/x/')
        self.assertIn('warning: noisy', r.stderr)

    def test_failure_json_falls_back_to_claude_artifact(self):
        page = self.write_file()
        im = self.make_im('{"error":{"code":"unauthorized"}}', rc=1)
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('skip: imshare', r.stderr)
        self.assertIn('unauthorized', r.stderr)

    def test_missing_im_falls_back_to_claude_artifact(self):
        page = self.write_file()
        r = self.run_share(['--target', 'imshare', page],
                           im=os.path.join(self.tmp, 'no-im'))
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('im not found', r.stderr)

    def test_missing_url_falls_back_to_claude_artifact(self):
        page = self.write_file()
        im = self.make_im('{"ok":true}')
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('skip: imshare {"ok":true}', r.stderr)

    def test_missing_file_exits_2(self):
        page = os.path.join(self.tmp, 'nope.html')
        r = self.run_share([page], im=self.make_im('{"url":"https://im.example/a"}'))
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip())

    def test_inside_orca_shares_an_orca_artifact(self):
        page = self.write_file()
        log = os.path.join(self.tmp, 'orca.log')
        d = self.make_orca('{"ok":true,"result":{"shareUrl":"https://example.com/a"}}',
                           log_path=log)
        r = self.run_share([page], path_prefix=d, worktree_id='wt-1')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://example.com/a')
        with open(log, encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'artifacts share %s --json' % page)

    def test_orca_update_passes_update_arguments(self):
        page = self.write_file()
        log = os.path.join(self.tmp, 'orca.log')
        d = self.make_orca('{"ok":true,"result":{"shareUrl":"https://example.com/b"}}',
                           log_path=log)
        r = self.run_share(['--update', page], path_prefix=d, worktree_id='wt-1')
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(log, encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'artifacts update %s --json' % page)

    def test_orca_installed_outside_orca_uses_imshare(self):
        page = self.write_file()
        log = os.path.join(self.tmp, 'orca.log')
        d = self.make_orca('{"ok":true,"result":{"shareUrl":"https://example.com/c"}}',
                           log_path=log)
        im = self.make_im('{"url":"https://im.example/d"}')
        r = self.run_share([page], im=im, path_prefix=d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://im.example/d')
        self.assertFalse(os.path.exists(log))

    def test_no_share_target_falls_back_to_claude_artifact(self):
        page = self.write_file()
        r = self.run_share([page], im=os.path.join(self.tmp, 'no-im'))
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('no share target', r.stderr)

    def test_saved_artifact_falls_back_immediately(self):
        page = self.write_file()
        self.save_config('artifact')
        log = os.path.join(self.tmp, 'args.log')
        im = self.make_im('{"url":"https://im.example/e"}', log_path=log)
        r = self.run_share([page], im=im)
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertFalse(os.path.exists(log))

    def test_saved_orca_shares_an_orca_artifact_outside_orca(self):
        page = self.write_file()
        self.save_config('orca')
        d = self.make_orca('{"ok":true,"result":{"shareUrl":"https://example.com/f"}}')
        r = self.run_share([page], path_prefix=d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://example.com/f')

    def test_target_flag_beats_saved_config(self):
        page = self.write_file()
        self.save_config('artifact')
        im = self.make_im('{"url":"https://im.example/g"}')
        r = self.run_share(['--target', 'imshare', page], im=im)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'shared: https://im.example/g')

    def test_orca_failure_falls_back_to_claude_artifact(self):
        page = self.write_file()
        d = self.make_orca('{"ok":false,"error":{"code":"unauthorized"}}', rc=1)
        r = self.run_share([page], path_prefix=d, worktree_id='wt-1')
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('skip: orca-artifact', r.stderr)
        self.assertIn('unauthorized', r.stderr)

    def test_orca_target_without_orca_falls_back_to_claude_artifact(self):
        page = self.write_file()
        r = self.run_share(['--target', 'orca', page],
                           env_extra={'PATH': self.bare_path()})
        self.assertEqual(r.returncode, 3)
        self.assertEqual(r.stdout.strip(), 'fallback: claude-artifact')
        self.assertIn('orca not found', r.stderr)

    def test_invalid_target_exits_2(self):
        page = self.write_file()
        r = self.run_share(['--target', 'nope', page])
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip())


class SkillDocTest(unittest.TestCase):
    def test_skill_md_has_no_personal_paths(self):
        # 검사 대상 문자열을 조각으로 만들어, 이 파일 자신이 저장소 grep 에 걸리지 않게 한다.
        needles = ('agent' + '-lanes', 'eli' + '5o', 'write' + '-like' + '-me')
        with open(os.path.join(HERE, 'SKILL.md'), encoding='utf-8') as f:
            text = f.read()
        for needle in needles:
            with self.subTest(needle=needle):
                self.assertNotIn(needle, text)

    def test_the_skill_cites_the_queued_prompt_markers(self):
        # SKILL.md 가 인용한 두 표지는 register.tsx 의 예약 문구 안에 있어야 한다.
        # 한쪽만 바뀌면 스킬이 예약된 요청을 알아보지 못한다.
        with open(os.path.join(HERE, 'SKILL.md'), encoding='utf-8') as f:
            skill = f.read()
        with open(os.path.join(HERE, 'hooks', 'register.tsx'), encoding='utf-8') as f:
            queued = '\n'.join(line for line in f if 'enableQueuedPrompt:' in line)
        for marker in ('앞 작업이 도는 동안 켜기 버튼으로 예약됐어', 'queued with the Enable button'):
            with self.subTest(marker=marker):
                self.assertIn(marker, skill)
                self.assertIn(marker, queued)


class ReplyTailTest(unittest.TestCase):
    """state.reply_tail 이 마지막 응답에서 마지막 줄만 골라 다듬는지 확인한다."""

    def test_the_last_line_after_a_code_block_wins(self):
        self.assertEqual(
            REPLY_TAIL('정리하면 이렇습니다.\n\n```python\nprint("hi")\n```\n\n마지막 줄입니다.'),
            '마지막 줄입니다.')
        self.assertEqual(REPLY_TAIL('설명\n\n~~~\n코드\n~~~\n\n맨 끝 줄'), '맨 끝 줄')

    def test_markdown_marks_and_links_are_stripped(self):
        cases = (
            ('## 물어볼 것', '물어볼 것'),
            ('> 인용문', '인용문'),
            ('- 목록 항목', '목록 항목'),
            ('* 별표 항목', '별표 항목'),
            ('1. 첫 항목', '첫 항목'),
            ('2) 둘째 항목', '둘째 항목'),
            ('**굵게** 그리고 `코드`', '굵게 그리고 코드'),
            ('__밑줄__', '밑줄'),
            ('[링크 글자](https://x.test/a)', '링크 글자'),
            ('여러   칸   공백', '여러 칸 공백'),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(REPLY_TAIL(text), expected)

    def test_a_long_line_keeps_its_end_without_cutting_a_word(self):
        line = ' '.join('낱말%02d' % i for i in range(40)) + ' 마지막 질문입니다'
        tail = REPLY_TAIL(line)
        self.assertTrue(tail.startswith('…'), tail)
        self.assertFalse(tail.startswith('… '), tail)
        self.assertTrue(tail.endswith('마지막 질문입니다'), tail)
        self.assertLessEqual(len(tail), REPLY_TAIL_CHARS + 1)

    def test_a_short_line_is_kept_whole(self):
        self.assertEqual(REPLY_TAIL('이대로 진행할까요?'), '이대로 진행할까요?')

    def test_nothing_to_show_gives_none(self):
        for value in (None, 7, {'a': 1}, ['x'], '', '\n\n', '   ', '**'):
            with self.subTest(value=value):
                self.assertIsNone(REPLY_TAIL(value))

    def test_a_reply_that_is_only_a_code_block_gives_none(self):
        self.assertIsNone(REPLY_TAIL('```\n코드만\n```'))


class StateScriptTest(unittest.TestCase):
    """state.py 가 훅 이벤트를 상태 파일과 재렌더로 옮기는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-state-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        os.makedirs(self.state_dir)
        self.data = os.path.join(self.tmp, 'data.json')
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        self.out = os.path.join(self.tmp, 'out.html')

    def render_session(self, session='s1'):
        r = run_render(self.data, self.out, session=session,
                       env_extra={'DEADHD_STATE_DIR': self.state_dir})
        self.assertEqual(r.returncode, 0, r.stderr)

    def event(self, payload, raw=None, session='s1', env_extra=None):
        if raw is None:
            payload = dict(payload, session_id=session)
        return run_state(payload, self.state_dir, raw=raw, env_extra=env_extra)

    def read_state(self, session='s1'):
        with open(os.path.join(self.state_dir, session + '.json'), encoding='utf-8') as f:
            return json.load(f)

    def out_payload(self):
        with open(self.out, encoding='utf-8') as f:
            return parse_block(data_block(f.read()))

    def seed_session(self, **extra):
        state = {
            'hooked': True, 'status': 'idle', 'data': self.data, 'out': self.out,
            'summary': {'title': '옛 제목', 'lang': 'ko', 'counts': {'done': 0}, 'total': 0},
        }
        state.update(extra)
        with open(os.path.join(self.state_dir, 's1.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)

    def band_config(self):
        path = os.path.join(self.tmp, 'config.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'view': 'band'}, f)
        return path

    def test_refresh_follows_the_lazy_page_rule(self):
        """기본 view 가 band 면 훅의 재렌더도 페이지를 새로 쓰지 않고 요약만 갱신한다."""
        self.seed_session()
        r = self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
                       env_extra={'DEADHD_CONFIG': self.band_config()})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.out))
        state = self.read_state()
        self.assertEqual(state['summary']['title'], load_example()['title'])
        self.assertEqual(state['view'], 'band')

    def test_refresh_writes_the_page_once_it_was_opened(self):
        self.seed_session(pageOpened=True)
        r = self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
                       env_extra={'DEADHD_CONFIG': self.band_config()})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.out))

    def test_missing_state_file_writes_nothing(self):
        r = self.event({'hook_event_name': 'Notification', 'notification_type': 'permission_prompt',
                        'message': 'm'}, session='ghost')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(os.listdir(self.state_dir), [])

    def test_permission_prompt_marks_waiting_and_rerenders(self):
        self.render_session()
        before = os.stat(self.out).st_mtime_ns
        r = self.event({'hook_event_name': 'Notification', 'notification_type': 'permission_prompt',
                        'message': 'Claude needs your permission to use Bash'})
        self.assertEqual(r.returncode, 0)
        state = self.read_state()
        self.assertEqual(state['status'], 'waiting_permission')
        self.assertEqual(state['message'], 'Claude needs your permission to use Bash')
        self.assertEqual(self.out_payload()['live']['status'], 'waiting_permission')
        self.assertGreater(os.stat(self.out).st_mtime_ns, before)

    def test_idle_prompt_clears_message(self):
        self.render_session()
        self.event({'hook_event_name': 'Notification', 'notification_type': 'permission_prompt',
                    'message': 'x'})
        self.event({'hook_event_name': 'Notification', 'notification_type': 'idle_prompt',
                    'message': 'x'})
        state = self.read_state()
        self.assertEqual(state['status'], 'idle')
        self.assertIsNone(state['message'])

    def test_post_tool_use_updates_state_but_skips_recent_render(self):
        self.render_session()
        first = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                            'tool_input': {}, 'tool_response': {}, 'duration_ms': 1200})
        self.assertEqual(first.returncode, 0)
        state = self.read_state()
        self.assertEqual(state['status'], 'working')
        self.assertEqual(state['lastTool']['name'], 'Bash')
        self.assertEqual(state['lastTool']['durationMs'], 1200)

        rendered = os.stat(self.out).st_mtime_ns
        second = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Read', 'tool_input': {}})
        self.assertEqual(second.returncode, 0)
        self.assertEqual(os.stat(self.out).st_mtime_ns, rendered)
        self.assertEqual(self.read_state()['lastTool']['name'], 'Read')
        self.assertIsNone(self.read_state()['lastTool']['durationMs'])

    def test_page_less_session_throttles_its_renders_too(self):
        """페이지를 아직 안 쓴 밴드 세션도 도구 호출마다 다시 렌더하지 않는다."""
        self.seed_session(
            view='band',
            summary={'title': '옛 제목', 'lang': 'ko', 'counts': {'done': 0}, 'total': 0,
                     'renderedAt': '2020-01-01T00:00:00+09:00'},
        )
        config = {'DEADHD_CONFIG': self.band_config()}

        first = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash'}, env_extra=config)
        self.assertEqual(first.returncode, 0)
        self.assertFalse(os.path.exists(self.out))
        rendered = self.read_state()['summary']['renderedAt']
        self.assertNotEqual(rendered, '2020-01-01T00:00:00+09:00')

        hub = os.stat(TEST_HUB).st_mtime_ns
        second = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Read'}, env_extra=config)
        self.assertEqual(second.returncode, 0)
        self.assertEqual(os.stat(TEST_HUB).st_mtime_ns, hub)
        self.assertEqual(self.read_state()['summary']['renderedAt'], rendered)

    def test_stop_records_idle_and_background_tasks(self):
        self.render_session()
        r = self.event({'hook_event_name': 'Stop', 'last_assistant_message': 'done',
                        'background_tasks': [{'id': 't1', 'type': 'shell', 'status': 'running',
                                              'description': 'pytest -q'}]})
        self.assertEqual(r.returncode, 0)
        state = self.read_state()
        self.assertEqual(state['status'], 'idle')
        self.assertEqual(state['backgroundTasks'],
                         [{'type': 'shell', 'description': 'pytest -q', 'id': 't1'}])

    def test_stop_without_tasks_clears_them(self):
        self.render_session()
        self.event({'hook_event_name': 'Stop',
                    'background_tasks': [{'type': 'shell', 'description': 'x'}]})
        self.event({'hook_event_name': 'Stop'})
        self.assertEqual(self.read_state()['backgroundTasks'], [])

    def test_post_tool_use_adds_a_background_task(self):
        self.render_session()
        r = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                        'tool_input': {'description': 'nightly'},
                        'tool_response': {'backgroundTaskId': 'b1'}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['backgroundTasks'],
                         [{'id': 'b1', 'type': 'shell', 'description': 'nightly'}])

    def test_the_same_task_id_is_added_once(self):
        self.render_session()
        for description in ('first', 'second'):
            self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                        'tool_input': {'description': description},
                        'tool_response': {'backgroundTaskId': 'b1'}})
        self.assertEqual(len(self.read_state()['backgroundTasks']), 1)

    def test_async_agent_and_monitor_results_add_tasks(self):
        self.render_session()
        self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Agent',
                    'tool_input': {'description': 'research'},
                    'tool_response': {'isAsync': True, 'agentId': 'a1'}})
        self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Monitor',
                    'tool_response': {'taskId': 'm1'}})
        self.assertEqual(self.read_state()['backgroundTasks'], [
            {'id': 'a1', 'type': 'agent', 'description': 'research'},
            {'id': 'm1', 'type': 'monitor', 'description': ''},
        ])

    def write_transcript(self, *blocks):
        path = os.path.join(self.tmp, 'transcript.jsonl')
        with open(path, 'w', encoding='utf-8') as f:
            for block in blocks:
                f.write(json.dumps({'type': 'user', 'text': block}, ensure_ascii=False) + '\n')
        return path

    def seed_task(self):
        self.render_session()
        self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
                    'tool_response': {'backgroundTaskId': 't1'}})

    def test_completed_notification_drops_the_task(self):
        self.seed_task()
        transcript = self.write_transcript(
            '<task-notification>\n<task-id>t1</task-id>\n<status>completed</status>\n'
            '</task-notification>')
        r = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Read',
                        'tool_response': {}, 'transcript_path': transcript})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['backgroundTasks'], [])

    def test_a_notification_without_status_keeps_the_task(self):
        self.seed_task()
        transcript = self.write_transcript(
            '<task-notification>\n<task-id>t1</task-id>\n<event>monitor</event>\n'
            '</task-notification>')
        self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Read',
                    'tool_response': {}, 'transcript_path': transcript})
        self.assertEqual(self.read_state()['backgroundTasks'][0]['id'], 't1')

    def test_task_stop_removes_the_task(self):
        self.seed_task()
        r = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'TaskStop',
                        'tool_input': {'task_id': 't1'}, 'tool_response': {}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['backgroundTasks'], [])

    def test_tasks_without_an_id_are_not_dropped(self):
        self.render_session()
        self.event({'hook_event_name': 'Stop',
                    'background_tasks': [{'type': 'shell', 'description': 'x'}]})
        transcript = self.write_transcript(
            '<task-notification>\n<task-id>t1</task-id>\n<status>completed</status>\n'
            '</task-notification>')
        self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Read',
                    'tool_response': {}, 'transcript_path': transcript})
        self.assertEqual(self.read_state()['backgroundTasks'],
                         [{'type': 'shell', 'description': 'x'}])

    def test_a_new_prompt_drops_completed_tasks(self):
        self.seed_task()
        transcript = self.write_transcript(
            '<task-notification>\n<task-id>t1</task-id>\n<status>completed</status>\n'
            '</task-notification>')
        r = self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'next',
                        'transcript_path': transcript})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['backgroundTasks'], [])

    def test_stop_keeps_the_tail_of_the_last_reply(self):
        self.render_session()
        r = self.event({'hook_event_name': 'Stop',
                        'last_assistant_message': '정리하면 이렇습니다.\n\n## 물어볼 것\n'
                                                  '**이대로** 진행할까요?'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['replyTail'], '이대로 진행할까요?')

    def test_a_non_string_last_message_leaves_no_tail(self):
        self.render_session()
        for value in (7, {'a': 1}, None):
            with self.subTest(value=value):
                r = self.event({'hook_event_name': 'Stop', 'last_assistant_message': value})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIsNone(self.read_state()['replyTail'])

    def test_the_idle_prompt_notification_keeps_the_last_reply(self):
        """Stop 뒤에 오는 idle_prompt 알림이 값을 지우면 띠와 허브가 묻는 말을 잃는다."""
        self.render_session()
        self.event({'hook_event_name': 'Stop', 'last_assistant_message': '이대로 진행할까요?'})
        self.event({'hook_event_name': 'Notification', 'notification_type': 'idle_prompt'})
        self.assertEqual(self.read_state()['replyTail'], '이대로 진행할까요?')

    def test_a_new_prompt_drops_the_last_reply(self):
        self.render_session()
        self.event({'hook_event_name': 'Stop', 'last_assistant_message': '이대로 진행할까요?'})
        self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': '응 진행해'})
        self.assertNotIn('replyTail', self.read_state())

    def test_a_tool_use_drops_the_last_reply(self):
        self.render_session()
        self.event({'hook_event_name': 'Stop', 'last_assistant_message': '이대로 진행할까요?'})
        r = self.event({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('replyTail', self.read_state())

    def test_a_prompt_on_a_state_file_without_the_key_does_not_add_it(self):
        self.seed_session()
        self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'})
        self.assertNotIn('replyTail', self.read_state())

    def test_compact_counts_and_returns_context(self):
        self.render_session()
        r = self.event({'hook_event_name': 'SessionStart', 'source': 'compact'})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.read_state()['compactions']['count'], 1)
        note = json.loads(r.stdout)['hookSpecificOutput']
        self.assertEqual(note['hookEventName'], 'SessionStart')
        self.assertIn(self.data, note['additionalContext'])
        self.assertIn(self.out, note['additionalContext'])

    def test_session_start_without_compact_is_ignored(self):
        self.render_session()
        r = self.event({'hook_event_name': 'SessionStart', 'source': 'startup'})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '')
        self.assertEqual(self.read_state()['compactions']['count'], 0)

    def test_session_end_marks_ended(self):
        self.render_session()
        r = self.event({'hook_event_name': 'SessionEnd', 'reason': 'exit'})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.read_state()['status'], 'ended')

    def test_broken_stdin_exits_zero(self):
        self.render_session()
        r = self.event(None, raw='{not json')
        self.assertEqual(r.returncode, 0)
        r = self.event(None, raw='')
        self.assertEqual(r.returncode, 0)

    def test_stale_state_files_are_dropped(self):
        self.render_session()
        other = os.path.join(self.state_dir, 'old.json')
        with open(other, 'w', encoding='utf-8') as f:
            f.write('{}')
        old = time.time() - 8 * 24 * 3600
        os.utime(other, (old, old))
        self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'})
        self.assertFalse(os.path.exists(other))
        self.assertTrue(os.path.exists(os.path.join(self.state_dir, 's1.json')))

    def test_parent_traversal_id_is_ignored(self):
        outside = os.path.join(self.tmp, 'esc.json')
        with open(outside, 'w', encoding='utf-8') as f:
            f.write('{"x": 1}')
        self.render_session()
        r = run_state({'session_id': '../esc', 'hook_event_name': 'Stop'}, self.state_dir)
        self.assertEqual(r.returncode, 0)
        with open(outside, encoding='utf-8') as f:
            self.assertEqual(f.read(), '{"x": 1}')
        self.assertEqual(sorted(os.listdir(self.state_dir)), ['s1.json'])

    def test_off_marks_the_state_and_prints_the_session(self):
        self.render_session()
        r = run_off(self.state_dir, ['--session', 's1'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, 'off: s1\n')
        off_at = self.read_state()['offAt']
        self.assertIsInstance(off_at, str)
        self.assertIsNotNone(datetime.fromisoformat(off_at))
        self.assertEqual(self.out_payload()['live']['offAt'], off_at)

    def test_off_keeps_the_off_at_it_already_has(self):
        self.seed_session(offAt='2026-10-03T09:48:00.123+09:00')
        # 데이터 파일이 꺼진 시각보다 앞서야 재렌더가 그 표시를 지우지 않는다.
        old = datetime.fromisoformat('2026-10-03T09:00:00+09:00').timestamp()
        os.utime(self.data, (old, old))
        r = run_off(self.state_dir, ['--session', 's1'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['offAt'], '2026-10-03T09:48:00.123+09:00')

    def test_off_without_a_state_file_prints_none(self):
        r = run_off(self.state_dir, ['--session', 'ghost'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, 'off: none\n')

    def test_off_takes_the_session_from_the_environment(self):
        self.render_session()
        r = run_off(self.state_dir, env_extra={'CLAUDE_CODE_SESSION_ID': 's1'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, 'off: s1\n')
        self.assertIn('offAt', self.read_state())

    def test_off_without_a_session_id_exits_1(self):
        r = run_off(self.state_dir)
        self.assertEqual(r.returncode, 1)
        self.assertIn('세션 id', r.stderr)

    def test_off_survives_the_hook_events_that_follow(self):
        """`offAt` 은 status 밖에 있어, 뒤이은 이벤트의 apply_event 가 덮어쓰지 않는다."""
        self.render_session()
        run_off(self.state_dir, ['--session', 's1'])
        off_at = self.read_state()['offAt']
        events = (
            {'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
            {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'duration_ms': 1200},
            {'hook_event_name': 'Stop', 'background_tasks': []},
            {'hook_event_name': 'Notification', 'notification_type': 'idle_prompt'},
            {'hook_event_name': 'SessionEnd', 'reason': 'exit'},
        )
        for payload in events:
            with self.subTest(event=payload['hook_event_name']):
                r = self.event(payload)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(self.read_state()['offAt'], off_at)

    def test_the_same_event_twice_leaves_the_same_state(self):
        """플러그인 훅과 settings.json 훅이 함께 있으면 같은 이벤트가 두 번 들어온다."""
        self.render_session()
        events = (
            {'hook_event_name': 'Notification', 'notification_type': 'permission_prompt',
             'message': 'm'},
            {'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
            {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'duration_ms': 1200},
            {'hook_event_name': 'Stop',
             'background_tasks': [{'type': 'shell', 'description': 'x'}]},
            {'hook_event_name': 'SessionStart', 'source': 'compact'},
            {'hook_event_name': 'SessionEnd', 'reason': 'exit'},
        )
        path = os.path.join(self.state_dir, 's1.json')
        for payload in events:
            with self.subTest(event=payload['hook_event_name']):
                self.event(payload)
                once = self.read_state()
                written = os.stat(path).st_mtime_ns
                second = self.event(payload)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertEqual(self.read_state(), once)
                # 두 번째 이벤트는 상태 파일을 다시 쓰지 않는다. 시각이 초 단위라 내용만
                # 보면 같은 초 안의 두 번이 구별되지 않으므로, 쓴 흔적까지 본다.
                self.assertEqual(os.stat(path).st_mtime_ns, written)

    def test_a_repeated_compact_counts_once(self):
        self.render_session()
        compact = {'hook_event_name': 'SessionStart', 'source': 'compact'}
        first = self.event(compact)
        self.assertEqual(self.read_state()['compactions']['count'], 1)
        self.assertIn('additionalContext', first.stdout)

        second = self.event(compact)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout, '')
        self.assertEqual(self.read_state()['compactions']['count'], 1)

        # 다른 이벤트가 끼면 다음 압축은 새 이벤트로 센다.
        self.event({'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'})
        self.event(compact)
        self.assertEqual(self.read_state()['compactions']['count'], 2)

    def test_compact_in_an_off_session_carries_no_context(self):
        """꺼진 세션에 갱신 지시를 넣으면 모델이 데이터를 다시 써 off 가 풀린다."""
        self.render_session()
        run_off(self.state_dir, ['--session', 's1'])
        off_at = self.read_state()['offAt']
        r = self.event({'hook_event_name': 'SessionStart', 'source': 'compact'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn('additionalContext', r.stdout)
        state = self.read_state()
        self.assertEqual(state['compactions']['count'], 1)
        self.assertEqual(state['offAt'], off_at)


class PlaceOfTest(unittest.TestCase):
    """hub.place_of 가 .git 과 HEAD 만 읽어 저장소·워크트리를 알아내는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-place-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def checkout(self, path, head='ref: refs/heads/main'):
        """본 체크아웃 하나. .git 디렉터리와 HEAD 만 둔다."""
        os.makedirs(os.path.join(path, '.git'), exist_ok=True)
        with open(os.path.join(path, '.git', 'HEAD'), 'w', encoding='utf-8') as f:
            f.write(head + '\n')
        return path

    def worktree(self, path, git_dir, head='ref: refs/heads/feat/CAS-123', commondir='../..'):
        """연결된 워크트리 하나. .git 파일이 gitdir 를 가리킨다."""
        os.makedirs(path, exist_ok=True)
        os.makedirs(git_dir, exist_ok=True)
        with open(os.path.join(path, '.git'), 'w', encoding='utf-8') as f:
            f.write('gitdir: ' + git_dir + '\n')
        with open(os.path.join(git_dir, 'HEAD'), 'w', encoding='utf-8') as f:
            f.write(head + '\n')
        with open(os.path.join(git_dir, 'commondir'), 'w', encoding='utf-8') as f:
            f.write(commondir + '\n')
        return path

    def test_a_checkout_uses_its_own_directory_name_and_branch(self):
        repo = self.checkout(os.path.join(self.tmp, 'shop-api'))
        self.assertEqual(run_place_of(repo),
                         {'label': 'shop-api', 'branch': 'main', 'path': repo})

    def test_a_subdirectory_finds_the_checkout_above_it(self):
        repo = self.checkout(os.path.join(self.tmp, 'shop-api'))
        sub = os.path.join(repo, 'src', 'deep')
        os.makedirs(sub)
        self.assertEqual(run_place_of(sub)['label'], 'shop-api')

    def test_a_worktree_beside_the_checkout_is_named_after_itself(self):
        main = self.checkout(os.path.join(self.tmp, 'msa'))
        wt = self.worktree(os.path.join(self.tmp, 'msa-CAS-123'),
                           os.path.join(main, '.git', 'worktrees', 'msa-CAS-123'))
        self.assertEqual(run_place_of(wt),
                         {'label': 'msa-CAS-123', 'branch': 'feat/CAS-123', 'path': wt})

    def test_a_worktree_elsewhere_names_the_one_it_came_from(self):
        main = self.checkout(os.path.join(self.tmp, 'msa'))
        wt = self.worktree(os.path.join(self.tmp, 'workspaces', 'msa-cconsole', 'CAS-998'),
                           os.path.join(main, '.git', 'worktrees', 'CAS-998'))
        self.assertEqual(run_place_of(wt)['label'], 'msa-cconsole/CAS-998')

    def test_a_claude_worktree_names_the_repository_too(self):
        main = self.checkout(os.path.join(self.tmp, 'shop-api'))
        wt = self.worktree(os.path.join(main, '.claude', 'worktrees', 'calm-waves'),
                           os.path.join(main, '.git', 'worktrees', 'calm-waves'))
        self.assertEqual(run_place_of(wt)['label'], 'shop-api/calm-waves')

    def test_a_detached_head_has_no_branch(self):
        repo = self.checkout(os.path.join(self.tmp, 'shop-api'), head='9a1b2c3d4e5f')
        self.assertEqual(run_place_of(repo),
                         {'label': 'shop-api', 'branch': None, 'path': repo})

    def test_a_relative_gitdir_is_read_from_the_worktree(self):
        main = self.checkout(os.path.join(self.tmp, 'msa'))
        wt = self.worktree(os.path.join(self.tmp, 'msa-CAS-123'),
                           os.path.join(main, '.git', 'worktrees', 'msa-CAS-123'))
        with open(os.path.join(wt, '.git'), 'w', encoding='utf-8') as f:
            f.write('gitdir: ../msa/.git/worktrees/msa-CAS-123\n')
        self.assertEqual(run_place_of(wt)['label'], 'msa-CAS-123')

    def test_a_broken_git_file_falls_back_to_the_directory_name(self):
        root = os.path.join(self.tmp, 'broken')
        os.makedirs(root)
        with open(os.path.join(root, '.git'), 'w', encoding='utf-8') as f:
            f.write('nonsense\n')
        self.assertEqual(run_place_of(root),
                         {'label': 'broken', 'branch': None, 'path': root})

    def test_a_path_without_git_uses_its_own_directory_name(self):
        plain = os.path.join(self.tmp, 'plain')
        os.makedirs(plain)
        self.assertEqual(run_place_of(plain),
                         {'label': 'plain', 'branch': None, 'path': plain})

    def test_a_missing_path_still_names_what_it_would_be(self):
        gone = os.path.join(self.tmp, 'gone', 'deep')
        self.assertEqual(run_place_of(gone),
                         {'label': 'deep', 'branch': None, 'path': gone})

    def test_a_path_under_home_is_shortened(self):
        home = os.path.join(self.tmp, 'me')
        repo = self.checkout(os.path.join(home, 'shop-api'))
        place = run_place_of(repo, env_extra={'HOME': home})
        self.assertEqual(place['path'], '~/shop-api')
        self.assertEqual(place['label'], 'shop-api')

    def test_a_relative_or_missing_cwd_gives_nothing(self):
        for value in ('src/app', '', None, 7):
            with self.subTest(value=value):
                self.assertIsNone(run_place_of(value))


class HubTest(unittest.TestCase):
    """hub.py 가 상태 파일을 버킷으로 나눠 허브 페이지를 쓰는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-hub-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        os.makedirs(self.state_dir)
        self.hub = os.path.join(self.tmp, 'hub.html')

    def write_state(self, session, status, since, updated, lang='ko', out=None,
                    hooked=True, all_done=False, view=None, page=None, off_at=None):
        path = out or os.path.join(self.tmp, session + '.html')
        # 페이지 링크는 파일이 실제로 있을 때만 걸린다. page=False 는 아직 쓰지 않은 세션이다.
        if page is None:
            page = True
        if page:
            with open(path, 'w', encoding='utf-8') as f:
                f.write('<html></html>')
        state = {
            'sessionId': session,
            'out': path,
            'view': view,
            'status': status,
            'since': since,
            'updatedAt': updated,
            'message': None,
            'lastTool': None,
            'backgroundTasks': [],
            'compactions': {'count': 0, 'lastAt': None},
            'cwd': '/tmp',
            'summary': {
                'title': session + ' 제목', 'key': session.upper(), 'keyHref': None, 'lang': lang,
                'updated': None, 'counts': {'done': 1, 'now': 0, 'side': 0, 'left': 1, 'blocked': 0},
                'total': 2, 'states': ['done', 'left'], 'nowLabel': None,
                'eta': None, 'etaCalibrated': None, 'renderedAt': updated,
                'hooked': hooked, 'allDone': all_done,
            },
        }
        if off_at is not None:
            state['offAt'] = off_at
        with open(os.path.join(self.state_dir, session + '.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)

    def write_raw(self, session, text):
        with open(os.path.join(self.state_dir, session + '.json'), 'w', encoding='utf-8') as f:
            f.write(text)

    def run_hub(self, **kwargs):
        extra = {'DEADHD_NOW': FIXED_NOW}
        extra.update(kwargs.pop('env_extra', {}) or {})
        return run_hub(self.state_dir, self.hub, env_extra=extra, **kwargs)

    def page(self, **kwargs):
        r = self.run_hub(**kwargs)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'rendered: ' + self.hub)
        with open(self.hub, encoding='utf-8') as f:
            return f.read()

    def sessions(self, **kwargs):
        return parse_block(hub_data_block(self.page(**kwargs)))['sessions']

    def test_sessions_are_bucketed_and_sorted(self):
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW)
        self.write_state('b', 'waiting_permission', '2026-10-03T09:40:00+09:00', FIXED_NOW)
        self.write_state('c', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW)
        self.write_state('d', 'ended', '2026-10-03T09:20:00+09:00', FIXED_NOW)
        self.write_state('e', 'idle', '2026-10-03T09:10:00+09:00', '2026-10-01T10:00:00+09:00')
        self.write_raw('f', '{}')
        self.write_raw('g', '{not json')

        sessions = self.sessions()
        self.assertEqual([s['sessionId'] for s in sessions], ['b', 'a', 'c', 'd', 'e'])
        self.assertEqual([s['bucket'] for s in sessions], ['wait', 'idle', 'working', 'ended', 'stale'])
        self.assertEqual(sessions[0]['href'], 'file://' + os.path.join(self.tmp, 'b.html'))

    def test_servable_page_becomes_an_http_href(self):
        root = os.path.join(self.tmp, 'serve')
        os.makedirs(root)
        port = free_port()
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         out=os.path.join(root, 'deadhd-a.html'))
        sessions = self.sessions(env_extra={'DEADHD_SERVE_ROOT': root, 'DEADHD_PORT': str(port)})
        self.assertEqual(sessions[0]['href'], 'http://127.0.0.1:%d/deadhd-a.html' % port)

    def test_page_outside_the_serve_root_keeps_the_file_url(self):
        out = os.path.join(self.tmp, 'deadhd-a.html')
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW, out=out)
        self.assertEqual(self.sessions(env_extra={'DEADHD_PORT': str(free_port())})[0]['href'],
                         'file://' + out)

    def test_session_without_a_page_has_no_link_and_names_its_view(self):
        self.write_state('a', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW, view='band', page=False)
        sessions = self.sessions()
        self.assertIsNone(sessions[0]['href'])
        self.assertEqual(sessions[0]['view'], 'band')

    def test_session_with_a_page_keeps_its_link_and_names_no_view(self):
        self.write_state('a', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW, view='band')
        sessions = self.sessions()
        self.assertEqual(sessions[0]['href'], 'file://' + os.path.join(self.tmp, 'a.html'))
        self.assertIsNone(sessions[0]['view'])

    def test_html_session_without_a_page_is_named(self):
        self.write_state('a', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW, view='html', page=False)
        sessions = self.sessions()
        self.assertIsNone(sessions[0]['href'])
        self.assertEqual(sessions[0]['view'], 'html')

    def test_a_view_outside_the_lines_names_nothing(self):
        self.write_state('a', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW, view='paper', page=False)
        self.assertIsNone(self.sessions()[0]['view'])

    def test_recently_moved_tool_is_stalled(self):
        self.write_state('a', 'working', '2026-10-03T09:00:00+09:00', FIXED_NOW)
        path = os.path.join(self.state_dir, 'a.json')
        with open(path, encoding='utf-8') as f:
            state = json.load(f)
        state['lastTool'] = {'name': 'Bash', 'at': '2026-10-03T09:49:00+09:00', 'durationMs': None}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['stall'])

    def test_missing_state_dir_writes_empty_page(self):
        shutil.rmtree(self.state_dir)
        html = self.page()
        self.assertEqual(parse_block(hub_data_block(html))['sessions'], [])
        self.assertIn('<title>deadhd 허브</title>', html)

    def test_all_english_sessions_switch_page_language(self):
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW, lang='en')
        self.write_state('b', 'idle', '2026-10-03T09:40:00+09:00', FIXED_NOW, lang='en')
        html = self.page()
        self.assertEqual(html_tag(html), '<html lang="en">')
        self.assertIn('<title>deadhd hub</title>', html)

        self.write_state('b', 'idle', '2026-10-03T09:40:00+09:00', FIXED_NOW)
        self.assertEqual(html_tag(self.page()), '<html lang="ko">')

    def test_theme_and_font_flags_set_html_attributes(self):
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW)
        html = self.page(theme='ink', font='do-hyeon')
        self.assertEqual(html_tag(html), '<html lang="ko" data-theme="ink" data-font="do-hyeon">')
        self.assertIn(':root[data-theme="ink"]', html)

    def test_output_path_argument_beats_default(self):
        out = os.path.join(self.tmp, 'other.html')
        r = run_hub(self.state_dir, self.hub, out=out, env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'rendered: ' + out)
        self.assertTrue(os.path.exists(out))
        self.assertFalse(os.path.exists(self.hub))

    def test_unhooked_finished_session_buckets_as_done(self):
        self.write_state('a', 'working', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         hooked=False, all_done=True)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['done'])

    def test_unhooked_unfinished_session_buckets_as_untracked(self):
        self.write_state('a', 'working', '2026-10-03T09:50:00+09:00', FIXED_NOW, hooked=False)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['untracked'])

    def test_old_untracked_and_done_sessions_are_stale(self):
        old = '2026-08-29T10:00:00+09:00'
        self.write_state('u', 'working', '2026-08-29T09:50:00+09:00', old, hooked=False)
        self.write_state('d', 'working', '2026-08-29T09:40:00+09:00', old,
                         hooked=False, all_done=True)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['stale', 'stale'])

    def test_hooked_finished_session_buckets_as_done_regardless_of_status(self):
        self.write_state('a', 'working', '2026-10-03T09:50:00+09:00', FIXED_NOW, all_done=True)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['done'])

    def test_untracked_and_done_sort_before_ended(self):
        self.write_state('u', 'working', '2026-10-03T09:50:00+09:00', FIXED_NOW, hooked=False)
        self.write_state('d', 'working', '2026-10-03T09:40:00+09:00', FIXED_NOW,
                         hooked=False, all_done=True)
        self.write_state('e', 'ended', '2026-10-03T09:30:00+09:00', FIXED_NOW)
        self.assertEqual([s['bucket'] for s in self.sessions()], ['untracked', 'done', 'ended'])

    def test_an_off_session_buckets_as_off(self):
        self.write_state('a', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         off_at='2026-10-03T09:55:00+09:00')
        sessions = self.sessions()
        self.assertEqual([s['bucket'] for s in sessions], ['off'])
        self.assertEqual(sessions[0]['offAt'], '2026-10-03T09:55:00+09:00')

    def test_ended_beats_off(self):
        self.write_state('a', 'ended', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         off_at='2026-10-03T09:55:00+09:00')
        self.assertEqual([s['bucket'] for s in self.sessions()], ['ended'])

    def test_off_sorts_between_done_and_ended(self):
        self.write_state('d', 'working', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         hooked=False, all_done=True)
        self.write_state('o', 'working', '2026-10-03T09:40:00+09:00', FIXED_NOW,
                         off_at='2026-10-03T09:45:00+09:00')
        self.write_state('x', 'ended', '2026-10-03T09:30:00+09:00', FIXED_NOW)
        self.write_state('s', 'idle', '2026-10-03T09:10:00+09:00', '2026-10-01T10:00:00+09:00')
        self.assertEqual([s['bucket'] for s in self.sessions()], ['done', 'off', 'ended', 'stale'])

    def clean(self, **kwargs):
        extra = {'DEADHD_NOW': FIXED_NOW}
        extra.update(kwargs.pop('env_extra', {}) or {})
        return run_hub(self.state_dir, self.hub, env_extra=extra, clean=True, **kwargs)

    def test_clean_removes_only_the_state_files_it_folds_away(self):
        self.write_state('o', 'idle', '2026-10-03T09:50:00+09:00', FIXED_NOW,
                         off_at='2026-10-03T09:55:00+09:00')
        self.write_state('e', 'ended', '2026-10-03T09:40:00+09:00', FIXED_NOW)
        self.write_state('s', 'idle', '2026-10-03T09:10:00+09:00', '2026-10-01T10:00:00+09:00')
        self.write_state('w', 'working', '2026-10-03T09:30:00+09:00', FIXED_NOW)
        self.write_state('i', 'idle', '2026-10-03T09:20:00+09:00', FIXED_NOW)
        self.write_state('d', 'working', '2026-10-03T09:00:00+09:00', FIXED_NOW,
                         hooked=False, all_done=True)
        self.write_raw('f', '{}')
        self.write_raw('g', '{not json')

        r = self.clean()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['cleaned: 3', 'rendered: ' + self.hub])
        self.assertEqual(sorted(os.listdir(self.state_dir)),
                         ['d.json', 'f.json', 'g.json', 'i.json', 'w.json'])
        # 지운 세션의 데이터 JSON 과 페이지 HTML 은 남는다.
        for name in ('o', 'e', 's'):
            self.assertTrue(os.path.exists(os.path.join(self.tmp, name + '.html')), name)

    def test_clean_keeps_the_hub_and_honours_the_other_flags(self):
        self.write_state('e', 'ended', '2026-10-03T09:40:00+09:00', FIXED_NOW)
        out = os.path.join(self.tmp, 'other.html')
        r = self.clean(theme='ink', out=out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), ['cleaned: 1', 'rendered: ' + out])
        html = open(out, encoding='utf-8').read()
        self.assertEqual(html_tag(html), '<html lang="ko" data-theme="ink">')

    def test_a_cleaned_session_does_not_come_back_from_its_hooks(self):
        self.write_state('e', 'ended', '2026-10-03T09:40:00+09:00', FIXED_NOW)
        self.clean()
        path = os.path.join(self.state_dir, 'e.json')
        self.assertFalse(os.path.exists(path))
        r = run_state({'session_id': 'e', 'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
                      self.state_dir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(os.listdir(self.state_dir), [])

    def test_unknown_theme_exits_1(self):
        r = self.run_hub(theme='nope')
        self.assertEqual(r.returncode, 1)
        self.assertIn('nope', r.stderr)


class HubPageTest(unittest.TestCase):
    """허브 템플릿이 세션을 타일과 접힌 목록으로 그리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-hub-dom-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        os.makedirs(self.state_dir)
        self.hub = os.path.join(self.tmp, 'hub.html')

    def write_state(self, session, status, since, title, lang='ko', tool_at=None,
                    key_href='https://x.test/SHOP-1', hooked=True, all_done=False,
                    view=None, page=True, states=('done', 'done', 'done', 'now', 'left'), message=None,
                    off_at=None, cwd=None, reply_tail=None):
        path = os.path.join(self.tmp, session + '.html')
        if page:
            with open(path, 'w', encoding='utf-8') as f:
                f.write('<html></html>')
        state = {
            'sessionId': session,
            'out': path,
            'view': view,
            'status': status,
            'since': since,
            'updatedAt': FIXED_NOW,
            'message': message if message is not None else (
                'Bash 권한' if status == 'waiting_permission' else None),
            'lastTool': {'name': 'Bash', 'at': tool_at, 'durationMs': None} if tool_at else None,
            'backgroundTasks': [],
            'compactions': {'count': 0, 'lastAt': None},
            'cwd': cwd,
            'summary': {
                'title': title, 'key': 'SHOP-1', 'keyHref': key_href, 'lang': lang,
                'updated': None, 'counts': {'done': 3, 'now': 1, 'side': 0, 'left': 1, 'blocked': 0},
                'total': 5, 'states': list(states), 'nowLabel': '배포 검증',
                'eta': '2026-10-03T10:30:00+09:00', 'etaCalibrated': '2026-10-03T10:48:00+09:00',
                'renderedAt': FIXED_NOW, 'hooked': hooked, 'allDone': all_done,
            },
        }
        if off_at is not None:
            state['offAt'] = off_at
        if reply_tail is not None:
            state['replyTail'] = reply_tail
        with open(os.path.join(self.state_dir, session + '.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)

    def harness(self, theme=None, font=None, storage=None, focusin=None):
        r = run_hub(self.state_dir, self.hub, theme=theme, font=font,
                    env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.hub, encoding='utf-8') as f:
            return run_hub_harness(f.read(), fixed_now=FIXED_NOW, storage=storage, focusin=focusin)

    def dom(self, theme=None, font=None):
        return self.harness(theme=theme, font=font)['nodes']

    def tiles(self, nodes, grid):
        return [n for n in iter_nodes(nodes[grid]) if 'tile' in (n.get('cls') or '').split()]

    def texts(self, node, cls):
        return [n['text'] for n in iter_nodes(node) if cls in (n.get('cls') or '').split()]

    def test_tile_without_a_page_names_the_view_and_has_no_link(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '밴드 세션',
                         view='band', page=False)
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        self.assertIsNone(tile.get('href'))
        self.assertEqual(self.texts(tile, 'tile-view'), ['밴드'])

    def test_html_session_without_a_page_names_it(self):
        self.write_state('h', 'working', '2026-10-03T09:30:00+09:00', '페이지 없는 세션',
                         view='html', page=False)
        tile = self.tiles(self.dom(), 'workGrid')[0]
        self.assertIsNone(tile.get('href'))
        self.assertEqual(self.texts(tile, 'tile-view'), ['페이지 없음'])

    def test_html_session_without_a_page_names_it_in_english(self):
        self.write_state('h', 'working', '2026-10-03T09:30:00+09:00', 'Page-less session',
                         lang='en', view='html', page=False)
        tile = self.tiles(self.dom(), 'workGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-view'), ['no page yet'])

    def test_legend_lists_the_strip_states(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션')
        legend = self.dom()['legend']
        self.assertNotIn('hidden', legend)
        self.assertEqual([n.get('cls') for n in iter_nodes(legend) if 'dot' in (n.get('cls') or '').split()],
                         ['dot done', 'dot now', 'dot side', 'dot left', 'dot blocked'])
        self.assertEqual([n['text'] for n in legend['kids']], ['완료', '진행', '병행', '남음', '막힘'])

    def test_legend_follows_the_language(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', 'Waiting session', lang='en')
        legend = self.dom()['legend']
        self.assertEqual([n['text'] for n in legend['kids']],
                         ['Done', 'Now', 'Parallel', 'Left', 'Blocked'])

    def test_legend_is_hidden_without_a_dot_strip(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션', states=())
        self.assertEqual(self.dom()['legend']['hidden'], True)

    def test_engine_permission_message_is_shown_in_korean(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션',
                         message='Claude needs your permission to use Bash')
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-sub'), ['Bash 사용 승인 요청'])

    def test_focus_on_a_tile_is_remembered_with_the_session_id(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션')
        result = self.harness(focusin={'cls': 'tile'})
        self.assertEqual(json.loads(result['storage']['deadhd-hub:focus']),
                         {'key': 'tile:w', 'at': FIXED_NOW_MS})

    def test_tile_with_a_page_names_no_view(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '페이지 세션',
                         view='band')
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        self.assertEqual(tile['href'], 'file://' + os.path.join(self.tmp, 'w.html'))
        self.assertEqual(self.texts(tile, 'tile-view'), [])

    def test_wait_tile_shows_badge_and_eta(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '상담 봇 검색 근거 등급 도입')
        nodes = self.dom()
        tile = self.tiles(nodes, 'waitGrid')[0]
        self.assertEqual(tile['href'], 'file://' + os.path.join(self.tmp, 'w.html'))
        self.assertEqual(self.texts(tile, 'badge'), ['권한 승인 대기 · 12분째'])
        self.assertEqual(self.texts(tile, 'tile-count'), ['3/5'])
        self.assertEqual(self.texts(tile, 'tile-now'), ['지금 · 배포 검증'])
        self.assertEqual(self.texts(tile, 'raw'), ['10:30'])
        self.assertEqual(self.texts(tile, 'tile-sub'), ['Bash 권한'])
        self.assertEqual(self.texts(tile, 'tile-key'), ['SHOP-1'])
        self.assertEqual([n['cls'] for n in iter_nodes(tile) if 'dot' in (n.get('cls') or '').split()],
                         ['dot done', 'dot done', 'dot done', 'dot now', 'dot left'])

    def test_tiles_are_ordered_wait_idle_working_and_ended_folds(self):
        self.write_state('i', 'idle', '2026-10-03T09:50:00+09:00', '입력 대기 세션')
        self.write_state('w', 'waiting_permission', '2026-10-03T09:40:00+09:00', '기다리는 세션')
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션')
        self.write_state('e', 'ended', '2026-10-03T09:20:00+09:00', '끝난 세션')
        nodes = self.dom()
        self.assertEqual(self.texts(nodes['waitGrid'], 'tile-title'),
                         ['기다리는 세션', '입력 대기 세션'])
        self.assertEqual(self.texts(nodes['workGrid'], 'tile-title'), ['작업 중 세션'])
        self.assertEqual(self.texts(nodes['endedList'], 'e-title'), ['끝난 세션'])
        self.assertNotIn('hidden', nodes['sec-ended'])
        self.assertNotIn('hidden', nodes['sec-wait'])
        self.assertEqual(nodes['h1']['text'], '세션 4 · 나를 기다리는 세션 2')
        self.assertIn('승인 대기 1', nodes['sub']['text'])
        self.assertIn('입력 대기 1', nodes['sub']['text'])
        self.assertIn('작업 중 1', nodes['sub']['text'])
        self.assertIn('종료 1', nodes['sub']['text'])

    def test_done_and_untracked_tiles(self):
        self.write_state('d', 'working', '2026-10-03T09:50:00+09:00', '완료 세션',
                         hooked=False, all_done=True)
        self.write_state('u', 'working', '2026-10-03T09:40:00+09:00', '훅 없는 세션', hooked=False)
        nodes = self.dom()
        self.assertEqual(nodes['doneHead']['text'], '완료된 세션')
        self.assertNotIn('hidden', nodes['sec-done'])
        self.assertEqual(self.texts(self.tiles(nodes, 'doneGrid')[0], 'badge'), ['완료 · 갱신 10:00'])
        self.assertEqual(self.texts(self.tiles(nodes, 'workGrid')[0], 'badge'),
                         ['훅 없음 · 갱신 10:00'])
        self.assertIn('완료 1', nodes['sub']['text'])
        self.assertIn('훅 없음 1', nodes['sub']['text'])
        self.assertEqual(nodes['h1']['text'], '세션 2 · 나를 기다리는 세션 0')

    def test_off_session_folds_into_the_ended_list(self):
        self.write_state('o', 'working', '2026-10-03T09:30:00+09:00', '꺼진 세션',
                         off_at='2026-10-03T09:55:00+09:00')
        nodes = self.dom()
        self.assertEqual(self.texts(nodes['endedList'], 'e-title'), ['꺼진 세션'])
        self.assertTrue(self.texts(nodes['endedList'], 'e-upd')[0].startswith('갱신 끔 '))
        self.assertEqual(self.tiles(nodes, 'workGrid'), [])
        self.assertIn('꺼짐 1', nodes['sub']['text'])
        self.assertNotIn('hidden', nodes['sec-ended'])

    def test_ended_session_with_an_off_mark_is_listed_as_ended(self):
        self.write_state('x', 'ended', '2026-10-03T09:30:00+09:00', '끝난 세션',
                         off_at='2026-10-03T09:55:00+09:00')
        nodes = self.dom()
        self.assertEqual(self.texts(nodes['endedList'], 'e-title'), ['끝난 세션'])
        self.assertFalse(self.texts(nodes['endedList'], 'e-upd')[0].startswith('갱신 끔 '))
        self.assertIn('종료 1', nodes['sub']['text'])
        self.assertNotIn('꺼짐', nodes['sub']['text'])

    def test_sections_without_sessions_are_hidden(self):
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션')
        nodes = self.dom()
        self.assertEqual(nodes['sec-wait']['hidden'], True)
        self.assertEqual(nodes['sec-done']['hidden'], True)
        self.assertEqual(nodes['sec-ended']['hidden'], True)
        self.assertNotIn('hidden', nodes['sec-working'])

    def test_empty_page_shows_the_sentence(self):
        nodes = self.dom()
        self.assertIn('아직 세션이 없어요', nodes['emptyText']['text'])
        self.assertNotIn('hidden', nodes['empty'])
        self.assertEqual(nodes['h1']['text'], '세션 0 · 나를 기다리는 세션 0')

    def test_english_labels(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', 'Waiting session', lang='en')
        nodes = self.dom()
        self.assertEqual(nodes['eyebrowText']['text'], 'deadhd hub')
        self.assertEqual(self.texts(self.tiles(nodes, 'waitGrid')[0], 'badge'),
                         ['Waiting for permission · for 12m'])
        self.assertEqual(nodes['waitHead']['text'], 'Waiting for you')

    def test_working_tile_shows_the_last_tool(self):
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션',
                         tool_at='2026-10-03T09:58:00+09:00')
        nodes = self.dom()
        tile = self.tiles(nodes, 'workGrid')[0]
        self.assertEqual(self.texts(tile, 'badge'), ['작업 중 · 2분 전'])
        self.assertEqual(self.texts(tile, 'tile-sub'), ['Bash'])

    def test_stalled_working_waits_in_the_first_section(self):
        self.write_state('k', 'working', '2026-10-03T09:00:00+09:00', '멈춘 세션',
                         tool_at='2026-10-03T09:49:00+09:00')
        nodes = self.dom()
        self.assertEqual(self.texts(nodes['waitGrid'], 'badge'), ['신호 없음 · 11분째'])
        self.assertIn('hidden', nodes['sec-working'])

    def test_ink_theme_marks_the_wait_tile(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션')
        nodes = self.dom(theme='ink')
        self.assertEqual(self.tiles(nodes, 'waitGrid')[0]['cls'], 'tile tile-wait')

    def key_links(self, tile):
        chip = [k for k in tile.get('kids', ()) if 'tile-key' in (k.get('cls') or '').split()][0]
        return [k for k in chip.get('kids', ()) if k['t'] == 'A']

    def test_http_key_href_becomes_a_link(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션')
        nodes = self.dom()
        self.assertEqual([l['href'] for l in self.key_links(self.tiles(nodes, 'waitGrid')[0])],
                         ['https://x.test/SHOP-1'])

    def test_key_href_outside_http_stays_a_plain_chip(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션',
                         key_href='javascript:alert(1)')
        nodes = self.dom()
        tile = self.tiles(nodes, 'waitGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-key'), ['SHOP-1'])
        self.assertEqual(self.key_links(tile), [])

    def checkout(self, name, head='ref: refs/heads/main'):
        """place 가 붙는 세션을 만들려면 cwd 아래에 .git 이 있어야 한다."""
        root = os.path.join(self.tmp, name)
        os.makedirs(os.path.join(root, '.git'))
        with open(os.path.join(root, '.git', 'HEAD'), 'w', encoding='utf-8') as f:
            f.write(head + '\n')
        return root

    def chips(self, node, cls):
        return [n for n in iter_nodes(node) if cls in (n.get('cls') or '').split()]

    def test_tile_names_the_place_and_branch(self):
        repo = self.checkout('shop-api')
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션', cwd=repo)
        tile = self.tiles(self.dom(), 'workGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-place'), ['shop-api · main'])
        self.assertEqual(self.chips(tile, 'tile-place')[0]['attrs']['title'], repo)

    def test_tile_place_without_a_branch_has_no_separator(self):
        repo = self.checkout('shop-api', head='9a1b2c3d4e5f')
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션', cwd=repo)
        self.assertEqual(self.texts(self.tiles(self.dom(), 'workGrid')[0], 'tile-place'),
                         ['shop-api'])

    def test_a_session_without_a_place_has_no_chip(self):
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션')
        self.assertEqual(self.texts(self.tiles(self.dom(), 'workGrid')[0], 'tile-place'), [])

    def test_ended_row_names_the_place_too(self):
        repo = self.checkout('shop-api')
        self.write_state('x', 'ended', '2026-10-03T09:20:00+09:00', '끝난 세션', cwd=repo)
        row = self.dom()['endedList']
        self.assertEqual(self.texts(row, 'e-place'), ['shop-api · main'])
        self.assertEqual(self.chips(row, 'e-place')[0]['attrs']['title'], repo)

    def test_idle_tile_quotes_the_tail_of_the_last_reply(self):
        self.write_state('i', 'idle', '2026-10-03T09:50:00+09:00', '입력 대기 세션',
                         reply_tail='이대로 진행할까요?')
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-ask'), ['“이대로 진행할까요?”'])

    def test_a_working_tile_shows_no_last_reply(self):
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션',
                         reply_tail='이대로 진행할까요?')
        self.assertEqual(self.texts(self.tiles(self.dom(), 'workGrid')[0], 'tile-ask'), [])

    def test_an_idle_tile_without_a_tail_shows_no_last_reply(self):
        self.write_state('i', 'idle', '2026-10-03T09:50:00+09:00', '입력 대기 세션')
        self.assertEqual(self.texts(self.tiles(self.dom(), 'waitGrid')[0], 'tile-ask'), [])

    def test_the_new_elements_land_in_their_places(self):
        repo = self.checkout('shop-api')
        self.write_state('i', 'idle', '2026-10-03T09:50:00+09:00', '입력 대기 세션',
                         cwd=repo, reply_tail='이대로 진행할까요?')
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        classes = [k.get('cls') for k in tile['kids']]
        self.assertLess(classes.index('tile-title'), classes.index('tile-place mono'))
        self.assertLess(classes.index('tile-place mono'), classes.index('tile-key mono'))
        self.assertLess(classes.index('tile-main'), classes.index('tile-ask'))

    def test_a_session_with_neither_place_nor_tail_gets_no_new_element(self):
        self.write_state('k', 'working', '2026-10-03T09:30:00+09:00', '작업 중 세션',
                         tool_at='2026-10-03T09:58:00+09:00')
        tile = self.tiles(self.dom(), 'workGrid')[0]
        self.assertEqual([k.get('cls') for k in tile['kids']],
                         ['tile-top', 'tile-title', 'tile-key mono', 'strip', 'tile-main',
                          'tile-sub mono'])

    def test_a_reply_tail_with_markup_stays_text(self):
        self.write_state('i', 'idle', '2026-10-03T09:50:00+09:00', '입력 대기 세션',
                         reply_tail='<script>alert(1)</script> 끝')
        tile = self.tiles(self.dom(), 'waitGrid')[0]
        self.assertEqual(self.texts(tile, 'tile-ask'), ['“<script>alert(1)</script> 끝”'])

    def test_tile_opens_in_the_same_tab(self):
        self.write_state('w', 'waiting_permission', '2026-10-03T09:48:00+09:00', '기다리는 세션')
        nodes = self.dom()
        tile = self.tiles(nodes, 'waitGrid')[0]
        self.assertNotIn('target', tile.get('attrs') or {})
        self.assertNotIn('rel', tile.get('attrs') or {})


class SessionIdValidationTest(unittest.TestCase):
    """state.valid_session_id 가 경로를 벗어나는 값을 막는지 확인한다."""

    def test_valid_ids(self):
        for value in ('abc-123_x.y', '20684f98-14a3-46ef-a83d-c281d90ea44b'):
            with self.subTest(value=value):
                self.assertTrue(VALID_SESSION_ID(value))

    def test_invalid_ids(self):
        for value in ('', '.', '..', 'a/b', 'a' * 129, None, 7):
            with self.subTest(value=repr(value)):
                self.assertFalse(VALID_SESSION_ID(value))


class RenderSessionTest(unittest.TestCase):
    """render.py 가 세션 id 로 상태 파일을 만들고 payload 에 live 를 넣는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-session-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        self.data = os.path.join(self.tmp, 'data.json')
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        self.out = os.path.join(self.tmp, 'out.html')

    def write_data(self, data):
        """이 클래스가 렌더하는 데이터 파일을 다른 사례로 바꿔 쓴다."""
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)

    def render(self, session=None, env_extra=None):
        extra = {'DEADHD_STATE_DIR': self.state_dir}
        if env_extra:
            extra.update(env_extra)
        return run_render(self.data, self.out, session=session, env_extra=extra)

    def payload(self):
        with open(self.out, encoding='utf-8') as f:
            return parse_block(data_block(f.read()))

    def seed_state(self, session, **extra):
        """훅이 이미 돈 세션처럼 상태 파일을 미리 둔다."""
        os.makedirs(self.state_dir, exist_ok=True)
        state = {'hooked': True}
        state.update(extra)
        with open(os.path.join(self.state_dir, session + '.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)

    def read_state(self, session='abc'):
        with open(os.path.join(self.state_dir, session + '.json'), encoding='utf-8') as f:
            return json.load(f)

    def test_session_flag_creates_absolute_state(self):
        self.seed_state('abc')
        self.assertEqual(self.render(session='abc').returncode, 0)
        with open(os.path.join(self.state_dir, 'abc.json'), encoding='utf-8') as f:
            state = json.load(f)
        self.assertEqual(state['sessionId'], 'abc')
        self.assertEqual(state['data'], os.path.abspath(self.data))
        self.assertEqual(state['out'], os.path.abspath(self.out))
        self.assertTrue(os.path.isabs(state['data']))
        self.assertTrue(os.path.isabs(state['out']))
        self.assertEqual(self.payload()['live']['status'], 'working')

    def test_without_session_payload_has_no_live(self):
        self.assertEqual(self.render().returncode, 0)
        self.assertNotIn('live', self.payload())
        self.assertFalse(os.path.isdir(self.state_dir))

    def test_env_var_links_session(self):
        self.seed_state('env-1')
        self.assertEqual(self.render(env_extra={'CLAUDE_CODE_SESSION_ID': 'env-1'}).returncode, 0)
        with open(os.path.join(self.state_dir, 'env-1.json'), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['sessionId'], 'env-1')
        self.assertEqual(self.payload()['live']['status'], 'working')

    def test_unhooked_render_has_no_live_band(self):
        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertNotIn('live', self.payload())
        self.assertFalse(self.read_state().get('hooked'))

    def test_hooked_render_keeps_the_live_band(self):
        self.seed_state('abc', status='working', since=FIXED_NOW)
        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertEqual(self.payload()['live']['status'], 'working')
        self.assertTrue(self.read_state()['hooked'])

    def test_an_idle_session_publishes_the_tail_of_its_last_reply(self):
        self.seed_state('abc', status='idle', since=FIXED_NOW, replyTail='이대로 진행할까요?')
        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertEqual(self.payload()['live']['replyTail'], '이대로 진행할까요?')

    def test_only_an_idle_session_publishes_a_reply_tail(self):
        for status in ('working', 'waiting_permission', 'ended'):
            with self.subTest(status=status):
                self.seed_state('abc', status=status, since=FIXED_NOW, replyTail='이대로 진행할까요?')
                self.assertEqual(self.render(session='abc').returncode, 0)
                self.assertIsNone(self.payload()['live']['replyTail'])

    def test_a_session_without_a_reply_tail_publishes_none_and_keeps_the_key_out(self):
        self.seed_state('abc', status='idle', since=FIXED_NOW)
        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertIsNone(self.payload()['live']['replyTail'])
        self.assertNotIn('replyTail', self.read_state())

    def test_hook_event_turns_the_live_band_on(self):
        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertNotIn('live', self.payload())
        r = run_state({'session_id': 'abc', 'hook_event_name': 'UserPromptSubmit', 'prompt': 'hi'},
                      self.state_dir)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.payload()['live']['status'], 'working')
        self.assertTrue(self.read_state()['hooked'])
        self.assertTrue(self.read_state()['summary']['hooked'])

    def test_state_carries_summary_for_the_hub(self):
        self.assertEqual(self.render(session='abc').returncode, 0)
        with open(os.path.join(self.state_dir, 'abc.json'), encoding='utf-8') as f:
            summary = json.load(f)['summary']
        example = load_example()
        states = [it['state'] for it in example['items']]
        self.assertEqual(summary['title'], example['title'])
        self.assertEqual(summary['key'], example['key'])
        self.assertEqual(summary['total'], len(example['items']))
        self.assertEqual(summary['states'], states)
        self.assertEqual(summary['counts']['done'], states.count('done'))
        self.assertEqual(summary['nowLabel'], example['items'][states.index('now')]['label'])
        self.assertEqual(summary['renderedAt'], self.payload()['renderedAt'])
        self.assertIn('eta', summary)
        self.assertFalse(summary['hooked'])
        self.assertFalse(summary['allDone'])

    def test_summary_carries_the_running_steps_pull_request(self):
        data = load_example()
        now = next(it for it in data['items'] if it['state'] == 'now')
        now['evidence'] = [
            {'icon': 'commit', 'text': '31c0661191'},
            {'icon': 'pr', 'text': 'shop-api#4120', 'mono': True,
             'href': 'https://github.com/example/shop-api/pull/4120'},
        ]
        self.write_data(data)

        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertEqual(self.read_state()['summary']['pr'], {
            'text': 'shop-api#4120', 'href': 'https://github.com/example/shop-api/pull/4120'})

    def test_summary_leaves_the_pull_request_out_without_a_running_step(self):
        data = load_example()
        for item in data['items']:
            if item['state'] == 'now':
                item['state'] = 'left'
                item['evidence'] = [{'icon': 'pr', 'text': 'shop-api#4120',
                                     'href': 'https://github.com/example/shop-api/pull/4120'}]
        self.write_data(data)

        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertIsNone(self.read_state()['summary']['pr'])

    def test_summary_leaves_the_pull_request_out_when_its_entry_has_no_address(self):
        data = load_example()
        now = next(it for it in data['items'] if it['state'] == 'now')
        now['evidence'] = [
            {'icon': 'pr', 'text': 'shop-api#4120'},
            {'icon': 'file', 'text': 'design.md', 'href': 'https://github.com/example/shop-api/pull/4120'},
        ]
        self.write_data(data)

        self.assertEqual(self.render(session='abc').returncode, 0)
        self.assertIsNone(self.read_state()['summary']['pr'])

    def test_payload_has_hub_href(self):
        hub = os.path.join(self.tmp, 'hub.html')
        self.assertEqual(self.render(env_extra={'DEADHD_HUB': hub}).returncode, 0)
        self.assertEqual(self.payload()['hubHref'], 'file://' + hub)

    def test_payload_links_a_servable_hub_over_http(self):
        root = os.path.join(self.tmp, 'serve')
        os.makedirs(root)
        hub = os.path.join(root, 'deadhd-hub.html')
        port = free_port()
        r = self.render(env_extra={'DEADHD_HUB': hub, 'DEADHD_SERVE_ROOT': root,
                                   'DEADHD_PORT': str(port)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.payload()['hubHref'],
                         'http://127.0.0.1:%d/deadhd-hub.html' % port)

    def test_payload_keeps_the_file_url_outside_the_serving_rule(self):
        hub = os.path.join(self.tmp, 'x', 'other.html')
        r = self.render(env_extra={'DEADHD_HUB': hub, 'DEADHD_PORT': str(free_port())})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.payload()['hubHref'], 'file://' + hub)

    def test_render_writes_the_hub(self):
        hub = os.path.join(self.tmp, 'hub.html')
        self.assertEqual(self.render(session='abc', env_extra={'DEADHD_HUB': hub}).returncode, 0)
        with open(hub, encoding='utf-8') as f:
            data = parse_block(hub_data_block(f.read()))
        self.assertEqual([s['sessionId'] for s in data['sessions']], ['abc'])
        self.assertEqual(data['sessions'][0]['summary']['title'], load_example()['title'])

    def test_render_without_session_still_writes_the_hub(self):
        hub = os.path.join(self.tmp, 'hub.html')
        self.assertEqual(self.render(env_extra={'DEADHD_HUB': hub}).returncode, 0)
        self.assertTrue(os.path.exists(hub))

    def test_parent_traversal_session_dies(self):
        cases = (
            {'session': '../esc'},
            {'env_extra': {'CLAUDE_CODE_SESSION_ID': '../esc'}},
        )
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                r = self.render(**kwargs)
                self.assertEqual(r.returncode, 1)
                self.assertIn('세션 id', r.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, 'esc.json')))
                self.assertFalse(os.path.exists(self.out))


class RenderViewTest(unittest.TestCase):
    """render.py 가 view 를 상태 파일에 남기고 페이지 쓰기를 미루는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-view-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        self.data = os.path.join(self.tmp, 'data.json')
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        self.out = os.path.join(self.tmp, 'out.html')

    def render(self, view=None, page=False, config=None, session='abc'):
        config_path = MISSING_CONFIG
        if config is not None:
            config_path = os.path.join(self.tmp, 'config.json')
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f)
        return run_render(self.data, self.out, config_path=config_path, session=session,
                          env_extra={'DEADHD_STATE_DIR': self.state_dir}, view=view, page=page)

    def read_state(self, session='abc'):
        with open(os.path.join(self.state_dir, session + '.json'), encoding='utf-8') as f:
            return json.load(f)

    def test_view_flag_is_recorded_in_the_state(self):
        self.assertEqual(self.render(view='statusline').returncode, 0)
        self.assertEqual(self.read_state()['view'], 'statusline')

    def test_view_flag_beats_the_saved_view(self):
        r = self.render(view='band', config={'view': 'statusline'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'band')

    def seed_view(self, view):
        """이 세션의 상태 파일에 이미 남아 있는 view 로 시작한다."""
        os.makedirs(self.state_dir, exist_ok=True)
        with open(os.path.join(self.state_dir, 'abc.json'), 'w', encoding='utf-8') as f:
            json.dump({'view': view}, f)

    def test_state_view_beats_the_saved_view(self):
        self.seed_view('band')
        r = self.render(config={'view': 'html'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'band')
        self.assertTrue(r.stdout.strip().startswith('skipped: view band'))
        self.assertFalse(os.path.exists(self.out))

    def test_a_flagless_render_keeps_the_sessions_band_view(self):
        """--view band 로 한 번 바꾼 세션은 설정이 html 이어도 밴드로 남는다."""
        self.assertEqual(self.render(view='band', config={'view': 'html'}).returncode, 0)
        r = self.render(config={'view': 'html'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'band')
        self.assertFalse(os.path.exists(self.out))

    def test_a_flagless_render_keeps_the_sessions_html_view(self):
        """--view html 로 한 번 바꾼 세션은 설정이 band 여도 HTML 을 계속 쓴다."""
        self.assertEqual(self.render(view='html', config={'view': 'band'}).returncode, 0)
        os.unlink(self.out)
        r = self.render(config={'view': 'band'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'html')
        self.assertTrue(os.path.exists(self.out))

    def test_no_state_and_no_saved_view_draws_html(self):
        self.assertEqual(self.render().returncode, 0)
        self.assertEqual(self.read_state()['view'], 'html')

    def test_saved_view_applies_without_a_flag(self):
        r = self.render(config={'view': 'statusline'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'statusline')

    def test_html_view_without_a_flag_still_writes_the_page(self):
        r = self.render()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read_state()['view'], 'html')
        self.assertTrue(os.path.exists(self.out))
        self.assertEqual(r.stdout.strip(), 'rendered: ' + self.out)

    def test_band_view_writes_no_page_and_refreshes_the_summary(self):
        r = self.render(view='band')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.out))
        self.assertTrue(r.stdout.strip().startswith('skipped: view band'))
        state = self.read_state()
        self.assertEqual(state['view'], 'band')
        self.assertEqual(state['summary']['title'], load_example()['title'])
        self.assertEqual(state['data'], os.path.abspath(self.data))
        self.assertEqual(state['out'], os.path.abspath(self.out))

    def test_page_flag_writes_the_page_and_records_it(self):
        r = self.render(view='band', page=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'rendered: ' + self.out)
        self.assertTrue(os.path.exists(self.out))
        self.assertTrue(self.read_state()['pageOpened'])

    def test_a_page_keeps_being_written_after_it_was_opened(self):
        self.assertEqual(self.render(view='band', page=True).returncode, 0)
        os.unlink(self.out)
        self.assertEqual(self.render(view='band').returncode, 0)
        self.assertTrue(os.path.exists(self.out))

    def test_invalid_view_exits_1(self):
        r = self.render(view='paper')
        self.assertEqual(r.returncode, 1)
        self.assertIn('view', r.stderr)

    def test_empty_view_value_exits_1(self):
        r = run_render(self.data, self.out, view='')
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(self.out))

    def test_without_a_session_the_page_is_always_written(self):
        r = run_render(self.data, self.out, config_path=MISSING_CONFIG, view='band')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.exists(self.out))

    def test_band_view_deferred_page_does_not_touch_an_existing_page(self):
        with open(self.out, 'w', encoding='utf-8') as f:
            f.write('<html>hand kept</html>')
        self.assertEqual(self.render(view='band').returncode, 0)
        with open(self.out, encoding='utf-8') as f:
            self.assertEqual(f.read(), '<html>hand kept</html>')


class CalibrationTest(unittest.TestCase):
    """예상 대비 실제 이력이 보정 계수와 완료 예상으로 이어지는지 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-cal-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.history = os.path.join(self.tmp, 'history.jsonl')
        self.state_dir = os.path.join(self.tmp, 'state')
        self.out = os.path.join(self.tmp, 'out.html')

    def write_data(self, items, name='data.json'):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'title': 'T', 'items': items}, f, ensure_ascii=False)
        return path

    def write_history(self, rows, broken=False):
        with open(self.history, 'w', encoding='utf-8') as f:
            if broken:
                f.write('not json\n')
                f.write('\n')
            for row in rows:
                f.write(json.dumps(row) + '\n')

    def entries(self):
        if not os.path.exists(self.history):
            return []
        with open(self.history, encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    def render(self, path, session=None):
        env = {'DEADHD_HISTORY': self.history, 'DEADHD_NOW': FIXED_NOW,
               'DEADHD_STATE_DIR': self.state_dir}
        r = run_render(path, self.out, session=session, env_extra=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.out, encoding='utf-8') as f:
            return parse_block(data_block(f.read()))

    def test_factor_needs_three_samples(self):
        items = [mini_item('a', 'now', estimate=30)]
        cases = ([], [{'est': 10, 'actual': 16}],
                 [{'est': 10, 'actual': 16}, {'est': 20, 'actual': 32}])
        for rows in cases:
            with self.subTest(samples=len(rows)):
                self.write_history(rows)
                payload = self.render(self.write_data(items))
                self.assertNotIn('etaCalibrated', payload)
                self.assertNotIn('calibration', payload)
                self.assertEqual(payload['eta'], '2026-10-03T10:30:00+09:00')

    def test_factor_and_calibrated_eta(self):
        self.write_history([
            {'est': 10, 'actual': 16},
            {'est': 20, 'actual': 32},
            {'est': 30, 'actual': 48},
        ])
        payload = self.render(self.write_data([mini_item('a', 'now', estimate=30)]))
        self.assertEqual(payload['calibration'], {'factor': 1.6, 'samples': 3})
        self.assertEqual(payload['eta'], '2026-10-03T10:30:00+09:00')
        self.assertEqual(payload['etaCalibrated'], '2026-10-03T10:48:00+09:00')

    def test_broken_history_lines_are_skipped(self):
        self.write_history([
            {'est': 10, 'actual': 16},
            {'est': 20, 'actual': 32},
            {'est': 30, 'actual': 48},
        ], broken=True)
        payload = self.render(self.write_data([mini_item('a', 'now', estimate=10)]))
        self.assertEqual(payload['calibration'], {'factor': 1.6, 'samples': 3})

    def test_factor_is_clamped(self):
        self.write_history([{'est': 1, 'actual': 10}] * 3)
        payload = self.render(self.write_data([mini_item('a', 'now', estimate=100)]))
        self.assertEqual(payload['calibration']['factor'], 5.0)
        self.assertEqual(payload['etaCalibrated'], '2026-10-03T18:20:00+09:00')

    def test_blocked_step_hides_calibrated_eta(self):
        self.write_history([{'est': 10, 'actual': 16}] * 3)
        items = [mini_item('a', 'now', estimate=30), mini_item('b', 'blocked')]
        payload = self.render(self.write_data(items))
        self.assertNotIn('eta', payload)
        self.assertNotIn('etaCalibrated', payload)

    def test_ledger_records_first_estimate_once(self):
        path = self.write_data([mini_item('a', 'now', estimate=10)])
        self.render(path, session='cal')
        with open(os.path.join(self.state_dir, 'cal.json'), encoding='utf-8') as f:
            ledger = json.load(f)['estimates']
        self.assertEqual(ledger['a']['est'], 10)
        self.assertFalse(ledger['a']['recorded'])

    def test_done_step_appends_history_once(self):
        path = self.write_data([mini_item('a', 'now', estimate=10)])
        self.render(path, session='cal')
        done = [mini_item('a', 'done', estimate=10,
                          startedAt='2026-10-03T09:00:00+09:00',
                          doneAt='2026-10-03T10:00:00+09:00')]
        self.write_data(done)
        self.render(path, session='cal')
        entries = self.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['item'], 'a')
        self.assertEqual(entries[0]['est'], 10)
        self.assertEqual(entries[0]['actual'], 60.0)
        self.assertEqual(entries[0]['session'], 'cal')

        self.render(path, session='cal')
        self.assertEqual(len(self.entries()), 1)

    def test_zero_length_step_is_not_recorded(self):
        path = self.write_data([mini_item('a', 'now', estimate=10)])
        self.render(path, session='cal')
        same = [mini_item('a', 'done', estimate=10,
                          startedAt='2026-10-03T10:00:00+09:00',
                          doneAt='2026-10-03T10:00:00+09:00')]
        self.render(self.write_data(same, 'data2.json'), session='cal')
        self.assertEqual(self.entries(), [])


# 꺼짐 표시를 다루는 테스트가 쓰는 시각과, 그 표시보다 앞서거나 뒤진 데이터 파일 시각.
OFF_AT = '2026-10-03T09:48:00.123+09:00'
DATA_BEFORE_OFF = '2026-10-03T09:00:00+09:00'
DATA_AFTER_OFF = '2026-10-03T10:30:00+09:00'


class LiveBandTest(unittest.TestCase):
    """템플릿 스크립트가 live 상태를 띠로 그리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-live-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        self.data = os.path.join(self.tmp, 'data.json')
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        self.out = os.path.join(self.tmp, 'out.html')

    def harness(self):
        with open(self.out, encoding='utf-8') as f:
            return run_linkify_harness(f.read(), fixed_now=FIXED_NOW)

    def band(self):
        return self.harness()['nodes']['status']

    def render_with_state(self, state, lang=None, data_at=None):
        os.makedirs(self.state_dir, exist_ok=True)
        with open(os.path.join(self.state_dir, 's1.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
        data = load_example()
        if lang is not None:
            data['lang'] = lang
        with open(self.data, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        # 꺼짐 표시는 데이터 파일 시각과 견주므로, 그 시각을 정하는 테스트가 있다.
        if data_at is not None:
            stamp = datetime.fromisoformat(data_at).timestamp()
            os.utime(self.data, (stamp, stamp))
        r = run_render(self.data, self.out, session='s1', env_extra={
            'DEADHD_STATE_DIR': self.state_dir,
            'DEADHD_HISTORY': os.path.join(self.tmp, 'history.jsonl'),
        })
        self.assertEqual(r.returncode, 0, r.stderr)
        return self.harness()

    def band_with_state(self, state, lang=None, data_at=None):
        return self.render_with_state(state, lang, data_at)['nodes']['status']

    def saved_state(self):
        with open(os.path.join(self.state_dir, 's1.json'), encoding='utf-8') as f:
            return json.load(f)

    def texts(self, node, cls):
        return [n['text'] for n in iter_nodes(node) if cls in (n.get('cls') or '').split()]

    def test_unhooked_session_has_no_band(self):
        result = self.render_with_state({})
        self.assertNotIn('status', result['nodes'])

    def test_working_band(self):
        node = self.band_with_state({'hooked': True})
        self.assertIn('status-working', node['cls'])
        self.assertEqual(self.texts(node, 'status-title'), ['작업 중'])

    def test_permission_band_carries_message(self):
        self.assertEqual(run_render(self.data, self.out, session='s1',
                                    env_extra={'DEADHD_STATE_DIR': self.state_dir}).returncode, 0)
        r = run_state({'session_id': 's1', 'hook_event_name': 'Notification',
                       'notification_type': 'permission_prompt', 'message': 'Bash 권한'}, self.state_dir)
        self.assertEqual(r.returncode, 0)
        node = self.band()
        self.assertIn('status-waiting_permission', node['cls'])
        self.assertTrue(self.texts(node, 'status-title')[0].startswith('권한 승인 대기 · '))
        self.assertEqual(self.texts(node, 'status-what'), ['Bash 권한'])

    def test_engine_permission_message_is_shown_in_korean(self):
        node = self.band_with_state({
            'hooked': True, 'status': 'waiting_permission',
            'since': '2026-10-03T09:48:00+09:00',
            'message': 'Claude needs your permission to use Bash',
        })
        self.assertEqual(self.texts(node, 'status-what'), ['Bash 사용 승인 요청'])

    def test_english_band_keeps_the_engine_message(self):
        node = self.band_with_state({
            'hooked': True, 'status': 'waiting_permission',
            'since': '2026-10-03T09:48:00+09:00',
            'message': 'Claude needs your permission to use Bash',
        }, lang='en')
        self.assertEqual(self.texts(node, 'status-what'), ['Claude needs your permission to use Bash'])

    def test_stalled_working_band(self):
        node = self.band_with_state({
            'hooked': True,
            'status': 'working',
            'since': '2026-10-03T09:00:00+09:00',
            'lastTool': {'name': 'Bash', 'at': '2026-10-03T09:49:00+09:00', 'durationMs': 1200},
        })
        self.assertIn('status-stall', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['신호 없음 · 11분째'])

    def test_idle_band(self):
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00'})
        self.assertIn('status-idle', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['입력 대기 · 12분째'])

    def test_idle_band_shows_the_tail_of_the_last_reply(self):
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00',
                                     'replyTail': '이대로 진행할까요?'})
        self.assertEqual(self.texts(node, 'status-ask'), ['마지막 응답이대로 진행할까요?'])

    def test_english_band_labels_the_last_reply(self):
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00',
                                     'replyTail': 'Shall I go ahead?'}, lang='en')
        self.assertEqual(self.texts(node, 'status-ask'), ['Last replyShall I go ahead?'])

    def test_a_working_band_shows_no_last_reply(self):
        node = self.band_with_state({'hooked': True, 'status': 'working',
                                     'since': '2026-10-03T09:48:00+09:00',
                                     'replyTail': '이대로 진행할까요?'})
        self.assertEqual(self.texts(node, 'status-ask'), [])

    def test_an_idle_band_without_a_tail_has_no_ask(self):
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00'})
        self.assertEqual(self.texts(node, 'status-ask'), [])

    def test_an_off_band_hides_the_last_reply(self):
        """status 는 idle 로 남으므로 꺼짐 표시가 띠에서 이겨야 한다."""
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00',
                                     'replyTail': '이대로 진행할까요?', 'offAt': OFF_AT},
                                    data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-ask'), [])

    def test_a_reply_tail_with_markup_stays_text(self):
        node = self.band_with_state({'hooked': True, 'status': 'idle',
                                     'since': '2026-10-03T09:48:00+09:00',
                                     'replyTail': '<script>alert(1)</script> 끝'})
        self.assertEqual(self.texts(node, 'status-ask'),
                         ['마지막 응답<script>alert(1)</script> 끝'])

    def test_ended_band(self):
        node = self.band_with_state({'hooked': True, 'status': 'ended',
                                     'since': '2026-10-03T09:30:00+09:00'})
        self.assertIn('status-ended', node['cls'].split())
        self.assertTrue(self.texts(node, 'status-title')[0].startswith('세션 종료 '))

    def test_off_band(self):
        node = self.band_with_state({'hooked': True, 'status': 'working',
                                     'since': '2026-10-03T09:30:00+09:00',
                                     'offAt': OFF_AT},
                                    data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['갱신을 껐어요 · 09:48'])
        self.assertEqual(self.texts(node, 'status-what'), [])

    def test_off_band_in_english(self):
        node = self.band_with_state({'hooked': True, 'status': 'working',
                                     'since': '2026-10-03T09:30:00+09:00',
                                     'offAt': OFF_AT},
                                    lang='en', data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['Updates off · 09:48'])

    def test_off_band_beats_a_stalled_tool(self):
        """꺼진 뒤 마지막 도구가 오래돼도 띠는 신호 없음이 아니라 꺼짐을 말한다."""
        node = self.band_with_state({
            'hooked': True, 'status': 'working',
            'since': '2026-10-03T09:00:00+09:00',
            'lastTool': {'name': 'Bash', 'at': '2026-10-03T09:49:00+09:00', 'durationMs': 1200},
            'offAt': OFF_AT,
        }, data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['갱신을 껐어요 · 09:48'])

    def test_ended_band_beats_the_off_mark(self):
        node = self.band_with_state({'hooked': True, 'status': 'ended',
                                     'since': '2026-10-03T09:30:00+09:00',
                                     'offAt': OFF_AT},
                                    data_at=DATA_BEFORE_OFF)
        self.assertIn('status-ended', node['cls'].split())
        self.assertTrue(self.texts(node, 'status-title')[0].startswith('세션 종료 '))

    def test_the_off_mark_survives_a_rerender_over_an_older_data_file(self):
        """훅의 재렌더와 mod 의 --page 는 데이터 파일을 건드리지 않는다."""
        result = self.render_with_state({'hooked': True, 'offAt': OFF_AT},
                                        data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', result['nodes']['status']['cls'].split())
        self.assertEqual(self.saved_state()['offAt'], OFF_AT)

    def test_a_later_data_file_clears_the_off_mark(self):
        result = self.render_with_state({'offAt': OFF_AT}, data_at=DATA_AFTER_OFF)
        self.assertNotIn('offAt', self.saved_state())
        self.assertNotIn('status', result['nodes'])

    def test_the_off_mark_alone_puts_the_band_in_the_payload(self):
        """훅이 아직 안 돈 세션도 꺼짐은 보여야 한다."""
        result = self.render_with_state({'offAt': OFF_AT}, data_at=DATA_BEFORE_OFF)
        self.assertIn('status-off', result['nodes']['status']['cls'].split())

    def test_english_permission_band(self):
        node = self.band_with_state(
            {'hooked': True, 'status': 'waiting_permission',
             'since': '2026-10-03T09:48:00+09:00', 'message': 'Bash'},
            lang='en')
        self.assertIn('status-waiting_permission', node['cls'].split())
        self.assertEqual(self.texts(node, 'status-title'), ['Waiting for permission · for 12m'])

    def test_status_band_and_live_lane_band_are_different_elements(self):
        # 띠가 .live 클래스를 쓰면 흐름도의 .lane-band.live 밴드에 규칙이 번져 레인 이름표가
        # 첫 노드와 겹친다. 두 요소가 클래스도 이름도 따로인지 확인한다.
        result = self.render_with_state({'hooked': True, 'status': 'waiting_permission',
                                         'since': '2026-10-03T09:48:00+09:00', 'message': 'Bash'})
        bands = [k for k in result['nodes']['canvas']['kids']
                 if 'lane-band' in (k.get('cls') or '').split()]
        self.assertTrue(bands, '레인 밴드를 찾지 못했다')
        self.assertIn('live', bands[0]['cls'].split())
        status = result['nodes']['status']
        self.assertIn('status-waiting_permission', status['cls'].split())
        self.assertNotIn(status, bands)
        self.assertNotIn('status-waiting_permission', bands[0]['cls'].split())


class EtaCalibrationDisplayTest(unittest.TestCase):
    """템플릿 스크립트가 보정 완료 예상을 원본 보기와 컴팩트 보기에 쓰는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-eta-cal-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.history = os.path.join(self.tmp, 'history.jsonl')

    def write_history(self, est, actual):
        with open(self.history, 'w', encoding='utf-8') as f:
            for _ in range(3):
                f.write(json.dumps({'est': est, 'actual': actual}) + '\n')

    def render(self, lang=None):
        data = {'title': 'T', 'items': [mini_item('a', 'now', estimate=30)]}
        if lang is not None:
            data['lang'] = lang
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out, env_extra={'DEADHD_HISTORY': self.history, 'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def harness(self, html, cases=None):
        return run_linkify_harness(html, cases, fixed_now=FIXED_NOW)

    def find(self, result, cls):
        found = []
        for tree in result['nodes'].values():
            for node in iter_nodes(tree):
                if cls in (node.get('cls') or '').split():
                    found.append(node)
        return found

    def test_eta_line_shows_raw_and_calibrated(self):
        self.write_history(10, 16)
        result = self.harness(self.render())
        eta = self.find(result, 'eta')
        self.assertEqual(len(eta), 1)
        raw = self.find(result, 'raw')
        self.assertEqual([n['t'] for n in raw], ['S'])
        self.assertEqual([n['text'] for n in raw], ['10:30'])
        self.assertEqual([n['text'] for n in eta[0]['kids'] if n['t'] == 'B'], ['10:48'])
        self.assertEqual([n['text'] for n in self.find(result, 'cal-note')],
                         ['예측이 1.6배 느림 · 완료 3단계 기준'])

    def test_english_slow_note(self):
        self.write_history(10, 16)
        result = self.harness(self.render(lang='en'))
        self.assertEqual([n['text'] for n in self.find(result, 'cal-note')],
                         ['Estimates run 1.6× slow · from 3 done steps'])

    def test_fast_factor_note(self):
        self.write_history(10, 8)
        cases = (
            (None, '예측이 0.8배 빠름 · 완료 3단계 기준'),
            ('en', 'Estimates run 0.8× fast · from 3 done steps'),
        )
        for lang, expected in cases:
            with self.subTest(lang=lang):
                result = self.harness(self.render(lang=lang))
                self.assertEqual([n['text'] for n in self.find(result, 'cal-note')], [expected])

    def test_compact_views_use_calibrated_eta(self):
        self.write_history(10, 16)
        html = self.render()
        for view in ('a', 'b', 'c'):
            with self.subTest(view=view):
                out = self.harness(html, {'compact': {'v': view, 'oe': 'port', 'chip': 'done'}})['compact']
                self.assertIn('10:48', out)
                self.assertNotIn('10:30', out)


class TemplateLiveStaticTest(unittest.TestCase):
    def test_template_has_live_slot_and_styles(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            html = f.read()
        self.assertIn('<section class="status" id="status" hidden aria-live="polite"></section>', html)
        self.assertIn('.status-waiting_permission', html)
        self.assertIn('.cal-note', html)

    def test_template_css_has_no_live_class_selector(self):
        # .live 로 시작하는 선택자가 남으면 흐름도의 .lane-band.live 밴드가 띠 스타일을 받는다.
        with open(TEMPLATE, encoding='utf-8') as f:
            html = f.read()
        css = '\n'.join(re.findall(r'<style>(.*?)</style>', html, re.S))
        self.assertNotEqual(css, '', '<style> 블록을 찾지 못했다')
        m = re.search(r'(^|[\s,}])\.live\b', css)
        self.assertIsNone(m, '입력 대기 띠가 .live 클래스를 쓴다: %r' % (m.group(0) if m else ''))


class HubButtonTest(unittest.TestCase):
    """세션 페이지의 허브 버튼이 payload 의 hubHref 로 열리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-hub-btn-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_hub_button_points_at_the_hub_page(self):
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(EXAMPLE, out)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            nodes = run_linkify_harness(f.read())['nodes']
        self.assertEqual(nodes['hubBtn']['href'], pathlib.Path(TEST_HUB).as_uri())
        self.assertEqual(nodes['hubBtn']['text'], '허브 ↗')

    def test_template_has_hub_button_slot(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            html = f.read()
        tag = re.search(r'<a class="hub-btn" id="hubBtn"[^>]*>', html)
        self.assertIsNotNone(tag)
        self.assertNotIn('target=', tag.group(0))
        self.assertNotIn('rel=', tag.group(0))


# 상태 띠 훅 여섯. 플러그인 루트와 스킬 폴더 두 진입점이 같은 모양을 싣는다.
STATE_HOOKS = {
    'Notification': 'permission_prompt|idle_prompt',
    'UserPromptSubmit': None,
    'PostToolUse': None,
    'Stop': None,
    'SessionStart': 'compact',
    'SessionEnd': None,
}


class HooksJsonTest(unittest.TestCase):
    def hooks_of(self, root):
        with open(os.path.join(root, 'hooks', 'hooks.json'), encoding='utf-8') as f:
            return json.load(f)['hooks']

    def command_targets(self, hooks):
        """이벤트 이름 -> (matcher, 플러그인 루트 기준 state.py 상대 경로)."""
        targets = {}
        for event, groups in hooks.items():
            for group in groups:
                for hook in group['hooks']:
                    self.assertEqual(hook['type'], 'command')
                    self.assertIn('${CLAUDE_PLUGIN_ROOT}/', hook['command'])
                    rel = hook['command'].split('${CLAUDE_PLUGIN_ROOT}/')[1].rstrip('"')
                    targets[event] = (group.get('matcher'), rel)
        return targets

    def test_hooks_file_points_at_state_script(self):
        root = os.path.dirname(os.path.dirname(HERE))
        targets = self.command_targets(self.hooks_of(root))
        self.assertEqual(sorted(targets), sorted(STATE_HOOKS))
        for event, (matcher, rel) in targets.items():
            with self.subTest(event=event):
                self.assertEqual(matcher, STATE_HOOKS[event])
                self.assertTrue(os.path.exists(os.path.join(root, rel)), rel)

    def test_skill_folder_carries_the_same_hooks(self):
        """스킬 폴더·Orca 설치도 상태 띠 훅을 함께 싣는다. 이벤트와 matcher 는 루트와 같다."""
        targets = self.command_targets(self.hooks_of(HERE))
        self.assertEqual(sorted(targets), sorted(STATE_HOOKS))
        for event, (matcher, rel) in targets.items():
            with self.subTest(event=event):
                self.assertEqual(matcher, STATE_HOOKS[event])
                # 이 플러그인의 루트가 skills/deadhd 라 state.py 가 바로 아래에 있다.
                self.assertEqual(rel, 'state.py')
                self.assertTrue(os.path.exists(os.path.join(HERE, rel)), rel)

    def test_root_manifest_names_the_hooks_module_and_its_types(self):
        root = os.path.dirname(os.path.dirname(HERE))
        with open(os.path.join(root, 'hooks', 'hooks.json'), encoding='utf-8') as f:
            modules = json.load(f)['modules']
        self.assertEqual(modules, ['../skills/deadhd/hooks/register.tsx'])
        self.assertTrue(os.path.exists(os.path.join(root, 'hooks', modules[0])))
        with open(os.path.join(root, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
            manifest = json.load(f)
        self.assertEqual(manifest['types'], './skills/deadhd/types/index.d.ts')
        self.assertTrue(os.path.exists(os.path.join(root, manifest['types'])))

    def test_skill_folder_manifest_and_hooks_match(self):
        """스킬 폴더만 설치한 사람에게도 mod 가 붙는다. 두 진입점은 같은 버전을 쓴다."""
        root = os.path.dirname(os.path.dirname(HERE))
        with open(os.path.join(root, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
            parent = json.load(f)
        with open(os.path.join(HERE, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
            nested = json.load(f)
        self.assertEqual(nested['name'], parent['name'])
        self.assertEqual(nested['version'], parent['version'])
        self.assertEqual(nested['types'], './types/index.d.ts')
        with open(os.path.join(HERE, 'hooks', 'hooks.json'), encoding='utf-8') as f:
            hooks = json.load(f)
        self.assertEqual(hooks['modules'], ['./register.tsx'])
        self.assertTrue(os.path.exists(os.path.join(HERE, 'hooks', 'register.tsx')))


BOARD_STAGES = ['분석', '설계', '구현', '검증']
# board_data 의 제목은 'T', key 는 없다. 템플릿의 KEY 는 'progress:' + key + ':' + title 이다.
BOARD_STATE_KEY = 'progress::T:board'
BOARD_FOCUS_KEY = 'progress::T:focus'
# 템플릿 스크립트는 렌더된 시각을 고정해 돌린다. Date.now 도 같은 값이 된다.
FIXED_NOW_MS = int(datetime.fromisoformat(FIXED_NOW).timestamp() * 1000)
DEMO_EPIC = os.path.join(os.path.dirname(os.path.dirname(HERE)), 'docs', 'demos', 'epic.json')


def board_lane(lid, state, **extra):
    lane = {'id': lid, 'label': lid + ' 작업', 'state': state}
    lane.update(extra)
    return lane


def board_data(board):
    data = {'title': 'T', 'items': [mini_item('a', 'done')]}
    if board is not None:
        data['board'] = board
    return data


class BoardValidateTest(unittest.TestCase):
    """board 필드의 검증 규칙을 확인한다."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='progress-board-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.count = 0

    def render(self, data):
        self.count += 1
        path = os.path.join(self.tmp, 'data%d.json' % self.count)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out%d.html' % self.count)
        return run_render(path, out), out

    def rejected(self, board, needle):
        r, out = self.render(board_data(board))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(needle, r.stderr)
        self.assertFalse(os.path.exists(out))

    def test_valid_board_renders(self):
        board = {
            'stages': BOARD_STAGES,
            'lanes': [
                board_lane('l1', 'done', stage='검증', worker='deepseek', note='n', body='끝났다',
                           startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T09:40:00+09:00',
                           lastSignal='2026-10-03T09:40:00+09:00', estimate=30, stallAfter=10,
                           evidence=[{'text': 'x', 'href': 'https://x.test/a'}],
                           log=[{'at': '2026-10-03T09:40:00+09:00', 'text': '완료'}]),
                board_lane('l2', 'now', stage='구현', dependsOn=['l1']),
                board_lane('l3', 'waiting'),
                board_lane('l4', 'left'),
                board_lane('l5', 'blocked'),
            ],
        }
        r, out = self.render(board_data(board))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        parsed = parse_block(data_block(html))
        self.assertEqual(parsed['board']['lanes'][0]['id'], 'l1')

    def test_board_without_stages_allows_any_stage(self):
        board = {'lanes': [board_lane('l1', 'now', stage='임의 단계')]}
        self.assertEqual(self.render(board_data(board))[0].returncode, 0)

    def test_board_must_be_an_object(self):
        self.rejected(['nope'], 'board 가 객체가 아니다')

    def test_lanes_must_be_a_non_empty_array(self):
        self.rejected({'lanes': []}, 'board.lanes')
        self.rejected({'stages': BOARD_STAGES}, 'board.lanes')

    def test_stages_must_be_non_empty_unique_strings(self):
        lanes = [board_lane('l1', 'now')]
        self.rejected({'stages': [], 'lanes': lanes}, 'board.stages')
        self.rejected({'stages': ['a', 'a'], 'lanes': lanes}, 'board.stages 에 중복')
        self.rejected({'stages': [1], 'lanes': lanes}, 'board.stages')

    def test_lane_id_and_label_are_required(self):
        self.rejected({'lanes': [board_lane('', 'now')]}, 'id 가 비어 있지 않은 문자열이 아니다')
        self.rejected({'lanes': [{'id': 'l1', 'state': 'now'}]}, 'label 이 문자열이 아니다')

    def test_duplicate_lane_id_is_rejected(self):
        board = {'lanes': [board_lane('l1', 'now'), board_lane('l1', 'left')]}
        self.rejected(board, '중복')

    def test_unknown_lane_state_is_rejected(self):
        self.rejected({'lanes': [board_lane('l1', 'side')]}, 'state')

    def test_stage_outside_stages_is_rejected(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='배포')]}
        self.rejected(board, 'stage')

    def test_unknown_depends_on_is_rejected(self):
        board = {'lanes': [board_lane('l1', 'now', dependsOn=['nope'])]}
        self.rejected(board, 'dependsOn')
        self.rejected({'lanes': [board_lane('l1', 'now', dependsOn='l1')]}, 'dependsOn')

    def test_bad_timestamps_are_rejected(self):
        self.rejected({'lanes': [board_lane('l1', 'now', lastSignal='2026-10-03T09:00:00')]}, 'lastSignal')
        self.rejected({'lanes': [board_lane('l1', 'now', startedAt='어제')]}, 'startedAt')
        self.rejected(
            {'lanes': [board_lane('l1', 'done', startedAt='2026-10-03T09:00:00+09:00',
                                  doneAt='2026-10-03T08:00:00+09:00')]},
            '앞선다')
        self.rejected({'lanes': [board_lane('l1', 'now', log=[{'at': '2026-10-03T09:00:00'}])]}, 'log[0].at')

    def test_log_entry_needs_text(self):
        self.rejected({'lanes': [board_lane('l1', 'now', log=[{'at': '2026-10-03T09:00:00+09:00'}])]}, 'log[0].text')
        self.rejected({'lanes': [board_lane('l1', 'now', log='메모')]}, 'log 가 배열이 아니다')

    def test_stall_after_must_be_positive_number(self):
        self.rejected({'lanes': [board_lane('l1', 'now', stallAfter=0)]}, 'stallAfter')
        self.rejected({'lanes': [board_lane('l1', 'now', stallAfter=-5)]}, 'stallAfter')
        self.rejected({'lanes': [board_lane('l1', 'now', stallAfter='15')]}, 'stallAfter')

    def test_estimate_rule_matches_items(self):
        self.rejected({'lanes': [board_lane('l1', 'now', estimate=0)]}, 'estimate')
        self.rejected({'lanes': [board_lane('l1', 'now', estimate='30')]}, 'estimate')

    def test_evidence_href_must_be_http(self):
        board = {'lanes': [board_lane('l1', 'now', evidence=[{'text': 'x', 'href': 'ftp://x.test/a'}])]}
        self.rejected(board, 'evidence')

    def test_optional_text_fields_must_be_strings(self):
        self.rejected({'lanes': [board_lane('l1', 'now', worker=3)]}, 'worker')
        self.rejected({'lanes': [board_lane('l1', 'now', note=None, body=5)]}, 'body')

    def test_board_without_board_field_still_renders(self):
        r, out = self.render(board_data(None))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            parsed = parse_block(data_block(f.read()))
        self.assertNotIn('board', parsed)


class BoardDomTest(unittest.TestCase):
    """board 가 있을 때만 보드 섹션이 만들어지고 정체가 드러나는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-board-dom-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def render_dom(self, data, now=FIXED_NOW, view=FIXED_NOW, storage=None, clicks=None,
                   keys=None, focusins=None):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'out.html')
        r = run_render(path, out, env_extra={'DEADHD_NOW': now, 'DEADHD_PORT': '47410'})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            cases = {'clicks': clicks, 'keys': keys, 'focusins': focusins}
            return run_linkify_harness(f.read(), cases=cases, fixed_now=view, storage=storage)

    def find_in(self, nodes, cls):
        found = []
        for tree in nodes.values():
            for node in iter_nodes(tree):
                if cls in (node.get('cls') or '').split():
                    found.append(node)
        return found

    def find(self, result, cls):
        return self.find_in(result['nodes'], cls)

    def lane_node_in(self, nodes, lid):
        for node in iter_nodes(nodes['board']):
            if (node.get('data') or {}).get('lane') == lid:
                return node
        self.fail('레인 행을 찾지 못했다: ' + lid)

    def lane_node_after(self, result, lid):
        return self.lane_node_in(result['nodesAfter'], lid)

    def lane_detail_in(self, nodes, lid):
        for node in iter_nodes(nodes['board']):
            kids = node.get('kids', [])
            for i, kid in enumerate(kids):
                if (kid.get('data') or {}).get('lane') == lid:
                    return kids[i + 1]
        self.fail('레인 상세를 찾지 못했다: ' + lid)

    def lane_node(self, result, lid):
        return self.lane_node_in(result['nodes'], lid)

    def lane_detail(self, result, lid):
        return self.lane_detail_in(result['nodes'], lid)

    def lane_detail_after(self, result, lid):
        return self.lane_detail_in(result['nodesAfter'], lid)

    def board_storage(self, state):
        return {BOARD_STATE_KEY: json.dumps(state, ensure_ascii=False)}

    def saved_board_state(self, result):
        return json.loads(result['storage'][BOARD_STATE_KEY])

    def test_board_absent_leaves_no_section(self):
        result = self.render_dom({'title': 'T', 'items': [mini_item('a', 'done')]})
        self.assertNotIn('board', result['nodes'])

    def test_board_section_is_built_from_data(self):
        board = {
            'stages': BOARD_STAGES,
            'lanes': [
                board_lane('l1', 'done', stage='검증', worker='deepseek'),
                board_lane('l2', 'now', stage='구현', worker='leader', note='검토 중'),
                board_lane('l3', 'blocked', stage='설계'),
            ],
        }
        result = self.render_dom(board_data(board))
        self.assertIn('board', result['nodes'])
        rows = self.find(result, 'bd-row')
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]['text'], '작업 · 작업자분석설계구현검증마지막 신호')
        self.assertEqual(
            [n['text'] for n in self.find(result, 'bd-grp')],
            ['▾주의 필요1', '▾진행 중1', '▾완료1'],
        )
        cells = self.lane_node(result, 'l2')
        self.assertEqual([c.get('cls') for c in cells['kids'] if 'bd-cell' in (c.get('cls') or '').split()],
                         ['bd-cell done', 'bd-cell done', 'bd-cell now', 'bd-cell pending'])

    def test_board_status_marks_use_the_svg_sprite(self):
        board = {
            'stages': BOARD_STAGES,
            'lanes': [
                board_lane('done', 'done', stage='검증'),
                board_lane('live', 'now', stage='구현', lastSignal='2026-10-03T09:55:00+09:00'),
                board_lane('stale', 'now', stage='구현', lastSignal='2026-10-03T09:30:00+09:00'),
                board_lane('blocked', 'blocked', stage='설계'),
                board_lane('left', 'left', stage='분석'),
            ],
        }
        result = self.render_dom(board_data(board))
        hrefs = [n['attrs'].get('href') for n in iter_nodes(result['nodes']['board'])
                 if n.get('t') == 'USE']
        for symbol in ('#st-done', '#st-now', '#st-stall', '#st-blocked', '#st-left'):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, hrefs)

    def test_stalled_lane_is_marked_and_active_lane_is_not(self):
        board = {
            'stages': BOARD_STAGES,
            'lanes': [
                board_lane('stale', 'now', stage='구현', lastSignal='2026-10-03T09:30:00+09:00'),
                board_lane('live', 'now', stage='구현', lastSignal='2026-10-03T09:55:00+09:00'),
            ],
        }
        result = self.render_dom(board_data(board))
        stale = self.lane_node(result, 'stale')
        self.assertIn('bd-cell stall', [k.get('cls') for k in stale['kids']])
        self.assertEqual([n['text'] for n in iter_nodes(stale) if 'bd-ago' in (n.get('cls') or '').split()],
                         ['30분 전'])
        self.assertEqual([n.get('cls') for n in iter_nodes(stale) if 'bd-ago' in (n.get('cls') or '').split()],
                         ['bd-ago stall'])
        live = self.lane_node(result, 'live')
        self.assertIn('bd-cell now', [k.get('cls') for k in live['kids']])
        self.assertEqual([n.get('cls') for n in iter_nodes(live) if 'bd-ago' in (n.get('cls') or '').split()],
                         ['bd-ago'])
        tags = [n['text'] for n in self.find(result, 'bd-tag')]
        self.assertEqual(tags, ['정체 30분'])

    def test_lane_without_signal_says_so(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현', stallAfter=5)]}
        result = self.render_dom(board_data(board))
        self.assertEqual([n['text'] for n in self.find(result, 'bd-ago')], ['신호 기록 없음'])
        self.assertIn('bd-ago none', [n['cls'] for n in self.find(result, 'bd-ago')])

    def test_started_at_is_the_fallback_signal(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'now', stage='구현', startedAt='2026-10-03T09:00:00+09:00')]}
        result = self.render_dom(board_data(board))
        self.assertEqual([n['text'] for n in self.find(result, 'bd-ago')], ['1시간 전'])
        self.assertIn('bd-cell stall', [n['cls'] for n in self.find(result, 'bd-cell')])

    def test_done_group_starts_collapsed(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'done', stage='검증'), board_lane('l2', 'now', stage='구현')]}
        result = self.render_dom(board_data(board))
        closed = [n for n in self.find(result, 'bd-grp') if 'closed' in (n.get('cls') or '').split()]
        self.assertEqual([n['text'] for n in closed], ['▾완료1'])

    def test_stage_missing_shows_one_text_cell(self):
        board = {'lanes': [board_lane('l1', 'now', stage='배포'), board_lane('l2', 'left')]}
        result = self.render_dom(board_data(board))
        header = [n['text'] for n in self.find(result, 'bd-st')]
        self.assertEqual(header, ['단계'])
        self.assertEqual([n['text'] for n in self.find(result, 'bd-cell-text')], ['배포', '—'])

    def test_worker_timeline_groups_bars(self):
        board = {
            'lanes': [
                board_lane('l1', 'done', worker='deepseek',
                           startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T09:30:00+09:00'),
                board_lane('l2', 'now', worker='deepseek', startedAt='2026-10-03T09:40:00+09:00',
                           lastSignal='2026-10-03T09:55:00+09:00'),
                board_lane('l3', 'left'),
            ],
        }
        result = self.render_dom(board_data(board))
        names = [n['text'] for n in self.find(result, 'bd-tl-nm')]
        self.assertEqual(names, ['deepseek2개 레인'])
        bars = self.find(result, 'bd-bar')
        self.assertEqual([b['text'] for b in bars], ['l1', 'l2'])
        self.assertEqual([b.get('cls') for b in bars], ['bd-bar done', 'bd-bar now'])

    def test_english_labels(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        data = board_data(board)
        data['lang'] = 'en'
        result = self.render_dom(data)
        self.assertEqual(self.lane_node(result, 'l1')['kids'][0]['text'], 'l1l1 작업Unassigned')
        self.assertEqual(self.find(result, 'bd-wk')[0]['text'], 'Unassigned')
        self.assertEqual([n['text'] for n in self.find(result, 'bd-grp')], ['▾In progress1'])

    def test_demo_epic_has_exactly_one_stalled_lane(self):
        with open(DEMO_EPIC, encoding='utf-8') as f:
            data = json.load(f)
        # 데모의 now 는 14:30 이다. 그 시각으로 볼 때 정체는 SHOP-208 하나뿐이어야 한다.
        result = self.render_dom(data, view='2026-10-07T14:30:00+09:00')
        stalled = [n for n in self.find(result, 'bd-ago') if 'stall' in (n.get('cls') or '').split()]
        self.assertEqual([n['text'] for n in stalled], ['18분 전'])
        active = self.lane_node(result, 'SHOP-205')
        self.assertIn('bd-cell now', [k.get('cls') for k in active['kids']])
        self.assertEqual([n['text'] for n in self.find(result, 'bd-tag')], ['정체 18분', '막힘'])

    def test_saved_board_state_is_applied(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'done', stage='검증'), board_lane('l2', 'now', stage='구현')]}
        result = self.render_dom(
            board_data(board),
            storage=self.board_storage({'tab': 'time', 'open': ['l2'], 'closed': {'finished': False}}),
        )
        self.assertEqual([n['attrs'].get('aria-selected') for n in self.find(result, 'bd-tab')],
                         ['false', 'true'])
        self.assertIn('open', (self.lane_detail(result, 'l2').get('cls') or '').split())
        self.assertNotIn('open', (self.lane_detail(result, 'l1').get('cls') or '').split())
        self.assertEqual([n.get('cls') for n in self.find(result, 'bd-grp')],
                         ['bd-grp active', 'bd-grp finished'])

    def test_stale_saved_lane_id_is_ignored(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), storage=self.board_storage({'open': ['gone']}))
        self.assertNotIn('open', (self.lane_detail(result, 'l1').get('cls') or '').split())
        self.assertEqual([n['text'] for n in self.find(result, 'bd-grp')], ['▾진행 중1'])

    def test_rows_and_group_heads_are_keyboard_buttons(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'done', stage='검증'), board_lane('l2', 'now', stage='구현')]}
        result = self.render_dom(board_data(board))
        lane = self.lane_node(result, 'l2')
        self.assertEqual(lane['attrs']['tabindex'], '0')
        self.assertEqual(lane['attrs']['role'], 'button')
        self.assertEqual(lane['attrs']['aria-expanded'], 'false')
        heads = self.find(result, 'bd-grp')
        for head in heads:
            self.assertEqual(head['attrs']['tabindex'], '0')
            self.assertEqual(head['attrs']['role'], 'button')
        # 펼쳐진 진행 그룹과 접힌 채로 시작하는 완료 그룹이 상태를 그대로 알린다
        self.assertEqual([h['attrs']['aria-expanded'] for h in heads], ['true', 'false'])
        self.assertEqual([h.get('cls') for h in heads], ['bd-grp active', 'bd-grp finished closed'])

    def test_space_on_a_row_toggles_like_a_click(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board),
                                 keys=[{'cls': 'bd-row', 'lane': 'l1', 'key': ' '}])
        self.assertEqual(self.saved_board_state(result)['open'], ['l1'])
        self.assertIn('open', (self.lane_detail_after(result, 'l1').get('cls') or '').split())
        self.assertEqual(self.lane_node_after(result, 'l1')['attrs']['aria-expanded'], 'true')

    def test_enter_on_a_group_head_toggles_like_a_click(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'done', stage='검증'), board_lane('l2', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), keys=[{'cls': 'bd-grp', 'nth': 0, 'key': 'Enter'}])
        self.assertEqual(self.saved_board_state(result)['closed'], {'active': True})
        head = self.find_in(result['nodesAfter'], 'bd-grp')[0]
        self.assertEqual(head['attrs']['aria-expanded'], 'false')
        self.assertIn('closed', head.get('cls').split())

    def test_other_keys_do_not_toggle(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board),
                                 keys=[{'cls': 'bd-row', 'lane': 'l1', 'key': 'Tab'}])
        # 토글이 일어나지 않으면 보드 상태를 저장할 일 자체가 없다
        self.assertNotIn(BOARD_STATE_KEY, result['storage'])

    def test_default_stall_threshold_is_ten_minutes(self):
        board = {'stages': BOARD_STAGES, 'lanes': [
            board_lane('nine', 'now', stage='구현', lastSignal='2026-10-03T09:51:00+09:00'),
            board_lane('eleven', 'now', stage='구현', lastSignal='2026-10-03T09:49:00+09:00'),
        ]}
        result = self.render_dom(board_data(board))
        self.assertIn('bd-cell now', [k.get('cls') for k in self.lane_node(result, 'nine')['kids']])
        self.assertIn('bd-cell stall', [k.get('cls') for k in self.lane_node(result, 'eleven')['kids']])

    def test_focus_on_a_row_is_remembered_with_its_key(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), focusins=[{'cls': 'bd-row', 'lane': 'l1'}])
        self.assertEqual(json.loads(result['storage'][BOARD_FOCUS_KEY]),
                         {'key': 'row:l1', 'at': FIXED_NOW_MS})

    def test_focus_on_a_group_head_is_remembered_with_its_key(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), focusins=[{'cls': 'bd-grp', 'nth': 0}])
        self.assertEqual(json.loads(result['storage'][BOARD_FOCUS_KEY]),
                         {'key': 'grp:active', 'at': FIXED_NOW_MS})

    def focus_record(self, key, at=None):
        return {BOARD_FOCUS_KEY: json.dumps({'key': key, 'at': FIXED_NOW_MS if at is None else at})}

    def test_recent_focus_record_is_restored(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), storage=self.focus_record('row:l1'))
        self.assertIn('[data-focus-key="row:l1"]', result['queried'])

    def test_stale_focus_record_is_left_alone(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board),
                                 storage=self.focus_record('row:l1', at=FIXED_NOW_MS - 60000))
        self.assertNotIn('[data-focus-key="row:l1"]', result['queried'])

    def test_view_button_focus_is_restored_by_id(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), storage=self.focus_record('id:v-c'))
        self.assertIn('[id="v-c"]', result['queried'])

    def test_board_interactions_are_saved(self):
        board = {'stages': BOARD_STAGES,
                 'lanes': [board_lane('l1', 'done', stage='검증'), board_lane('l2', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), clicks=[
            {'cls': 'bd-tab', 'nth': 1},
            {'cls': 'bd-row', 'lane': 'l2'},
            {'cls': 'bd-grp', 'nth': 0},
        ])
        self.assertEqual(self.saved_board_state(result),
                         {'tab': 'time', 'open': ['l2'], 'closed': {'active': True}})

    def test_done_time_is_not_a_signal(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane(
            'l1', 'now', stage='구현',
            startedAt='2026-10-03T09:00:00+09:00', doneAt='2026-10-03T09:58:00+09:00')]}
        result = self.render_dom(board_data(board))
        self.assertEqual([n['text'] for n in self.find(result, 'bd-ago')], ['1시간 전'])
        self.assertIn('bd-ago stall', [n.get('cls') for n in self.find(result, 'bd-ago')])

    def bd_scroll_left(self, result, after_clicks=False):
        trees = (result['nodesAfter'] if after_clicks else result['nodes']).values()
        for tree in trees:
            for node in iter_nodes(tree):
                if 'bd-scroll' in (node.get('cls') or '').split():
                    return node.get('scrollLeft', 0)
        self.fail('bd-scroll 을 찾지 못했다')

    def test_saved_scroll_is_restored(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(board_data(board), storage=self.board_storage({'scrollLeft': 120}))
        self.assertEqual(self.bd_scroll_left(result), 120)

    def test_scroll_is_restored_when_returning_to_stage_tab(self):
        board = {'stages': BOARD_STAGES, 'lanes': [board_lane('l1', 'now', stage='구현')]}
        result = self.render_dom(
            board_data(board),
            storage=self.board_storage({'scrollLeft': 120, 'tab': 'time'}),
            clicks=[{'cls': 'bd-tab', 'nth': 0}],
        )
        # 저장된 탭이 「작업자 × 시간」이면 단계 패널이 숨어 있어 복원하지 않는다.
        self.assertEqual(self.bd_scroll_left(result), 0)
        self.assertEqual(self.bd_scroll_left(result, after_clicks=True), 120)


class RefreshTest(unittest.TestCase):
    """세션 페이지가 문서를 다시 로드하지 않고 같은 주소의 데이터만 받아 다시 그리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-refresh-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.example = load_example()
        self.key = 'progress:%s:%s' % (self.example['key'], self.example['title'])
        self.html = self.render(self.example, 'first')
        # 완료가 하나 늘어난 데이터. 갱신이 이 값을 화면에 옮기는지 본다.
        self.next_html = self.render(self.done_version(), 'second')

    def done_version(self):
        data = load_example()
        for item in data['items']:
            if item['id'] == 's2d':
                item['state'] = 'done'
        return data

    def render(self, data, name):
        path = os.path.join(self.tmp, name + '.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        out = os.path.join(self.tmp, name + '.html')
        r = run_render(path, out, env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def loopback(self, href='http://127.0.0.1:47320/deadhd-x.html#top'):
        return {'location': {'protocol': 'http:', 'hostname': '127.0.0.1', 'href': href},
                'currentScript': False, 'hidden': False}

    def refresh(self, cases, storage=None):
        result = run_linkify_harness(self.html, {'refresh': cases}, fixed_now=FIXED_NOW, storage=storage)
        return result['refresh']

    def ticks(self, cases, storage=None):
        return self.refresh(cases, storage)['ticks']

    def test_http_loopback_fetches_and_redraws(self):
        cases = self.loopback()
        cases['pages'] = [self.next_html]
        out = self.refresh(cases)
        tick = out['ticks'][0]
        self.assertEqual(tick['fetched'][0]['url'], 'http://127.0.0.1:47320/deadhd-x.html')
        self.assertEqual(tick['fetched'][0]['opts']['cache'], 'no-store')
        self.assertEqual(out['reloads'], 0)
        self.assertEqual(tick['pending'], 1)
        self.assertEqual(tick['nodes']['countB']['text'], '4/8')
        self.assertEqual(json.loads(tick['storage'][self.key + ':states'])['s2d'], 'done')
        self.assertTrue(tick['notice']['hidden'])

    def test_user_view_state_survives_refresh(self):
        cases = self.loopback()
        cases.update({'pages': [self.next_html],
                      'toggles': [{'g': 'done', 'open': False}], 'flowScroll': 120})
        view = json.dumps({'v': 'a', 'o': 'land', 'chip': 'done'}, ensure_ascii=False)
        tick = self.ticks(cases, storage={self.key + ':view': view})[0]
        self.assertIn('<details data-g="done">', tick['compact'])
        self.assertNotIn('<details data-g="done" open', tick['compact'])
        self.assertIn('<details data-g="left" open', tick['compact'])
        self.assertEqual(json.loads(tick['storage'][self.key + ':view'])['g'], {'done': False})
        self.assertEqual(tick['nodes']['flow']['scrollLeft'], 120)

    def test_fetch_failure_shows_notice_then_recovers(self):
        cases = self.loopback()
        cases['pages'] = [None, self.next_html]
        first, second = self.ticks(cases)[:2]
        self.assertFalse(first['notice']['hidden'])
        self.assertIn('최신 상태를 불러오지 못하고 있어요', first['notice']['text'])
        self.assertEqual(first['nodes']['countB']['text'], '3/8')
        self.assertEqual(first['pending'], 1)
        self.assertTrue(second['notice']['hidden'])

    def test_http_error_counts_as_failure(self):
        cases = self.loopback()
        cases['pages'] = [{'status': 500}]
        tick = self.ticks(cases)[0]
        self.assertFalse(tick['notice']['hidden'])
        self.assertIn('최신 상태를 불러오지 못하고 있어요', tick['notice']['text'])

    def test_template_change_triggers_reload(self):
        block = script_block(self.html)
        changed = self.html.replace('<script>' + block + '</script>',
                                    '<script>' + block + '/*changed*/</script>', 1)
        self.assertNotEqual(changed, self.html)
        cases = self.loopback()
        cases.update({'pages': [changed], 'currentScript': True})
        self.assertEqual(self.refresh(cases)['reloads'], 1)

        same = self.loopback()
        same.update({'pages': [self.next_html], 'currentScript': True})
        result = self.refresh(same)
        self.assertEqual(result['reloads'], 0)
        self.assertEqual(result['ticks'][0]['nodes']['countB']['text'], '4/8')

    def test_file_url_reloads_instead_of_fetching(self):
        cases = {'location': {'protocol': 'file:', 'hostname': '', 'href': 'file:///tmp/deadhd-x.html'},
                 'pages': [self.next_html], 'currentScript': False, 'hidden': False}
        out = self.refresh(cases)
        self.assertEqual(out['reloads'], 1)
        self.assertEqual(out['fetched'], [])

    def test_shared_copy_never_refreshes(self):
        for host in ('share.onorca.dev', 'claude.ai'):
            with self.subTest(host=host):
                cases = {'location': {'protocol': 'https:', 'hostname': host,
                                      'href': 'https://%s/a' % host},
                         'pages': [self.next_html], 'currentScript': False, 'hidden': False}
                out = self.refresh(cases)
                self.assertEqual(out['pending'], 0)
                self.assertEqual(out['fetched'], [])
                self.assertEqual(out['reloads'], 0)
                self.assertFalse(out['ticks'][0]['scheduled'])

    def test_http_page_never_falls_back_to_reload(self):
        cases = self.loopback()
        cases.update({'pages': [self.next_html, None, self.next_html], 'currentScript': True})
        out = self.refresh(cases)
        self.assertEqual([t['reloads'] for t in out['ticks']], [0, 0, 0])
        self.assertEqual(out['reloads'], 0)

    def test_unreadable_data_shows_notice(self):
        broken = self.html.replace(data_block(self.html), '{', 1)
        notice = run_linkify_harness(broken, fixed_now=FIXED_NOW)['nodes']['notice']
        self.assertEqual(notice['text'], '데이터를 읽지 못했어요')
        self.assertNotIn('hidden', notice)

    def test_script_text_in_data_does_not_trigger_reload(self):
        # 데이터 블록이 코드 블록보다 앞에 있다. 본문의 script 태그 글자가 코드 블록으로 잡히면 매 틱 재로드된다.
        data = self.done_version()
        data['goal'] = 'XSS 점검: <script> 태그가 본문에 있어도 안전해야 한다'
        cases = self.loopback()
        cases.update({'pages': [self.render(data, 'scripty')], 'currentScript': True})
        out = self.refresh(cases)
        self.assertEqual(out['reloads'], 0)
        self.assertEqual(out['ticks'][0]['nodes']['countB']['text'], '4/8')

    def test_hidden_tab_skips_fetch_until_visible(self):
        cases = self.loopback()
        cases.update({'pages': [self.next_html], 'hidden': True, 'visibility': True})
        ticks = self.ticks(cases)
        self.assertEqual(ticks[0]['fetched'], [])
        self.assertEqual(ticks[0]['pending'], 0)
        self.assertEqual(len(ticks[1]['fetched']), 1)
        self.assertEqual(ticks[1]['pending'], 1)


class HubRefreshTest(unittest.TestCase):
    """허브도 세션 페이지와 같은 규칙으로 갱신하는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-hub-refresh-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.one = self.state_dir('one', ('a',))
        self.two = self.state_dir('two', ('a', 'b'))
        self.html = self.render(self.one, 'hub-one.html')
        self.next_html = self.render(self.two, 'hub-two.html')

    def state_dir(self, name, sessions):
        path = os.path.join(self.tmp, name)
        os.makedirs(path)
        for i, session in enumerate(sessions):
            page = os.path.join(self.tmp, name + '-' + session + '.html')
            with open(page, 'w', encoding='utf-8') as f:
                f.write('<html></html>')
            state = {
                'sessionId': session,
                'out': page,
                'view': None,
                'status': 'idle',
                'since': '2026-10-03T09:%02d:00+09:00' % (50 - i * 10),
                'updatedAt': FIXED_NOW,
                'message': None,
                'lastTool': None,
                'backgroundTasks': [],
                'compactions': {'count': 0, 'lastAt': None},
                'cwd': '/tmp',
                'summary': {
                    'title': session + ' 제목', 'key': session.upper(), 'keyHref': None, 'lang': 'ko',
                    'updated': None, 'counts': {'done': 1, 'now': 0, 'side': 0, 'left': 1, 'blocked': 0},
                    'total': 2, 'states': ['done', 'left'], 'nowLabel': None,
                    'eta': None, 'etaCalibrated': None, 'renderedAt': FIXED_NOW,
                    'hooked': True, 'allDone': False,
                },
            }
            with open(os.path.join(path, session + '.json'), 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False)
        return path

    def render(self, state_dir, name):
        out = os.path.join(self.tmp, name)
        r = run_hub(state_dir, out=out, env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def loopback(self):
        return {'protocol': 'http:', 'hostname': '127.0.0.1',
                'href': 'http://127.0.0.1:47320/deadhd-hub.html'}

    def refresh(self, cases):
        result = run_hub_harness(self.html, fixed_now=FIXED_NOW, refresh=cases)
        return result['refresh']

    def test_hub_script_text_in_data_does_not_trigger_reload(self):
        # 세션 제목에 script 태그 글자가 있어도 코드 블록 비교가 데이터 블록 안에서 걸리면 안 된다.
        scripty = self.state_dir('scripty', ('a', 'b'))
        state_path = os.path.join(scripty, 'b.json')
        with open(state_path, encoding='utf-8') as f:
            state = json.load(f)
        state['summary']['title'] = 'XSS <script> 점검'
        with open(state_path, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
        cases = {'location': self.loopback(), 'pages': [self.render(scripty, 'hub-scripty.html')],
                 'currentScript': True, 'hidden': False}
        out = self.refresh(cases)
        self.assertEqual(out['reloads'], 0)
        self.assertIn('세션 2', out['ticks'][0]['nodes']['h1']['text'])

    def test_hub_fetches_and_redraws(self):
        out = self.refresh({'location': self.loopback(), 'pages': [self.next_html]})
        tick = out['ticks'][0]
        self.assertEqual(tick['nodes']['h1']['text'], '세션 2 · 나를 기다리는 세션 2')
        self.assertEqual(tick['pending'], 1)
        self.assertEqual(out['reloads'], 0)

    def test_hub_fetch_failure_shows_notice(self):
        out = self.refresh({'location': self.loopback(), 'pages': [None]})
        tick = out['ticks'][0]
        self.assertFalse(tick['notice']['hidden'])
        self.assertIn('최신 상태를 불러오지 못하고 있어요', tick['notice']['text'])

    def test_hub_file_url_reloads(self):
        out = self.refresh({'location': {'protocol': 'file:', 'hostname': '',
                                         'href': 'file:///tmp/deadhd-hub.html'},
                            'pages': [self.next_html]})
        self.assertEqual(out['reloads'], 1)
        self.assertEqual(out['fetched'], [])

    def test_hub_shared_copy_never_refreshes(self):
        out = self.refresh({'location': {'protocol': 'https:', 'hostname': 'claude.ai',
                                         'href': 'https://claude.ai/a'},
                            'pages': [self.next_html]})
        self.assertEqual(out['pending'], 0)
        self.assertEqual(out['fetched'], [])
        self.assertEqual(out['reloads'], 0)


# 페이지와 허브가 「낡음」을 판정할 때 보는 세션의 모양. render.py 의 live_payload 와 같다.
LIVE_WORKING = {
    'status': 'working',
    'since': FIXED_NOW,
    'message': None,
    'lastTool': None,
    'backgroundTasks': [],
    'compactions': {'count': 0, 'lastAt': None},
    'offAt': None,
}


def minutes_later(iso, minutes):
    return (datetime.fromisoformat(iso) + timedelta(minutes=minutes)).isoformat()


class StaleMarkTest(unittest.TestCase):
    """데이터 파일이 오래된 채 작업이 이어지는 세션을 낡음으로 그리는지 확인한다."""

    def setUp(self):
        if NODE is None:
            self.skipTest('node 가 없어 템플릿 스크립트를 실행할 수 없다')
        self.tmp = tempfile.mkdtemp(prefix='progress-stale-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.page = self.render_page()

    def render_page(self):
        path = os.path.join(self.tmp, 'data.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(load_example(), f, ensure_ascii=False)
        out = os.path.join(self.tmp, 'page.html')
        r = run_render(path, out, env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            return f.read()

    def page_nodes(self, minutes, patch=None, drop=()):
        payload = parse_block(data_block(self.page))
        for key in drop:
            payload.pop(key, None)
        payload.update(patch or {})
        html = self.page.replace(data_block(self.page), json.dumps(payload, ensure_ascii=False), 1)
        return run_linkify_harness(html, fixed_now=minutes_later(FIXED_NOW, minutes))['nodes']

    def meta(self, nodes):
        return list(iter_nodes(nodes['meta']))

    def meta_texts(self, nodes):
        return [n['text'] for n in self.meta(nodes)]

    def test_page_marks_a_working_session_that_fell_behind(self):
        nodes = self.page_nodes(45, patch={'live': LIVE_WORKING})
        texts = self.meta_texts(nodes)

        self.assertIn('마지막 갱신 45분 전', texts)
        stale = [n for n in self.meta(nodes) if 'stale' in (n.get('cls') or '').split()]
        self.assertEqual([n['text'] for n in stale], ['낡음'])

    def test_page_updated_span_carries_the_absolute_time(self):
        nodes = self.page_nodes(45, patch={'live': LIVE_WORKING})
        updated = next(n for n in self.meta(nodes) if n['text'] == '마지막 갱신 45분 전')

        self.assertEqual((updated.get('attrs') or {}).get('title'), '10:00')

    def test_page_leaves_a_fresh_session_unmarked(self):
        texts = self.meta_texts(self.page_nodes(20, patch={'live': LIVE_WORKING}))

        self.assertIn('마지막 갱신 20분 전', texts)
        self.assertNotIn('낡음', texts)

    def test_page_leaves_a_waiting_session_unmarked(self):
        nodes = self.page_nodes(45, patch={'live': dict(LIVE_WORKING, status='idle')})

        self.assertNotIn('낡음', self.meta_texts(nodes))

    def test_page_leaves_a_session_waiting_for_permission_unmarked(self):
        nodes = self.page_nodes(45, patch={'live': dict(LIVE_WORKING, status='waiting_permission')})

        self.assertNotIn('낡음', self.meta_texts(nodes))

    def test_page_leaves_a_finished_checklist_unmarked(self):
        done = [dict(item, state='done') for item in load_example()['items']]
        nodes = self.page_nodes(45, patch={'live': LIVE_WORKING, 'items': done})

        self.assertNotIn('낡음', self.meta_texts(nodes))

    def test_page_leaves_a_session_turned_off_unmarked(self):
        nodes = self.page_nodes(45, patch={'live': dict(LIVE_WORKING, offAt=FIXED_NOW)})

        self.assertNotIn('낡음', self.meta_texts(nodes))

    def test_page_falls_back_to_the_summary_time_without_a_data_time(self):
        nodes = self.page_nodes(45, patch={'live': LIVE_WORKING}, drop=('dataAt',))
        texts = self.meta_texts(nodes)

        self.assertIn('마지막 갱신 2026-10-01 09:30 KST', texts)
        self.assertNotIn('낡음', texts)

    def hub_nodes(self, minutes, status='working', data_at=True, all_done=False, tool_at=None):
        name = 'hub-%s%s%s' % (status, '-done' if all_done else '', '-nodata' if not data_at else '')
        state_dir = os.path.join(self.tmp, name)
        os.makedirs(state_dir, exist_ok=True)
        page = os.path.join(self.tmp, 'hub-session.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write('<html></html>')
        summary = {
            'title': '작업 세션', 'key': 'SHOP-1', 'keyHref': None, 'lang': 'ko',
            'updated': None, 'counts': {'done': 3, 'now': 1, 'side': 0, 'left': 1, 'blocked': 0},
            'total': 5, 'states': ['done', 'done', 'done', 'now', 'left'], 'nowLabel': '배포 검증',
            'eta': None, 'etaCalibrated': None, 'renderedAt': FIXED_NOW,
            'hooked': True, 'allDone': all_done,
        }
        if data_at:
            summary['dataAt'] = FIXED_NOW
        tool = {'name': 'Bash', 'at': tool_at, 'durationMs': None} if tool_at else None
        state = {
            'sessionId': 'a', 'out': page, 'view': None, 'status': status, 'since': FIXED_NOW,
            'updatedAt': FIXED_NOW, 'message': None, 'lastTool': tool, 'backgroundTasks': [],
            'compactions': {'count': 0, 'lastAt': None}, 'cwd': '/tmp', 'summary': summary,
        }
        with open(os.path.join(state_dir, 'a.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)
        out = os.path.join(state_dir, 'hub.html')
        r = run_hub(state_dir, out=out, env_extra={'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(out, encoding='utf-8') as f:
            html = f.read()
        return run_hub_harness(html, fixed_now=minutes_later(FIXED_NOW, minutes))['nodes']

    def tile_upd(self, nodes):
        return [n for tree in nodes.values() for n in iter_nodes(tree)
                if 'tile-upd' in (n.get('cls') or '').split()]

    def test_hub_marks_a_working_session_that_fell_behind(self):
        tile = self.tile_upd(self.hub_nodes(45))

        self.assertEqual(len(tile), 1)
        self.assertIn('stale', (tile[0].get('cls') or '').split())
        self.assertEqual(tile[0]['text'], '마지막 갱신 45분 전 · 낡음')
        self.assertEqual((tile[0].get('attrs') or {}).get('title'), '10:00')

    def test_hub_leaves_a_fresh_session_unmarked(self):
        tile = self.tile_upd(self.hub_nodes(20))

        self.assertNotIn('stale', (tile[0].get('cls') or '').split())
        self.assertEqual(tile[0]['text'], '마지막 갱신 20분 전')

    def test_hub_marks_a_stalled_session_that_fell_behind(self):
        tool_at = minutes_later(FIXED_NOW, -20)
        tile = self.tile_upd(self.hub_nodes(45, tool_at=tool_at))

        self.assertIn('stale', (tile[0].get('cls') or '').split())
        self.assertIn('낡음', tile[0]['text'])

    def test_hub_leaves_a_waiting_session_unmarked(self):
        tile = self.tile_upd(self.hub_nodes(45, status='idle'))

        self.assertNotIn('낡음', tile[0]['text'])

    def test_hub_leaves_a_finished_session_unmarked(self):
        tile = self.tile_upd(self.hub_nodes(45, all_done=True))

        self.assertNotIn('낡음', tile[0]['text'])

    def test_hub_falls_back_to_the_state_time_without_a_data_time(self):
        tile = self.tile_upd(self.hub_nodes(45, data_at=False))

        self.assertEqual(tile[0]['text'], '마지막 갱신 10:00')
        self.assertNotIn('stale', (tile[0].get('cls') or '').split())


CHROME = os.environ.get('CHROME') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'


class ChromeCDP:
    """헤드리스 Chrome 을 띄우고 DevTools 프로토콜로 뷰포트를 바꾼다.

    Chrome 의 --window-size 는 500px 아래로 내려가지 않아 375px 뷰포트를 만들 수 없다.
    Emulation.setDeviceMetricsOverride 로 뷰포트만 바꾼다.
    """

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix='deadhd-cdp-')
        self.proc = subprocess.Popen(
            [CHROME, '--headless=new', '--disable-gpu', '--no-first-run',
             '--no-default-browser-check', '--remote-debugging-port=0',
             '--user-data-dir=' + self.dir, 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = os.path.join(self.dir, 'DevToolsActivePort')
        for _ in range(100):
            if os.path.exists(port_file) and os.path.getsize(port_file) > 0:
                break
            time.sleep(0.1)
        port = int(open(port_file, encoding='utf-8').read().splitlines()[0])
        target = next(t for t in json.load(urllib.request.urlopen(
            'http://127.0.0.1:%d/json/list' % port)) if t['type'] == 'page')
        path = target['webSocketDebuggerUrl'].split('127.0.0.1:%d' % port, 1)[1]
        self.sock = socket.create_connection(('127.0.0.1', port))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            'GET %s HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\n'
            'Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n'
            'Sec-WebSocket-Version: 13\r\n\r\n' % (path, port, key)).encode())
        head = b''
        while b'\r\n\r\n' not in head:
            head += self.sock.recv(4096)
        assert head.startswith(b'HTTP/1.1 101'), head
        self.reader = self.sock.makefile('rb')
        self.next_id = 0

    def _send(self, method, params):
        self.next_id += 1
        payload = json.dumps({'id': self.next_id, 'method': method,
                              'params': params or {}}).encode()
        mask = os.urandom(4)
        length = len(payload)
        if length < 126:
            header = bytes([0x81, 0x80 | length])
        elif length < 65536:
            header = bytes([0x81, 0xFE]) + struct.pack('>H', length)
        else:
            header = bytes([0x81, 0xFF]) + struct.pack('>Q', length)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        return self.next_id

    def _recv(self):
        first, second = self.reader.read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack('>H', self.reader.read(2))[0]
        elif length == 127:
            length = struct.unpack('>Q', self.reader.read(8))[0]
        return json.loads(self.reader.read(length))

    def call(self, method, params=None):
        wanted = self._send(method, params)
        while True:
            message = self._recv()
            if message.get('id') == wanted:
                return message

    def viewport(self, width, height=900):
        self.call('Emulation.setDeviceMetricsOverride', {
            'width': width, 'height': height, 'deviceScaleFactor': 1, 'mobile': False})

    def goto(self, url):
        self.call('Page.navigate', {'url': url})
        deadline = time.time() + 10
        while time.time() < deadline:
            state = self.call('Runtime.evaluate', {
                'expression': 'document.readyState', 'returnByValue': True})
            if state['result']['result'].get('value') == 'complete':
                return
            time.sleep(0.1)
        raise AssertionError('페이지가 10초 안에 로드되지 않았다: ' + url)

    def evaluate(self, expression):
        result = self.call('Runtime.evaluate', {
            'expression': expression, 'returnByValue': True})
        return result['result']['result'].get('value')

    def screenshot(self, clip):
        result = self.call('Page.captureScreenshot', {
            'format': 'png',
            'clip': {'x': clip[0], 'y': clip[1], 'width': clip[2], 'height': clip[3], 'scale': 1},
        })
        return base64.b64decode(result['result']['data'])

    def close(self):
        try:
            self.proc.kill()
            self.proc.wait(timeout=10)
        except Exception:
            pass
        shutil.rmtree(self.dir, True)


def png_pixels(data):
    """Chrome 이 돌려준 8비트 PNG(RGB 또는 RGBA)를 행 단위 픽셀로 푼다."""
    assert data[:8] == b'\x89PNG\r\n\x1a\n', 'PNG 가 아니다'
    pos, idat, width, height, channels = 8, b'', 0, 0, 0
    while pos < len(data):
        length = struct.unpack('>I', data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b'IHDR':
            width, height, depth, color = struct.unpack('>IIBB', body[:10])
            assert depth == 8 and color in (2, 6), (depth, color)
            channels = 3 if color == 2 else 4
        elif kind == b'IDAT':
            idat += body
        elif kind == b'IEND':
            break
    raw = zlib.decompress(idat)
    stride, bpp = width * channels, channels
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(height):
        kind = raw[i]
        i += 1
        line = bytearray(raw[i:i + stride])
        i += stride
        if kind == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif kind == 2:
            for x in range(stride):
                line[x] = (line[x] + prev[x]) & 255
        elif kind == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + prev[x]) >> 1)) & 255
        elif kind == 4:
            for x in range(stride):
                a = line[x - bpp] if x >= bpp else 0
                b = prev[x]
                c = prev[x - bpp] if x >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                guess = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[x] = (line[x] + guess) & 255
        elif kind != 0:
            raise AssertionError('PNG 필터 %d' % kind)
        rows.append(bytes(line))
        prev = line
    return channels, width, height, rows


def pixel_luminance(rgb):
    r, g, b = (srgb_channel(value) for value in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def pixel_contrast(text_rgb, pixel_rgb):
    a, b = pixel_luminance(text_rgb), pixel_luminance(pixel_rgb)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def hide_pixel_noise(cdp):
    cdp.evaluate(
        "(()=>{const s=document.createElement('style');"
        "s.textContent='.viewbar,.theme,.keyhint,.notice,.stars,.ic-sm,.card h3::before"
        "{visibility:hidden!important}';"
        "document.head.appendChild(s);})()")


def measure_worst_contrast(cdp, selector, limit=12):
    """요소를 화면 가운데로 옮기고 글자를 지운 뒤, 그 뒤 실제 픽셀 가운데 가장 나쁜 대비를 잰다."""
    count = cdp.evaluate('document.querySelectorAll(%s).length' % json.dumps(selector))
    worst, where = 99.0, ''
    for index in range(min(count, limit)):
        info = cdp.evaluate(
            "(()=>{const e=document.querySelectorAll(%s)[%d];if(!e)return null;"
            "e.scrollIntoView({block:'center'});"
            "const range=document.createRange();range.selectNodeContents(e);"
            "const r=range.getBoundingClientRect();if(r.width<4||r.height<1)return null;"
            "const c=getComputedStyle(e).color;"
            "e.style.color='transparent';"
            "e.querySelectorAll('*').forEach(x=>x.style.color='transparent');"
            "return [r.x,r.y,r.width,r.height,c,window.scrollX,window.scrollY,"
            "e.textContent.slice(0,24)];})()" % (json.dumps(selector), index))
        if not info:
            continue
        x, y, width, height, color, scroll_x, scroll_y, text = info
        if y < 0:
            height += y
            y = 0
        if width < 4 or height < 1:
            continue
        clip = [x + scroll_x, y + scroll_y, min(width, 400), min(height, 60)]
        png = cdp.screenshot(clip)
        cdp.evaluate(
            "(()=>{const e=document.querySelectorAll(%s)[%d];"
            "e.style.color='';e.querySelectorAll('*').forEach(x=>x.style.color='');})()"
            % (json.dumps(selector), index))
        channels, w, h, rows = png_pixels(png)
        values = [int(v) for v in re.findall(r'[\d.]+', color)[:3]]
        for row in rows:
            for px in range(0, w * channels, channels):
                value = pixel_contrast(values, (row[px], row[px + 1], row[px + 2]))
                if value < worst:
                    worst = value
                    where = '%s %s' % (selector, text)
    return worst, where


GLASS_TOKENS = {
    '--bg': '#EDF1F7', '--glow-1': '#5C9CFF', '--glow-2': '#B9D4FF', '--glow-3': '#2B74E6',
    '--ink': '#191F28', '--body': '#333D4B', '--muted': '#4E5968',
    '--accent': '#191F28', '--accent-ink': '#191F28', '--accent-fill': '#191F28',
    '--accent-soft': 'rgba(25,31,40,.08)', '--req': '#A63F00', '--err': '#B00E28', '--ok': '#0A7F5A',
    '--dot-done': '#10B981', '--dot-now': '#F59E0B', '--dot-side': '#8B5CF6', '--dot-blocked': '#EF4444',
    '--glass-hi': 'rgba(255,255,255,.72)', '--glass-lo': 'rgba(255,255,255,.50)',
    '--part-hi': 'rgba(255,255,255,.66)', '--part-lo': 'rgba(255,255,255,.30)',
    '--hover-hi': 'rgba(255,255,255,.86)', '--hover-lo': 'rgba(255,255,255,.56)',
    '--sel-hi': 'rgba(255,255,255,.98)', '--sel-lo': 'rgba(255,255,255,.86)',
    '--now-hi': 'rgba(255,255,255,.82)', '--now-lo': 'rgba(255,255,255,.62)',
    '--pri-hi': 'rgba(51,61,75,.96)', '--pri-lo': 'rgba(25,31,40,.96)', '--on-pri': '#FFFFFF',
    '--edge': 'rgba(255,255,255,.8)', '--edge-top': '#FFFFFF',
    '--line': 'rgba(25,31,40,.12)',
    '--shadow': '0 20px 50px rgba(25,31,40,.10)', '--part-shadow': '0 2px 10px rgba(25,31,40,.06)',
    '--sel-shadow': '0 12px 28px rgba(25,31,40,.16)',
    '--now-shadow': '0 28px 60px rgba(25,31,40,.18)',
    '--pri-shadow': '0 8px 22px rgba(25,31,40,.22)',
    '--kbd-line': 'rgba(25,31,40,.14)', '--tint': 'rgba(255,255,255,0)',
    '--bar-tint': 'rgba(255,255,255,.35)', '--blur': '22px',
}
GLASS_TOKENS_DARK = {
    '--bg': '#0A0D14', '--glow-1': '#1D56C4', '--glow-2': '#0F2A5E', '--glow-3': '#3C82F0',
    '--ink': '#FFFFFF', '--body': '#C9CDD4', '--muted': '#A3A8B2',
    '--accent': '#FFFFFF', '--accent-ink': '#FFFFFF', '--accent-fill': '#FFFFFF',
    '--accent-soft': 'rgba(255,255,255,.1)', '--req': '#FFBB2F', '--err': '#FF8A94', '--ok': '#4ADE9F',
    '--dot-done': '#34D399', '--dot-now': '#FBBF24', '--dot-side': '#A78BFA', '--dot-blocked': '#F87171',
    '--glass-hi': 'rgba(255,255,255,.12)', '--glass-lo': 'rgba(255,255,255,.04)',
    '--part-hi': 'rgba(255,255,255,.10)', '--part-lo': 'rgba(255,255,255,.03)',
    '--hover-hi': 'rgba(255,255,255,.14)', '--hover-lo': 'rgba(255,255,255,.06)',
    '--sel-hi': 'rgba(255,255,255,.16)', '--sel-lo': 'rgba(255,255,255,.08)',
    '--now-hi': 'rgba(255,255,255,.14)', '--now-lo': 'rgba(255,255,255,.06)',
    '--pri-hi': 'rgba(255,255,255,.96)', '--pri-lo': 'rgba(225,228,234,.92)', '--on-pri': '#191F28',
    '--edge': 'rgba(255,255,255,.14)', '--edge-top': 'rgba(255,255,255,.3)',
    '--line': 'rgba(255,255,255,.12)',
    '--shadow': '0 20px 50px rgba(0,0,0,.5)', '--part-shadow': '0 2px 10px rgba(0,0,0,.25)',
    '--sel-shadow': '0 12px 28px rgba(0,0,0,.45)',
    '--now-shadow': '0 28px 60px rgba(0,0,0,.55)',
    '--pri-shadow': '0 8px 22px rgba(0,0,0,.4)',
    '--kbd-line': 'rgba(255,255,255,.2)', '--tint': 'rgba(0,0,0,.60)',
    '--bar-tint': 'rgba(0,0,0,.6)', '--blur': '22px',
}
def glass_css_section():
    with open(THEMES_CSS, encoding='utf-8') as f:
        css = f.read()
    start = css.rindex('/*', 0, css.index('유리 판 토큰'))
    return css[start:]


def first_block(text, selector):
    for selector_list, body, nested in css_rules(text):
        if selector in selector_members(selector_list):
            return block_vars(body)
    assert False, selector + ' 블록을 찾지 못했다'


def hex_channels(value):
    h = value.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


class GlassRulesTest(unittest.TestCase):
    def setUp(self):
        with open(TEMPLATE, encoding='utf-8') as f:
            self.page = f.read()
        with open(HUB_TEMPLATE, encoding='utf-8') as f:
            self.hub = f.read()
        self.css = glass_css_section()

    def test_tokens_carry_the_listed_values(self):
        light = first_block(self.css, ':root')
        dark = first_block(self.css, ':root[data-theme="dark"]')
        for token, value in GLASS_TOKENS.items():
            with self.subTest(mode='light', token=token):
                self.assertEqual(light[token].strip(), value)
        for token, value in GLASS_TOKENS_DARK.items():
            with self.subTest(mode='dark', token=token):
                self.assertEqual(dark[token].strip(), value)
        system_dark = first_block(self.css, ':root:not([data-theme])')
        for token, value in GLASS_TOKENS_DARK.items():
            with self.subTest(mode='system-dark', token=token):
                self.assertEqual(system_dark[token].strip(), value)

    def test_glass_layers_use_the_listed_blur(self):
        for snippet in ('blur(var(--blur)) saturate(170%)', 'blur(32px) saturate(170%)', 'blur(10px)'):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, self.page)
                self.assertIn(snippet, self.hub)

    def test_panels_draw_one_edge_without_a_border(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                self.assertNotIn('border-left', text)
                self.assertNotIn('transition: all', text)
                self.assertNotIn('transition:all', text)
        self.assertIn('inset 0 1px 0 var(--edge-top), inset 0 0 0 1px var(--edge), var(--shadow)', self.page)
        self.assertIn('inset 0 1px 0 var(--edge-top), inset 0 0 0 1px var(--edge), var(--shadow)', self.hub)

    def test_theme_button_exists_and_reads_the_cookie_first(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                self.assertIn('id="theme"', text)
                self.assertIn('aria-label="다크 모드로"', text)
                self.assertIn('html-theme=', text)
                self.assertIn('path=/', text)
                self.assertIn('localStorage.setItem', text)
                self.assertIn('themeBtn.hidden = !glassTheme()', text)

    def test_glass_layer_reaches_every_theme(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                self.assertNotIn(':root:where(:not([data-theme])', text)
                self.assertIn("['neon', 'synthwave', 'matrix', 'nord', 'paper', 'sakura', 'ink', 'neat']", text)
                self.assertIn('function glassTheme()', text)
        self.assertIn(':root .card', self.page)
        self.assertIn(':root .tile', self.hub)

    def test_keys_read_event_code_and_skip_composition(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                self.assertIn('e.isComposing', text)
                self.assertIn('e.code ===', text)
        for code in ("'KeyK'", "'KeyJ'", "'KeyT'", "'KeyF'", "'Space'", 'Slash'):
            with self.subTest(code=code):
                self.assertIn(code, self.page)
        for code in ("'KeyK'", "'KeyJ'", "'KeyT'", "'Enter'"):
            with self.subTest(code=code):
                self.assertIn(code, self.hub)

    def test_no_fixed_bottom_submit_bar(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            for rule in re.findall(r'\{[^}]*position:\s*fixed[^}]*\}', text, re.S):
                with self.subTest(template=name, rule=rule[:60]):
                    self.assertNotIn('submit', rule.lower())
                    self.assertNotIn('.btn', rule)

    def test_anywhere_is_limited_to_inline_code_and_links(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                body = re.search(r'\nbody \{(.*?)\n\}', text, re.S).group(1)
                self.assertIn('word-break: keep-all', body)
                self.assertIn('overflow-wrap: break-word', body)
            for selector, block in re.findall(r'([^{}]+)\{([^}]*)\}', text):
                if 'overflow-wrap: anywhere' not in block:
                    continue
                with self.subTest(template=name, selector=selector.strip()[:60]):
                    self.assertTrue(
                        re.search(r'\.mono|\ba\b|code', selector),
                        'W1: 본문·제목·문단·표 칸 밖에서 anywhere 를 썼다: ' + selector.strip()[:80])

    def test_pressables_sit_at_least_eight_apart(self):
        rules = []
        for selector in ('.seg-ctl', '.viewbar'):
            block = re.search(re.escape(selector) + r'\s*\{(.*?)\}', self.page, re.S).group(1)
            rules.append((selector, block))
        hub_gap = re.search(r'\.hub-btn:not\(\[hidden\]\) \+ \.star-btn \{([^}]*)\}',
                            self.page).group(1)
        self.assertGreaterEqual(int(re.search(r'gap:\s*(\d+)px', rules[0][1]).group(1)), 8)
        self.assertGreaterEqual(int(re.search(r'gap:\s*(\d+)px', rules[1][1]).group(1)), 8)
        self.assertGreaterEqual(int(re.search(r'margin-left:\s*(\d+)px', hub_gap).group(1)), 8)

    def test_current_items_and_hover_draw_no_line(self):
        current = re.search(re.escape(':root .card.is-current') + r'\s*\{(.*?)\}',
                            self.page, re.S).group(1)
        now = re.search(re.escape(':root .card.now') + r'\s*\{(.*?)\}',
                        self.page, re.S).group(1)
        self.assertIn('outline: none', current)
        self.assertIn('--now-hi', current)
        self.assertNotIn('inset 0 0 0 1.5px', now)
        self.assertNotIn('outline', now)
        self.assertIn('--now-shadow', now)
        hover = re.search(re.escape(':root .tile:hover') + r'\s*\{(.*?)\}',
                          self.hub, re.S).group(1)
        picked = re.search(re.escape(':root .tile.is-current') + r'\s*\{(.*?)\}',
                           self.hub, re.S).group(1)
        self.assertNotIn('--edge-sel', hover)
        self.assertIn('--hover-hi', hover)
        self.assertIn('outline: none', picked)
        self.assertIn('--now-hi', picked)

    def test_keyboard_focus_draws_a_two_pixel_accent_line(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            section = text[text.index('유리 판: system'):]
            with self.subTest(template=name):
                self.assertIn('outline: 2px solid var(--accent); outline-offset: 2px;', section)

    def test_warning_text_uses_the_warning_color(self):
        section = self.page[self.page.index('유리 판: system'):]
        rule = re.search(r'\.card \.ask b[^{]*\{(.*?)\}', section, re.S).group(1)
        self.assertIn('color: var(--req)', rule)

    def test_backdrop_lays_only_blue_glows(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            m = re.search(r'\.backdrop \{[^}]*background:(.*?)\}', text, re.S)
            self.assertIsNotNone(m, name + ' 의 .backdrop 배경을 찾지 못했다')
            background = m.group(1)
            with self.subTest(template=name):
                self.assertEqual(background.count('radial-gradient('), 4)
                self.assertEqual(set(re.findall(r'var\((--[\w-]+)\)', background)),
                                 {'--glow-1', '--glow-2', '--glow-3', '--bg'})
                self.assertEqual(re.findall(r'#[0-9a-fA-F]{3,8}|rgba?\(', background), [])
        light = first_block(self.css, ':root')
        dark = first_block(self.css, ':root[data-theme="dark"]')
        for mode, tokens in (('light', light), ('dark', dark)):
            for token in ('--glow-1', '--glow-2', '--glow-3', '--glow-a', '--glow-b', '--glow-c'):
                with self.subTest(mode=mode, token=token):
                    r, g, b = hex_channels(tokens[token])
                    self.assertTrue(b > r and b > g, '%s 의 %s 가 블루 계열이 아니다' % (mode, token))

    def test_no_solid_blue_button(self):
        old_blues = ('#3182F6', '#1B64DA', '#5C9CF9', '#7DB1FF', '#2562B9',
                     'rgba(49,130,246', 'rgba(92,156,249')
        for name, text in (('page', self.page), ('hub', self.hub), ('css', self.css)):
            with self.subTest(template=name):
                for value in old_blues:
                    self.assertNotIn(value, text)
                self.assertNotIn('background: var(--accent-fill)', text)
                self.assertNotIn('background:var(--accent-fill)', text)
        self.assertEqual(first_block(self.css, ':root')['--accent-fill'].strip(), '#191F28')
        self.assertEqual(first_block(self.css, ':root[data-theme="dark"]')['--accent-fill'].strip(),
                         '#FFFFFF')

    def test_links_are_underlined_in_the_glass_scope(self):
        section = self.page[self.page.index('유리 판: system'):]
        m = re.search(r'([^{}]+)\{\s*text-decoration: underline[^}]*\}', section)
        self.assertIsNotNone(m, '링크 밑줄 규칙을 찾지 못했다')
        for selector in ('.card .ev a', '.cx-ev a', '.cx-subs a', '.cx-key', 'h1 .key a'):
            with self.subTest(selector=selector):
                self.assertIn(selector, m.group(1))


STATE_TOKENS = ('--done', '--now', '--side', '--blocked', '--left')


def css_blocks(text, selector):
    return [m.group(1) for m in
            re.finditer(re.escape(selector) + r'\s*\{([^}]*)\}', text, re.S)]


def css_block_text(text, selector):
    return '\n'.join(css_blocks(text, selector))


NEAT = ':root[data-theme="neat"]'


def neat_color_rules(text, prop='color'):
    """neat 로 시작하는 선택자마다 그 규칙이 정한 prop(기본 color) 값을 모은다."""
    found = {}
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', text):
        m = re.search(r'(?:^|;)\s*' + re.escape(prop) + r':\s*([^;]+?)\s*(?:;|$)', body)
        if not m:
            continue
        for sel in selectors.split(','):
            sel = ' '.join(sel.split())
            if sel.startswith(NEAT + ' '):
                found[sel[len(NEAT) + 1:]] = m.group(1)
    return found


class NeatTextInkTest(unittest.TestCase):
    """neat 의 상태 글자는 흰 바탕 4.5:1 이상인 글자용 값을 쓰고, 상태색 원값은 막대·점에만 남는다."""

    INK = {'--now-ink': '#0b6fb8', '--done-ink': '#027a4a', '--blocked-ink': '#c02535'}

    def setUp(self):
        with open(THEMES_CSS, encoding='utf-8') as f:
            self.tokens = theme_tokens(f.read(), NEAT)
        with open(TEMPLATE, encoding='utf-8') as f:
            page = f.read()
        self.page = neat_color_rules(page)
        self.board = neat_color_rules(page, '--bd-c')
        with open(HUB_TEMPLATE, encoding='utf-8') as f:
            self.hub = neat_color_rules(f.read())

    def test_ink_tokens_are_readable_on_white_and_the_page_background(self):
        for token, value in self.INK.items():
            with self.subTest(token=token):
                self.assertEqual(self.tokens[token].strip().lower(), value)
                for bg in ('#ffffff', self.tokens['--bg'].strip()):
                    self.assertGreaterEqual(contrast_ratio(value, bg), 4.5, '%s on %s' % (token, bg))

    def test_bars_and_dots_keep_the_bright_state_colors(self):
        self.assertEqual(self.tokens['--now'].strip().lower(), '#50b4ff')
        self.assertEqual(self.tokens['--done'].strip().lower(), '#03b26c')
        self.assertEqual(self.tokens['--blocked'].strip().lower(), '#f04452')

    def test_status_text_uses_the_ink_values(self):
        expected = (
            (self.page, '.sub-s.run', 'var(--now-ink)'),
            (self.page, '.fnode.now .sub', 'var(--now-ink)'),
            (self.page, '.nflow-when.when-now', 'var(--now-ink)'),
            (self.page, '.lnk:hover', 'var(--now-ink)'),
            (self.page, '.cx-subs .done .g', 'var(--done-ink)'),
            (self.page, '.meta .stale', 'var(--blocked-ink)'),
            (self.page, '.sub-s.blocked', 'var(--blocked-ink)'),
            (self.page, '.card .ask b', 'var(--blocked-ink)'),
            (self.page, '.nflow-when.when-past', 'var(--blocked-ink)'),
            (self.page, '.notice', 'var(--blocked-ink)'),
            (self.page, '.fnode .when-now', 'var(--now-ink)'),
            (self.page, '.ca-strip .now small', 'var(--now-ink)'),
            (self.page, '.cx-subs .now .g', 'var(--now-ink)'),
            (self.page, '.bd-cell.now .bd-note', 'var(--now-ink)'),
            (self.page, '.fnode.blocked .sub', 'var(--blocked-ink)'),
            (self.page, '.fnode .when-past', 'var(--blocked-ink)'),
            (self.page, '.cmp-row.risk .num', 'var(--blocked-ink)'),
            (self.page, '.cx-card .cx-ask b', 'var(--blocked-ink)'),
            (self.page, '.bd-cell.blocked .bd-note', 'var(--blocked-ink)'),
            (self.page, '.bd-cell.stall .bd-note', 'var(--blocked-ink)'),
            (self.page, '.bd-ago.stall', 'var(--blocked-ink)'),
            (self.board, '.bd-grp.active', 'var(--now-ink)'),
            (self.board, '.bd-grp.finished', 'var(--done-ink)'),
            (self.board, '.bd-grp.attention', 'var(--blocked-ink)'),
            (self.board, '.bd-attn-row.stall', 'var(--blocked-ink)'),
            (self.board, '.bd-attn-row.blocked', 'var(--blocked-ink)'),
            (self.hub, '.tile-upd.stale', 'var(--blocked-ink)'),
            (self.hub, '.notice', 'var(--blocked-ink)'),
        )
        for rules, selector, value in expected:
            with self.subTest(selector=selector):
                self.assertEqual(rules.get(selector), value)

    def test_no_neat_text_rule_uses_a_bright_state_color(self):
        for name, rules in (('page', self.page), ('hub', self.hub), ('board', self.board)):
            for selector, value in rules.items():
                with self.subTest(surface=name, selector=selector):
                    self.assertNotRegex(value, r'var\(--(now|done|blocked)(-2|-deep)?\)')

    def test_ticket_key_is_not_painted_with_a_state_color(self):
        self.assertNotIn('.cx-key', self.page)


class UnifiedThemeTest(unittest.TestCase):
    """아홉 테마가 같은 유리 판과 고정 상태 색을 쓰는지 확인한다."""

    def setUp(self):
        with open(THEMES_CSS, encoding='utf-8') as f:
            self.css = f.read()
        with open(TEMPLATE, encoding='utf-8') as f:
            self.page = f.read()
        with open(HUB_TEMPLATE, encoding='utf-8') as f:
            self.hub = f.read()

    def test_every_theme_defines_glass_and_state_tokens(self):
        themes = [('default', ':root'), ('dark', ':root[data-theme="dark"]')]
        themes += [(theme, ':root[data-theme="%s"]' % theme) for theme in EXTRA_THEMES]
        for label, selector in themes:
            tokens = theme_tokens(self.css, selector)
            with self.subTest(theme=label):
                for token in GLASS_TOKENS:
                    self.assertIn(token, tokens)
                for token in STATE_TOKENS:
                    self.assertIn(token, tokens)

    def test_base_panel_tokens_reach_every_named_theme(self):
        panels = (
            ('dark', ':root[data-theme="dark"]', ('neon', 'synthwave', 'matrix', 'nord', 'ink')),
            ('light', ':root[data-theme="light"]', ('paper', 'sakura')),
        )
        for panel, base_selector, themes in panels:
            base = theme_tokens(self.css, base_selector)
            for theme in themes:
                tokens = theme_tokens(self.css, ':root[data-theme="%s"]' % theme)
                with self.subTest(panel=panel, theme=theme):
                    missing = [token for token in base if token not in tokens]
                    self.assertEqual(missing, [], '%s 판 테마 %s 가 물려받지 못한 토큰: %s'
                                     % (panel, theme, ', '.join(missing)))

    def test_os_dark_fallback_block_does_not_outrank_theme_blocks(self):
        # :not() 를 늘리면 우선순위가 (0,2,0) 인 유리 블록을 이겨 OS 다크에서 테마 바탕·빛을 덮어쓴다
        for media in re.findall(r'@media \(prefers-color-scheme: dark\) \{(.*?)\n\}', self.css, re.S):
            for selector in re.findall(r'^\s*(:root[^{]*?)\s*\{', media, re.M):
                if ':not([data-theme="light"])' in selector:
                    with self.subTest(selector=selector):
                        self.assertTrue(selector.startswith(':root:where('), selector)

    def test_state_colors_are_shared_within_dark_and_light_panels(self):
        dark = theme_tokens(self.css, ':root[data-theme="dark"]')
        for theme in ('neon', 'synthwave', 'matrix', 'nord', 'ink'):
            tokens = theme_tokens(self.css, ':root[data-theme="%s"]' % theme)
            for token in STATE_TOKENS:
                with self.subTest(panel='dark', theme=theme, token=token):
                    self.assertEqual(tokens[token].strip().lower(), dark[token].strip().lower())
        light = theme_tokens(self.css, ':root')
        for theme in ('paper', 'sakura'):
            tokens = theme_tokens(self.css, ':root[data-theme="%s"]' % theme)
            for token in STATE_TOKENS:
                with self.subTest(panel='light', theme=theme, token=token):
                    self.assertEqual(tokens[token].strip().lower(), light[token].strip().lower())

    def test_light_panel_themes_ignore_the_os_dark_media_block(self):
        for theme in ('paper', 'sakura'):
            selector = ':root[data-theme="%s"]' % theme
            os_light = theme_tokens_os(self.css, selector)
            os_dark = theme_tokens_os(self.css, selector, os_dark=True)
            for token in STATE_TOKENS:
                with self.subTest(theme=theme, token=token):
                    self.assertEqual(os_dark[token].strip().lower(),
                                     os_light[token].strip().lower())

    def test_dark_panel_themes_keep_dark_state_colors_in_os_dark(self):
        dark = theme_tokens_os(self.css, ':root[data-theme="dark"]', os_dark=True)
        for theme in ('neon', 'synthwave', 'matrix', 'nord', 'ink'):
            tokens = theme_tokens_os(self.css, ':root[data-theme="%s"]' % theme, os_dark=True)
            for token in STATE_TOKENS:
                with self.subTest(theme=theme, token=token):
                    self.assertEqual(tokens[token].strip().lower(), dark[token].strip().lower())

    def test_named_theme_blocks_keep_the_shared_heading_font(self):
        for theme in EXTRA_THEMES:
            body = css_block_text(self.css, ':root[data-theme="%s"]' % theme)
            with self.subTest(theme=theme):
                self.assertNotIn('--f-head', body)
                self.assertNotIn('text-shadow', body)

    def english_string_block(self, text):
        m = re.search(r'^    en: \{', text, re.M)
        self.assertIsNotNone(m, 'en 표를 찾지 못했다')
        depth = 0
        for i in range(m.end() - 1, len(text)):
            if text[i] == '{':
                depth += 1
            elif text[i] == '}':
                depth -= 1
                if depth == 0:
                    return text[m.start():i + 1]
        self.fail('en 표의 끝을 찾지 못했다')

    def test_english_string_tables_have_no_korean(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                block = self.english_string_block(text)
                found = re.findall(r'[가-힣]+', block)
                self.assertEqual(found, [], 'en 표에 한글이 있다: %s' % ', '.join(found))

    def test_progress_bar_fill_is_one_accent_color(self):
        bar = re.search(r'\.bar \{(.*?)\}', self.page, re.S)
        self.assertIsNotNone(bar, '진행 막대 규칙을 찾지 못했다')
        self.assertIn('height: 6px', bar.group(1))
        self.assertIn('border-radius: 3px', bar.group(1))
        fill = re.search(r'\.bar \.fill \{(.*?)\}', self.page, re.S)
        self.assertIsNotNone(fill, '진행 막대 채움 규칙을 찾지 못했다')
        self.assertIn('background: var(--accent);', fill.group(1))
        self.assertNotIn('gradient', fill.group(1))
        self.assertNotIn('box-shadow', fill.group(1))
        compact = re.search(r'\.cx-bar > span \{(.*?)\}', self.page, re.S)
        self.assertIsNotNone(compact, '컴팩트 막대 채움 규칙을 찾지 못했다')
        self.assertIn('background: var(--accent);', compact.group(1))
        self.assertNotIn('gradient', compact.group(1))

    def test_status_icons_use_the_svg_sprite(self):
        for name, text in (('page', self.page), ('hub', self.hub)):
            with self.subTest(template=name):
                self.assertIn('id="st-done"', text)
                self.assertIn('<use href="#st-', text)


@unittest.skipUnless(os.path.exists(CHROME), 'Chrome 이 없어 neat 흐름 검사를 건너뛴다')
class NeatFlowBrowserTest(unittest.TestCase):
    ROWS = ("Array.from(document.querySelectorAll('#canvas .nflow-grid')).flatMap(g => "
            "Array.from(g.children).map((c, i, a) => "
            "[i > 0 && c.offsetTop !== a[i - 1].offsetTop ? 1 : 0, "
            "c.classList.contains('nflow-row-start') ? 1 : 0]))")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='deadhd-neat-flow-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        out = os.path.join(self.tmp, 'page.html')
        r = run_render(EXAMPLE, out, theme='neat', session='neat-flow',
                       env_extra={'DEADHD_STATE_DIR': self.tmp, 'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.cdp = ChromeCDP()
        self.addCleanup(self.cdp.close)
        self.cdp.viewport(1440)
        self.cdp.goto(pathlib.Path(out).as_uri())

    def rows(self):
        return self.cdp.evaluate(self.ROWS)

    def test_flow_grid_and_done_group_render(self):
        self.assertGreater(self.cdp.evaluate("document.querySelectorAll('#canvas ol.nflow-grid > li').length"), 0)
        self.assertGreater(self.cdp.evaluate("document.querySelectorAll('div.ncard > .card').length"), 0)

    def test_row_marks_follow_window_resize(self):
        for width in (1440, 520, 375, 1440):
            with self.subTest(width=width):
                self.cdp.viewport(width)
                self.cdp.evaluate("window.dispatchEvent(new Event('resize'))")
                time.sleep(0.2)
                rows = self.rows()
                self.assertTrue(rows)
                self.assertEqual([m for _, m in rows], [a for a, _ in rows],
                                 '%dpx 에서 줄 시작 표시가 실제 줄바꿈과 다르다: %r' % (width, rows))


@unittest.skipUnless(os.path.exists(CHROME), 'Chrome 이 없어 폭 검사를 건너뛴다')
class GlassNoHorizontalScrollTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='deadhd-glass-width-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_dir = os.path.join(self.tmp, 'state')
        os.makedirs(self.state_dir)
        self.pages = {}
        for theme in ('light', 'dark'):
            out = os.path.join(self.tmp, 'page-%s.html' % theme)
            r = run_render(EXAMPLE, out, theme=theme, session='glass-' + theme,
                           env_extra={'DEADHD_STATE_DIR': self.state_dir,
                                      'DEADHD_NOW': FIXED_NOW})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.pages['page-' + theme] = out
            hub = os.path.join(self.tmp, 'hub-%s.html' % theme)
            r = run_hub(self.state_dir, hub, theme=theme,
                        env_extra={'DEADHD_STATE_DIR': self.state_dir, 'DEADHD_NOW': FIXED_NOW})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.pages['hub-' + theme] = hub

    def test_no_horizontal_scroll_at_375_768_1023_1440(self):
        cdp = ChromeCDP()
        self.addCleanup(cdp.close)
        for name, path in self.pages.items():
            url = pathlib.Path(path).as_uri()
            for width in (375, 768, 1023, 1440):
                with self.subTest(page=name, width=width):
                    cdp.viewport(width)
                    cdp.goto(url)
                    scroll_width, client_width = cdp.evaluate(
                        '[document.documentElement.scrollWidth, document.documentElement.clientWidth]')
                    self.assertLessEqual(
                        scroll_width, client_width,
                        '%s %dpx 에서 가로로 넘친다: %d > %d'
                        % (name, width, scroll_width, client_width))

    def test_extreme_content_has_no_horizontal_scroll(self):
        data = load_example()
        data['title'] = ('결제 웹훅 재시도 큐 도입과 스테이징 검증 국제 결제 수단 열두 개를 한 번에 넘기는 '
                         '긴 제목의 줄바꿈을 확인하는 문장입니다') * 2
        data['goal'] = '가' * 120
        for item in data['items']:
            if item.get('state') == 'now':
                item['evidence'] = [
                    {'text': 'deploy/2026/10/03/application-very-long-directory-name-with-many-segments/'
                             'src/components/payments/retry-queue/worker/handler.ts', 'mono': True},
                    {'text': 'https://example.com/search?q=%ED%99%94%EC%9D%B4%ED%8A%B8%EB%B3%B4%EB%93%9C'
                             '&lang=ko&page=2', 'mono': True},
                    {'text': '#FF2BD6 #E45600 #3182F6 #10B981 #8B5CF6 #F59E0B #191F28 #EDF1F7',
                     'mono': True},
                ]
                break
        fixture = os.path.join(self.tmp, 'extreme.json')
        with open(fixture, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        pages = {}
        for theme in ('light', 'dark'):
            out = os.path.join(self.tmp, 'extreme-%s.html' % theme)
            r = run_render(fixture, out, theme=theme, session='extreme-' + theme,
                           env_extra={'DEADHD_STATE_DIR': self.state_dir, 'DEADHD_NOW': FIXED_NOW})
            self.assertEqual(r.returncode, 0, r.stderr)
            pages[theme] = pathlib.Path(out).as_uri()
        cdp = ChromeCDP()
        self.addCleanup(cdp.close)
        for theme, url in pages.items():
            for width in (375, 768, 1023, 1440):
                with self.subTest(theme=theme, width=width):
                    cdp.viewport(width)
                    cdp.goto(url)
                    scroll_width, client_width, wide = cdp.evaluate(
                        "[document.documentElement.scrollWidth, document.documentElement.clientWidth,"
                        " [...document.querySelectorAll('body *')].filter(e => {"
                        "  const r = e.getBoundingClientRect();"
                        "  if (r.width === 0 || r.right <= document.documentElement.clientWidth + 1) return false;"
                        "  if (e.closest('.flow,.bd-scroll,.keys')) return false;"
                        "  const pos = getComputedStyle(e).position;"
                        "  if (pos === 'fixed' || (pos === 'absolute' && e.closest('.aurora,.stars,.backdrop'))) return false;"
                        "  return true;"
                        " }).map(e => (e.className || e.tagName) + ':' + Math.round(e.getBoundingClientRect().right))]")
                    self.assertLessEqual(scroll_width, client_width,
                                         '긴 내용이 %dpx 에서 가로로 넘친다: %d > %d'
                                         % (width, scroll_width, client_width))
                    self.assertEqual(wide, [], '긴 내용이 %dpx 에서 칸 밖으로 나간다: %s'
                                     % (width, wide[:5]))

    def test_theme_button_sits_inside_the_nav_row(self):
        cdp = ChromeCDP()
        self.addCleanup(cdp.close)
        url = pathlib.Path(self.pages['page-light']).as_uri()
        for width in (768, 1023, 1440):
            with self.subTest(width=width):
                cdp.viewport(width)
                cdp.goto(url)
                rect = cdp.evaluate(
                    "(() => { const b = document.querySelector('.viewbar').getBoundingClientRect();"
                    " const t = document.querySelector('.theme').getBoundingClientRect();"
                    " return [b.x, b.y, b.right, b.bottom, t.x, t.y, t.right, t.bottom]; })()")
                bx, by, bright, bbottom, tx, ty, tright, tbottom = rect
                self.assertGreaterEqual(tx, bx, '테마 버튼이 탐색 줄 왼쪽 밖으로 나갔다')
                self.assertGreaterEqual(ty, by, '테마 버튼이 탐색 줄 위로 나갔다')
                self.assertLessEqual(tright, bright, '테마 버튼이 탐색 줄 오른쪽 밖으로 나갔다')
                self.assertLessEqual(tbottom, bbottom, '테마 버튼이 탐색 줄 아래로 튀어나왔다')


@unittest.skipUnless(os.path.exists(CHROME), 'Chrome 이 없어 대비 측정을 건너뛴다')
class GlassPixelContrastTest(unittest.TestCase):
    """C10: 가장 진한 배경 빛 위에서 실제로 그린 픽셀의 가장 나쁜 대비를 잰다."""

    ROLES = (
        ('본문', '.card p', 4.5),
        ('제목', '.card h3', 4.5),
        ('보조', '.card .ev span', 3.0),
        ('경고', '.card .ask b', 4.5),
    )

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='deadhd-contrast-')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        state = os.path.join(self.tmp, 'state')
        os.makedirs(state)
        data = load_example()
        for item in data['items']:
            if item.get('state') == 'now':
                item['state'] = 'blocked'
                item['ask'] = '권한 승인을 기다리고 있어요'
                break
        fixture = os.path.join(self.tmp, 'data.json')
        with open(fixture, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        self.pages = {}
        for theme in ('light', 'dark'):
            out = os.path.join(self.tmp, 'page-%s.html' % theme)
            r = run_render(fixture, out, theme=theme, session='contrast-' + theme,
                           env_extra={'DEADHD_STATE_DIR': state, 'DEADHD_NOW': FIXED_NOW})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.pages[theme] = out

    def test_text_meets_c10_on_the_rendered_glow(self):
        cdp = ChromeCDP()
        self.addCleanup(cdp.close)
        for theme in ('light', 'dark'):
            url = pathlib.Path(self.pages[theme]).as_uri()
            for width in (375, 1440):
                cdp.viewport(width, 812 if width == 375 else 1000)
                cdp.goto(url)
                # 처음 그릴 때 지금 카드를 부드럽게 가운데로 옮기므로, 자리가 굳은 뒤에 잰다.
                cdp.evaluate("window.scrollTo({top:0,left:0,behavior:'instant'})")
                time.sleep(0.4)
                hide_pixel_noise(cdp)
                for role, selector, limit in self.ROLES:
                    worst, where = measure_worst_contrast(cdp, selector)
                    with self.subTest(theme=theme, width=width, role=role):
                        self.assertGreaterEqual(
                            worst, limit,
                            '%s %s %dpx %s 의 최저 대비 %.2f < %.1f (%s)'
                            % (theme, role, width, selector, worst, limit, where))


V6_DEMOS = ('example', 'cas1820', 'parallel', 'lanes-blocked', 'rolling')
V6_DEMO_FILES = {'example': os.path.join(HERE, 'example.json')}
CHECKER = os.path.expanduser('~/.agent-lanes/html-check/mobile-check.cjs')
V6_GLYPHS = ('✓', '▶', '◐', '○', '⚠', 'Δ')
DATA_BLOCK_RE = re.compile(
    r'<script id="progress-data" type="application/json">([\s\S]*?)</script>')


class _QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def start_static_server(directory):
    """127.0.0.1 의 임시 서버로 디렉터리를 제공한다. 자동 갱신(fetch) 경로를 태우기 위해서다."""
    handler = functools.partial(_QuietStaticHandler, directory=directory)
    httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


@unittest.skipUnless(os.path.exists(CHROME), 'Chrome 이 없어 v6 배치 검사를 건너뛴다')
class V6PageTest(unittest.TestCase):
    """큰 판 한 장 배치: 흐름 SVG 폭, 글자 기호 없음, 흐름 판 색, changes[].text."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix='deadhd-v6-')
        cls.state = os.path.join(cls.tmp, 'state')
        os.makedirs(cls.state)
        cls.pages = {}
        for name in V6_DEMOS:
            for theme in ('light', 'dark'):
                out = os.path.join(cls.tmp, '%s-%s.html' % (name, theme))
                src = V6_DEMO_FILES.get(name) or os.path.join(DEMOS, name + '.json')
                r = run_render(src, out, theme=theme,
                               session='v6-%s-%s' % (name, theme),
                               env_extra={'DEADHD_STATE_DIR': cls.state, 'DEADHD_NOW': FIXED_NOW})
                assert r.returncode == 0, r.stderr
                cls.pages[(name, theme)] = out
        cls.neat_page = os.path.join(cls.tmp, 'example-neat.html')
        r = run_render(V6_DEMO_FILES['example'], cls.neat_page, theme='neat',
                       session='v6-example-neat',
                       env_extra={'DEADHD_STATE_DIR': cls.state, 'DEADHD_NOW': FIXED_NOW})
        assert r.returncode == 0, r.stderr
        cls.hub = os.path.join(cls.tmp, 'hub.html')
        cls._write_hub_state()
        r = run_hub(cls.state, cls.hub, theme='light',
                    env_extra={'DEADHD_STATE_DIR': cls.state, 'DEADHD_NOW': FIXED_NOW})
        assert r.returncode == 0, r.stderr
        cls.hub_dark = os.path.join(cls.tmp, 'hub-dark.html')
        r = run_hub(cls.state, cls.hub_dark, theme='dark',
                    env_extra={'DEADHD_STATE_DIR': cls.state, 'DEADHD_NOW': FIXED_NOW})
        assert r.returncode == 0, r.stderr
        en_data = load_example()
        en_data['lang'] = 'en'
        en_data.pop('lanes', None)
        en_src = os.path.join(cls.tmp, 'en.json')
        with open(en_src, 'w', encoding='utf-8') as f:
            json.dump(en_data, f, ensure_ascii=False)
        cls.en_page = os.path.join(cls.tmp, 'en-light.html')
        r = run_render(en_src, cls.en_page, theme='light', session='v6-en',
                       env_extra={'DEADHD_STATE_DIR': cls.state, 'DEADHD_NOW': FIXED_NOW})
        assert r.returncode == 0, r.stderr
        cls.cdp = ChromeCDP()

    @classmethod
    def _write_hub_state(cls):
        page = os.path.join(cls.tmp, 'hub-session.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write('<html></html>')
        state = {
            'sessionId': 'v6-hub', 'out': page, 'view': None, 'status': 'working',
            'since': '2026-10-03T09:50:00+09:00', 'updatedAt': FIXED_NOW, 'message': None,
            'lastTool': {'name': 'Bash', 'at': '2026-10-03T09:58:00+09:00', 'durationMs': None},
            'backgroundTasks': [], 'compactions': {'count': 0, 'lastAt': None},
            'summary': {
                'title': 'v6 허브', 'key': 'SHOP-1', 'keyHref': 'https://x.test/SHOP-1',
                'lang': 'ko', 'updated': None,
                'counts': {'done': 3, 'now': 1, 'side': 0, 'left': 1, 'blocked': 0}, 'total': 5,
                'states': ['done', 'done', 'done', 'now', 'left'], 'nowLabel': '배포 검증',
                'eta': '2026-10-03T10:30:00+09:00', 'renderedAt': FIXED_NOW,
                'hooked': True, 'allDone': False,
            },
        }
        with open(os.path.join(cls.state, 'v6-hub.json'), 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False)

    @classmethod
    def tearDownClass(cls):
        cls.cdp.close()
        shutil.rmtree(cls.tmp, True)

    def load(self, name, theme='light', width=1440):
        self.cdp.viewport(width)
        self.cdp.goto(pathlib.Path(self.pages[(name, theme)]).as_uri())

    def load_fresh(self, path, width=1440):
        """앞선 시험이 남긴 보기 상태를 지우고 연다. 보기 버튼이 늘어난 상태로 재면 줄 수가 달라진다."""
        uri = pathlib.Path(path).as_uri()
        self.cdp.viewport(width)
        self.cdp.goto(uri)
        self.cdp.evaluate('sessionStorage.clear()')
        self.cdp.goto(uri)

    def test_flow_svg_fits_inside_the_panel(self):
        for name in V6_DEMOS:
            for theme in ('light', 'dark'):
                for width in (1440, 375):
                    with self.subTest(data=name, theme=theme, width=width):
                        self.load(name, theme, width=width)
                        values = self.cdp.evaluate(
                            "(()=>{const c=document.querySelector('#v6chart');"
                            "const s=c&&c.querySelector('svg');if(!s)return null;"
                            "const a=s.getBoundingClientRect(),b=c.getBoundingClientRect();"
                            "return [a.left,a.right,a.width,b.left,b.right,c.clientWidth,"
                            "document.documentElement.scrollWidth,document.documentElement.clientWidth];})()")
                        self.assertIsNotNone(values, '흐름 그림을 찾지 못했다')
                        left, right, svg_w, box_left, box_right, box_w, doc_w, client_w = values
                        self.assertGreaterEqual(left, box_left - 1)
                        self.assertLessEqual(right, box_right + 1)
                        self.assertLessEqual(svg_w, box_w + 1)
                        self.assertLessEqual(doc_w, client_w, '%dpx 에서 가로로 넘친다' % width)

    def test_flow_text_stays_inside_the_panel_at_every_width(self):
        js = ("(()=>{const c=document.querySelector('#v6chart');"
              "const s=c&&c.querySelector('svg');if(!s)return ['흐름 그림 없음'];"
              "const r=s.getBoundingClientRect(),bad=[];"
              "s.querySelectorAll('text').forEach(t=>{const b=t.getBoundingClientRect();"
              "if(b.left<r.left-1||b.right>r.right+1||b.top<r.top-1||b.bottom>r.bottom+1)"
              "bad.push(t.textContent+' ['+(b.left-r.left).toFixed(1)+','+(b.right-r.right).toFixed(1)+']');});"
              "return bad;})()")
        for name in ('example', 'lanes-blocked', 'rolling', 'cas1820'):
            for width in (375, 600, 768, 800, 1024, 1440):
                with self.subTest(data=name, width=width):
                    self.load_fresh(self.pages[(name, 'light')], width=width)
                    bad = self.cdp.evaluate(js)
                    self.assertEqual(bad, [], '%s %dpx 에서 흐름 그림 글자가 판 밖으로 나간다: %r'
                                     % (name, width, bad))

    def test_flow_name_labels_keep_an_eight_pixel_gap_at_every_width(self):
        # 같은 역의 이름·보조 줄은 한 덩어리로 읽히므로 견주지 않는다. 사각형에는
        # paint-order 의 4px 테두리가 잡히지 않아 붙어 보이는 상태를 사각형 겹침만으로는 못 잡는다.
        js = ("(()=>{const s=document.querySelector('#v6chart svg');"
              "if(!s)return ['흐름 그림 없음'];"
              "const all=[...s.querySelectorAll('text.v6name, text.v6sub')].map(t=>{"
              "const b=t.getBoundingClientRect();const g=t.closest('g.v6node');"
              "return {t:t.textContent,l:b.left,r:b.right,top:b.top,bottom:b.bottom,"
              "id:g?g.getAttribute('data-id'):null};});"
              "all.sort((a,b)=>a.top-b.top||a.l-b.l);"
              "const bad=[];let row=[];"
              "const flush=()=>{row.sort((a,b)=>a.l-b.l);"
              "for(let i=1;i<row.length;i++){const a=row[i-1],b=row[i];"
              "if(a.id&&a.id===b.id)continue;const gap=b.l-a.r;"
              "if(gap<8)bad.push(a.t+' | '+b.t+' '+gap.toFixed(1)+'px');}row=[];};"
              "all.forEach(x=>{if(row.length&&Math.abs(row[0].top-x.top)>=2)flush();row.push(x);});"
              "flush();"
              "for(let i=0;i<all.length;i++)for(let j=i+1;j<all.length;j++){"
              "const a=all[i],b=all[j];if(a.id&&a.id===b.id)continue;"
              "const ox=Math.min(a.r,b.r)-Math.max(a.l,b.l);"
              "const oy=Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top);"
              "if(ox>1&&oy>1)bad.push(a.t+' x '+b.t+' '+ox.toFixed(1)+'x'+oy.toFixed(1));}"
              "return bad;})()")
        for name in ('example', 'lanes-blocked', 'rolling', 'cas1820'):
            for width in (375, 600, 768, 800, 1024, 1440):
                with self.subTest(data=name, width=width):
                    self.load_fresh(self.pages[(name, 'light')], width=width)
                    bad = self.cdp.evaluate(js)
                    self.assertEqual(bad, [], '%s %dpx 에서 흐름 그림 역 이름이 붙는다: %r'
                                     % (name, width, bad))

    def test_flow_text_does_not_cover_station_marks_at_every_width(self):
        # 세로 배치는 이름이 역 오른쪽에 붙어야 한다. 가운데 정렬이면 이름이 역을 덮는다.
        # v6pulse(번지는 고리)와 v6ring(포커스 테두리)은 역 표시가 아니라 장식이라 뺀다.
        js = ("(()=>{const s=document.querySelector('#v6chart svg');"
              "if(!s)return ['흐름 그림 없음'];"
              "const marks=[];"
              "s.querySelectorAll('g.v6node circle, g.v6node rect').forEach(e=>{"
              "if(e.classList.contains('v6ring')||e.classList.contains('v6mpulse'))return;"
              "if(String(e.tagName).toLowerCase()==='rect'"
              "&&e.getAttribute('fill')==='transparent')return;"
              "marks.push(e);});"
              "const bad=[];"
              "s.querySelectorAll('text').forEach(t=>{const a=t.getBoundingClientRect();"
              "marks.forEach(m=>{const b=m.getBoundingClientRect();"
              "const ox=Math.min(a.right,b.right)-Math.max(a.left,b.left);"
              "const oy=Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top);"
              "if(ox>1&&oy>1)bad.push(t.textContent+' x 역 '+ox.toFixed(1)+'x'+oy.toFixed(1));"
              "});});return bad;})()")
        for name in ('example', 'lanes-blocked', 'rolling', 'cas1820'):
            for width in (375, 600, 768, 800):
                with self.subTest(data=name, width=width):
                    self.load_fresh(self.pages[(name, 'light')], width=width)
                    bad = self.cdp.evaluate(js)
                    self.assertEqual(bad, [], '%s %dpx 에서 흐름 그림 글자가 역을 가린다: %r'
                                     % (name, width, bad))

    def test_flow_remeasures_when_labels_change_at_the_same_width(self):
        # 15초 갱신에서 폭은 그대로인데 이름이 길어지면 예전 「가로」 판정이, 다시 짧아지면
        # 예전 「세로」 판정이 남아서는 안 된다. 판정은 폭이 아니라 그린 결과와 함께 캐시한다.
        with open(self.pages[('cas1820', 'light')], encoding='utf-8') as f:
            html = f.read()
        block = DATA_BLOCK_RE.search(html)
        self.assertIsNotNone(block, '데이터 블록을 찾지 못했다')
        data = json.loads(block.group(1).replace('<\\!', '<!'))
        short = json.loads(json.dumps(data))
        for it in short['items']:
            it['label'] = '역' + it['id'][:2]
        short_html = (html[:block.start(1)] + json.dumps(short, ensure_ascii=False)
                      + html[block.end(1):])
        # 처음 그릴 때부터 세로 스크롤 막대가 있어야 갱신 때도 판 폭이 같다.
        scroll = '<style>html{overflow-y:scroll}</style>'
        short_html = short_html.replace('</head>', scroll + '</head>')
        html = html.replace('</head>', scroll + '</head>')

        served = tempfile.mkdtemp(prefix='deadhd-flow-cache-')
        page = os.path.join(served, 'page.html')

        def write_page(text):
            tmp = page + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(tmp, page)

        write_page(short_html)
        httpd = start_static_server(served)
        url = 'http://127.0.0.1:%d/page.html' % httpd.server_address[1]
        gap_js = ("(()=>{const s=document.querySelector('#v6chart svg');"
                  "if(!s)return ['흐름 그림 없음'];"
                  "const all=[...s.querySelectorAll('text.v6name, text.v6sub')].map(t=>{"
                  "const b=t.getBoundingClientRect();const g=t.closest('g.v6node');"
                  "return {t:t.textContent,l:b.left,r:b.right,top:b.top,bottom:b.bottom,"
                  "id:g?g.getAttribute('data-id'):null};});"
                  "all.sort((a,b)=>a.top-b.top||a.l-b.l);const bad=[];let row=[];"
                  "const flush=()=>{row.sort((a,b)=>a.l-b.l);"
                  "for(let i=1;i<row.length;i++){const a=row[i-1],b=row[i];"
                  "if(a.id&&a.id===b.id)continue;const gap=b.l-a.r;"
                  "if(gap<8)bad.push(a.t+' | '+b.t+' '+gap.toFixed(1)+'px');}row=[];};"
                  "all.forEach(x=>{if(row.length&&Math.abs(row[0].top-x.top)>=2)flush();"
                  "row.push(x);});flush();return bad;})()")
        probe = ("(()=>{const c=document.querySelector('#v6chart');"
                 "return {w:c.__v6flowWidth,v:!!c.__v6flowVertical,"
                 "names:[...c.querySelectorAll('text.v6name')].map(t=>t.textContent)};})()")

        def wait_for(pred, why):
            deadline = time.time() + 30
            got = None
            while time.time() < deadline:
                got = self.cdp.evaluate(probe)
                if got['names'] and pred(got):
                    return got
                time.sleep(0.5)
            self.fail('%s (마지막 관찰 %r)' % (why, got))

        try:
            self.cdp.viewport(768)
            self.cdp.goto(url)
            self.cdp.evaluate('sessionStorage.clear()')
            self.cdp.goto(url)
            time.sleep(0.6)
            before = self.cdp.evaluate(probe)
            self.assertIs(before['v'], False, '짧은 이름인데도 세로 배치다: %r' % before)
            write_page(html)
            after = wait_for(lambda p: any(n.startswith('소유자') for n in p['names']),
                             '갱신 경로로 다시 그리지 않았다')
            self.assertEqual(after['w'], before['w'],
                             '폭이 바뀌어 같은 폭 캐시 판정을 시험하지 못했다')
            self.assertTrue(after['v'], '폭이 같은데 길어진 이름을 다시 재지 않았다: %r' % after)
            self.assertEqual(self.cdp.evaluate(gap_js), [],
                             '이름이 길어졌는데 다시 재지 않아 이름이 붙는다')

            write_page(short_html)
            shrunk = wait_for(lambda p: all(n.startswith('역') for n in p['names']),
                              '짧은 이름으로 갱신 경로를 타지 않았다')
            self.assertEqual(shrunk['w'], before['w'],
                             '폭이 바뀌어 같은 폭 캐시 판정을 시험하지 못했다')
            self.assertIs(shrunk['v'], False,
                          '폭이 같은데 짧아진 이름으로 다시 재지 않았다: %r' % shrunk)
        finally:
            httpd.shutdown()
            httpd.server_close()
            shutil.rmtree(served, True)

    def test_flow_ignores_empty_sub_lines_when_deciding_crowding(self):
        # 보조 줄이 빈 역(`<text class="v6sub">` 내용이 빈 글자)은 화면 사각형이 0×0 이라
        # 이웃과 간격 0 으로 잡힌다. 실제로 붐비지 않는 계획까지 세로로 접히면 안 된다.
        with open(os.path.join(DEMOS, 'cas1820.json'), encoding='utf-8') as f:
            data = json.load(f)
        emptied = [it for it in data['items'] if it['state'] != 'done']
        self.assertGreaterEqual(len(emptied), 2, '빈 보조 줄을 만들 역이 모자란다')
        for it in emptied:
            it['sub'] = ''
            it.pop('estimate', None)
        src = os.path.join(self.tmp, 'empty-sub.json')
        with open(src, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        page = os.path.join(self.tmp, 'empty-sub-light.html')
        r = run_render(src, page, theme='light', session='v6-empty-sub',
                       env_extra={'DEADHD_STATE_DIR': self.state, 'DEADHD_NOW': FIXED_NOW})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.load_fresh(page, width=1440)
        probe = ("(()=>{const c=document.querySelector('#v6chart');"
                 "const s=c&&c.querySelector('svg');if(!s)return null;"
                 "return {v:!!c.__v6flowVertical,box:s.getAttribute('viewBox'),"
                 "subs:[...s.querySelectorAll('text.v6sub')].map(t=>t.textContent)};})()")
        got = self.cdp.evaluate(probe)
        self.assertIsNotNone(got, '흐름 그림을 찾지 못했다')
        self.assertIs(got['v'], False,
                      '보조 줄이 빈 역이 섞였다고 1440 에서 세로 배치가 됐다: %r' % got)
        self.assertEqual(got['subs'].count(''), len(emptied), '빈 보조 줄이 사라졌다: %r' % got)

    def test_flow_remeasures_after_width_changes_while_hidden(self):
        # 스트립 보기로 흐름 판이 숨은 동안 창을 줄이면 폭을 잴 수 없다. 그때 잰 0 폭 판정을
        # 캐시하면 원본으로 돌아와도 작은 글자의 가로 흐름이 남는다. 돌아올 때 다시 잰다.
        probe = ("(()=>{const c=document.querySelector('#v6chart');"
                 "const s=c&&c.querySelector('svg');if(!s)return null;"
                 "return {v:!!c.__v6flowVertical,box:s.getAttribute('viewBox'),"
                 "key:c.__v6flowKey};})()")
        uri = pathlib.Path(self.pages[('cas1820', 'light')]).as_uri()
        self.cdp.viewport(1100)
        self.cdp.goto(uri)
        self.cdp.evaluate('sessionStorage.clear()')
        self.cdp.goto(uri)
        time.sleep(0.4)
        before = self.cdp.evaluate(probe)
        self.assertIsNotNone(before, '흐름 그림을 찾지 못했다')
        self.assertIs(before['v'], False, '1100px 에서 가로 배치가 아니다: %r' % before)
        self.cdp.evaluate("document.querySelector('#v-a').click()")
        time.sleep(0.3)
        self.cdp.viewport(700)
        time.sleep(0.8)
        self.cdp.evaluate("document.querySelector('#v-full').click()")
        time.sleep(0.6)
        got = self.cdp.evaluate(probe)
        self.assertIsNotNone(got, '원본으로 돌아온 뒤 흐름 그림이 없다')
        self.assertTrue(got['v'], '숨은 동안 0 폭으로 잰 판정이 남았다: %r' % got)
        self.assertFalse(str(got['key']).startswith('0|'),
                         '0 폭 판정이 캐시에 남았다: %r' % got)
        self.cdp.evaluate('sessionStorage.clear()')
        self.cdp.goto(uri)
        time.sleep(0.4)
        fresh = self.cdp.evaluate(probe)
        self.assertIsNotNone(fresh, '700px 새 로드에서 흐름 그림이 없다')
        self.assertEqual(got['box'], fresh['box'],
                         '700px 새 로드와 viewBox 가 다르다: %r vs %r' % (got, fresh))
        self.assertIs(got['v'], fresh['v'],
                      '700px 새 로드와 판정이 다르다: %r vs %r' % (got, fresh))

    def test_flow_remeasures_after_fonts_load(self):
        # 웹 글꼴이 붙으면 이름 폭이 1px 남짓 바뀌어 경계 폭의 판정이 뒤집힐 수 있다.
        # document.fonts.ready 가 풀린 뒤 한 번 다시 재는지, 그 판정이 판에 반영되는지 본다.
        # 글꼴 차이 대신 판 위 글자를 넓혀, 다시 쟀는지를 판정 변화로 확인한다.
        gate = ("(()=>{const p=new Promise(r=>{window.__v6ResolveFonts=r;});"
                "try{Object.defineProperty(document.fonts,'ready',{configurable:true,get:()=>p});"
                "window.__v6FontGate='ok';}catch(e){window.__v6FontGate=String(e);}})()")
        probe = ("(()=>{const c=document.querySelector('#v6chart');"
                 "const s=c&&c.querySelector('svg');if(!s)return null;"
                 "return {v:!!c.__v6flowVertical,box:s.getAttribute('viewBox')};})()")
        uri = pathlib.Path(self.pages[('cas1820', 'light')]).as_uri()
        self.cdp.call('Page.enable', {})
        added = self.cdp.call('Page.addScriptToEvaluateOnNewDocument', {'source': gate})
        identifier = added.get('result', {}).get('identifier')
        try:
            self.cdp.viewport(1024)
            self.cdp.goto(uri)
            self.cdp.evaluate('sessionStorage.clear()')
            self.cdp.goto(uri)
            time.sleep(0.4)
            self.assertEqual(self.cdp.evaluate('window.__v6FontGate'), 'ok',
                             'document.fonts.ready 가짜 약속을 심지 못했다')
            before = self.cdp.evaluate(probe)
            self.assertIsNotNone(before, '흐름 그림을 찾지 못했다')
            self.assertIs(before['v'], False, '1024px 에서 가로 배치가 아니다: %r' % before)
            self.cdp.evaluate(
                "(()=>{const s=document.createElement('style');"
                "s.textContent='body.v6 .v6name,body.v6 .v6sub{letter-spacing:20px}';"
                "document.head.appendChild(s);})()")
            self.cdp.evaluate('window.__v6ResolveFonts()')
            deadline = time.time() + 5
            got = None
            while time.time() < deadline:
                got = self.cdp.evaluate(probe)
                if got and got['v']:
                    break
                time.sleep(0.2)
            self.assertTrue(got and got['v'], '글꼴 로드 뒤 다시 재지 않았다: %r' % got)
        finally:
            if identifier:
                self.cdp.call('Page.removeScriptToEvaluateOnNewDocument',
                              {'identifier': identifier})

    def tab_to(self, selector, limit=100):
        self.cdp.evaluate("(()=>{const a=document.activeElement;if(a&&a.blur)a.blur();})()")
        matches = ("document.activeElement && document.activeElement.matches(%s)"
                   " && document.activeElement.matches(':focus-visible')" % json.dumps(selector))
        for _ in range(limit):
            for kind in ('rawKeyDown', 'keyUp'):
                self.cdp.call('Input.dispatchKeyEvent', {
                    'type': kind, 'key': 'Tab', 'code': 'Tab',
                    'windowsVirtualKeyCode': 9, 'nativeVirtualKeyCode': 9})
            if self.cdp.evaluate(matches):
                return True
        return False

    def test_focus_ring_wraps_the_visible_pill(self):
        js = ("(()=>{const e=document.querySelector(%s);if(!e)return null;"
              "const cs=getComputedStyle(e),r=e.getBoundingClientRect();"
              "const ps=getComputedStyle(e,'::before');const num=v=>parseFloat(v)||0;"
              "const hasPseudo=ps.content!=='none'&&ps.content!=='';"
              "const pill=hasPseudo?r.height-num(ps.top)-num(ps.bottom)"
              ":r.height-num(cs.borderTopWidth)-num(cs.borderBottomWidth);"
              "const onPseudo=ps.outlineStyle!=='none'&&num(ps.outlineWidth)>0;"
              "const thick=onPseudo?num(ps.outlineWidth):num(cs.outlineWidth);"
              "const ring=onPseudo?pill+2*(num(ps.outlineWidth)+num(ps.outlineOffset))"
              ":r.height+2*(num(cs.outlineWidth)+num(cs.outlineOffset));"
              "return {fv:e.matches(':focus-visible'),pill:pill,ring:ring,thick:thick,"
              "onPseudo:onPseudo,eo:cs.outlineStyle+' '+cs.outlineWidth+'px '+cs.outlineOffset,"
              "po:ps.outlineStyle+' '+ps.outlineWidth+'px '+ps.outlineOffset};})()")
        # outline 은 getBoundingClientRect 에 잡히지 않아 오프셋·두께로 넓혀 잰다.
        cases = (('neat-viewbar', self.neat_page, 768, '#v-full'),
                 ('v6-hub', self.pages[('example', 'light')], 375, '#hubBtn'))
        for label, path, width, selector in cases:
            with self.subTest(where=label):
                self.load_fresh(path, width)
                self.assertTrue(self.tab_to(selector),
                                '%s %dpx 에서 키보드 포커스를 %s 에 주지 못했다'
                                % (label, width, selector))
                info = self.cdp.evaluate(js % json.dumps(selector))
                self.assertIsNotNone(info)
                self.assertTrue(info['fv'], '포커스가 :focus-visible 이 아니다')
                self.assertGreater(info['thick'], 0, '포커스 테두리가 없다: %r' % info)
                self.assertLessEqual(
                    info['ring'], info['pill'] + 2 * info['thick'] + 0.5,
                    '%s %dpx %s 의 포커스 테두리 높이 %.1f 가 보이는 알약 %.1f 보다 크다 (%r)'
                    % (label, width, selector, info['ring'], info['pill'], info))

    def test_no_text_glyph_icons_on_the_page_or_hub(self):
        targets = [('page-' + theme, self.pages[('example', theme)]) for theme in ('light', 'dark')]
        targets += [('hub-' + theme, path) for theme, path in (('light', self.hub), ('dark', self.hub_dark))]
        for label, path in targets:
            self.cdp.viewport(1440)
            self.cdp.goto(pathlib.Path(path).as_uri())
            text = self.cdp.evaluate('document.body.innerText')
            for glyph in V6_GLYPHS:
                with self.subTest(where=label, glyph=glyph):
                    self.assertNotIn(glyph, text)

    def test_flow_panel_stays_dark_in_both_themes(self):
        for theme in ('light', 'dark'):
            with self.subTest(theme=theme):
                self.load('parallel', theme)
                bg = self.cdp.evaluate(
                    "getComputedStyle(document.querySelector('#v6chart')).backgroundColor")
                self.assertEqual(bg, 'rgb(28, 31, 38)')

    def test_node_pick_by_click_enter_space_and_escape(self):
        self.load('example')
        picked = self.cdp.evaluate(
            "(()=>{const ns=document.querySelectorAll('.v6node');const n=ns[1];"
            "const id=n.getAttribute('data-id');"
            "n.dispatchEvent(new MouseEvent('click',{bubbles:true}));"
            "const sel=document.querySelector('.v6node.sel');"
            "return {id:id, head:document.querySelector('#v6main h2').textContent,"
            "sel:sel&&sel.getAttribute('data-id')};})()")
        self.assertIn('선택한', picked['head'], '노드를 눌러도 「지금」 자리가 바뀌지 않았다')
        self.assertEqual(picked['sel'], picked['id'])

        self.cdp.evaluate(
            "document.dispatchEvent(new KeyboardEvent('keydown',"
            "{key:'Escape',code:'Escape',bubbles:true}))")
        self.assertEqual(self.cdp.evaluate(
            "document.querySelector('#v6main h2').textContent"), '지금')

        for key, code in (('Enter', 'Enter'), (' ', 'Space')):
            with self.subTest(key=key):
                self.cdp.evaluate(
                    "document.dispatchEvent(new KeyboardEvent('keydown',"
                    "{key:'Escape',code:'Escape',bubbles:true}))")
                result = self.cdp.evaluate(
                    "(()=>{const n=document.querySelectorAll('.v6node')[2];"
                    "const id=n.getAttribute('data-id');n.focus();"
                    "n.dispatchEvent(new KeyboardEvent('keydown',{key:'%s',code:'%s',bubbles:true}));"
                    "const sel=document.querySelector('.v6node.sel');"
                    "return {id:id, head:document.querySelector('#v6main h2').textContent,"
                    "sel:sel&&sel.getAttribute('data-id')};})()" % (key, code))
                self.assertIn('선택한', result['head'])
                self.assertEqual(result['sel'], result['id'])

    def test_node_enter_does_not_fold_the_card(self):
        self.load('example')
        folded = self.cdp.evaluate(
            "(()=>{const card=document.querySelector('#v6main .card');"
            "card.querySelector('h3').dispatchEvent(new MouseEvent('click',{bubbles:true}));"
            "const n=document.querySelectorAll('.v6node')[1];n.focus();"
            "n.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',bubbles:true}));"
            "return document.querySelector('#v6main .card').className;})()")
        self.assertNotIn('collapsed', folded, '노드 Enter 가 카드를 접었다')

    def test_focus_stays_on_node_after_enter_and_redraw(self):
        self.load('example')
        result = self.cdp.evaluate(
            "(()=>{const n=document.querySelectorAll('.v6node')[1];const id=n.getAttribute('data-id');"
            "n.focus();n.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',code:'Enter',bubbles:true}));"
            "const ae=document.activeElement;"
            "return {id:id, tag:ae.tagName, key:ae.getAttribute('data-id')};})()")
        self.assertEqual(result['tag'], 'g')
        self.assertEqual(result['key'], result['id'])
        self.cdp.evaluate("window.dispatchEvent(new Event('resize'))")
        time.sleep(0.4)
        after = self.cdp.evaluate(
            "(()=>{const ae=document.activeElement;"
            "return {tag:ae.tagName, key:ae.getAttribute('data-id')};})()")
        self.assertEqual(after['tag'], 'g', '다시 그린 뒤 포커스가 BODY 로 갔다')
        self.assertEqual(after['key'], result['id'], '다시 그린 뒤 포커스가 다른 노드로 갔다')

    def test_same_data_redraw_keeps_focus_in_main(self):
        self.load('example')
        href = self.cdp.evaluate(
            "(()=>{const a=document.querySelector('#v6main .card a');a.focus();"
            "window.__focusHref=a.getAttribute('href');"
            "return document.activeElement===a;})()")
        self.assertTrue(href)
        self.cdp.evaluate("window.dispatchEvent(new Event('resize'))")
        time.sleep(0.4)
        after = self.cdp.evaluate(
            "(()=>({tag:document.activeElement.tagName,"
            "inMain:!!document.activeElement.closest('#v6main'),"
            "href:document.activeElement.getAttribute('href'),"
            "want:window.__focusHref}))()")
        self.assertEqual(after['tag'], 'A', '같은 데이터로 다시 그린 뒤 포커스가 풀렸다')
        self.assertTrue(after['inMain'])
        self.assertEqual(after['href'], after['want'])

    def test_english_page_has_no_korean_template_words(self):
        self.cdp.viewport(1440)
        self.cdp.goto(pathlib.Path(self.en_page).as_uri())
        result = self.cdp.evaluate(
            "(()=>({text:document.body.innerText,"
            "flow:document.querySelector('#v6flow').getAttribute('aria-label'),"
            "rail:document.querySelector('#v6rail').getAttribute('aria-label')}))()")
        for word in ('본선', '단계 흐름', '작업 정보'):
            with self.subTest(word=word):
                self.assertNotIn(word, result['text'])
        self.assertEqual(result['flow'], 'Step flow')
        self.assertEqual(result['rail'], 'Work info')

    @unittest.skipUnless(shutil.which('node') and os.path.exists(CHECKER),
                         'node 또는 모바일 검사기가 없어 건너뛴다')
    def test_mobile_checker_passes_page_and_hub(self):
        for label, path in (('page', self.pages[('example', 'light')]), ('hub', self.hub)):
            with self.subTest(where=label):
                r = subprocess.run(['node', CHECKER, path], capture_output=True,
                                   text=True, timeout=240)
                self.assertEqual(r.returncode, 0,
                                 '%s 모바일 검사 실패\n%s\n%s' % (label, r.stdout, r.stderr))

    def no_scrollbar(self):
        """데스크톱 헤드리스 Chrome 은 375px 창에 15px 세로 스크롤바를 그려 내용 폭을 줄인다.
        실제 휴대폰의 덧그림 스크롤바처럼 375px 를 그대로 쓰도록 스크롤바를 잠시 숨긴다."""
        self.cdp.call('Emulation.setScrollbarsHidden', {'hidden': True})
        self.addCleanup(self.cdp.call, 'Emulation.setScrollbarsHidden', {'hidden': False})

    def test_neat_viewbar_keeps_the_original_height(self):
        self.no_scrollbar()
        for width in (768, 375):
            with self.subTest(width=width):
                self.load_fresh(self.neat_page, width)
                height = self.cdp.evaluate(
                    "Math.round(document.querySelector('#viewbar')"
                    ".getBoundingClientRect().height)")
                self.assertEqual(height, 56, '%dpx 에서 neat 상단 바 높이가 바뀌었다' % width)

    def test_v6_viewbar_stays_one_line_at_375(self):
        self.no_scrollbar()
        self.load_fresh(self.pages[('example', 'light')], width=375)
        result = self.cdp.evaluate(
            "(()=>{const vb=document.querySelector('#viewbar');"
            "const kids=[...vb.children].filter(e=>getComputedStyle(e).display!=='none');"
            "return {bar:Math.round(vb.getBoundingClientRect().height),"
            "centers:kids.map(e=>{const r=e.getBoundingClientRect();"
            "return (r.top+r.height/2);})};})()")
        self.assertLess(result['bar'], 70, '375px 에서 상단 바가 두 줄로 접혔다')
        centers = result['centers']
        self.assertLessEqual(max(centers) - min(centers), 1.5,
                             '375px 상단 바의 버튼들이 같은 줄에 있지 않다: %r' % centers)

    def test_compact_views_offer_44px_press_targets(self):
        pages = (('v6', self.pages[('example', 'light')]), ('neat', self.neat_page))
        for label, path in pages:
            self.load_fresh(path, width=375)
            for view in ('a', 'b', 'c'):
                with self.subTest(where=label, view=view):
                    self.cdp.evaluate("document.getElementById('v-%s').click()" % view)
                    time.sleep(0.3)
                    small = self.cdp.evaluate(
                        "(()=>{const out=[];"
                        "const sel='#compact a, #compact button, #compact summary, "
                        "#compact [role=\"button\"], #compact [tabindex=\"0\"]';"
                        "document.querySelectorAll(sel).forEach(e=>{"
                        "const r=e.getBoundingClientRect();const cs=getComputedStyle(e);"
                        "if(!r.width||!r.height||cs.display==='none'||cs.visibility==='hidden')return;"
                        "if(r.width<43.5||r.height<43.5)out.push("
                        "e.tagName+'.'+e.className+' '+Math.round(r.width)+'x'+Math.round(r.height));});"
                        "return out;})()")
                    self.assertEqual(small, [],
                                     '%s %s 보기에 44px 미만 누름 대상이 있다' % (label, view))
            # 뒤 시험이 기본(원본) 보기에서 시작하도록 보기 상태를 남기지 않는다.
            self.cdp.evaluate('sessionStorage.clear()')

    def test_refresh_with_one_more_done_item_keeps_flow_focus(self):
        with open(self.pages[('example', 'light')], encoding='utf-8') as f:
            html = f.read()
        block = DATA_BLOCK_RE.search(html)
        self.assertIsNotNone(block, '데이터 블록을 찾지 못했다')
        data = json.loads(block.group(1).replace('<\\!', '<!'))
        left = [it for it in data.get('items', []) if it.get('state') == 'left']
        self.assertTrue(left, '완료로 바꿀 남음 항목이 없다')
        target = left[0]
        target['state'] = 'done'
        target['doneAt'] = data.get('dataAt') or data.get('renderedAt') or FIXED_NOW
        updated = (html[:block.start(1)] + json.dumps(data, ensure_ascii=False)
                   + html[block.end(1):])

        served = tempfile.mkdtemp(prefix='deadhd-refresh-')
        page = os.path.join(served, 'page.html')
        with open(page, 'w', encoding='utf-8') as f:
            f.write(html)
        httpd = start_static_server(served)
        url = 'http://127.0.0.1:%d/page.html' % httpd.server_address[1]
        try:
            self.cdp.viewport(1440)
            self.cdp.goto(url)
            self.cdp.evaluate('sessionStorage.clear()')
            self.cdp.goto(url)
            time.sleep(0.4)
            nodes = self.cdp.evaluate("document.querySelectorAll('.v6node').length")
            self.assertGreater(nodes, 1, '흐름 노드가 그려지지 않았다')
            focused = self.cdp.evaluate(
                "(()=>{const n=[...document.querySelectorAll('.v6node')]"
                ".find(e=>e.getAttribute('data-id')!==%s);"
                "if(!n)return null;n.focus();"
                "return {id:n.getAttribute('data-id'),"
                "count:document.querySelector('.v6prog b').textContent};})()"
                % json.dumps(target.get('id')))
            self.assertIsNotNone(focused, '포커스할 흐름 노드를 찾지 못했다')
            time.sleep(0.3)
            with open(page, 'w', encoding='utf-8') as f:
                f.write(updated)
            after = None
            deadline = time.time() + 30
            while time.time() < deadline:
                after = self.cdp.evaluate(
                    "(()=>({count:document.querySelector('.v6prog b').textContent,"
                    "tag:document.activeElement.tagName,"
                    "id:document.activeElement.getAttribute('data-id')}))()")
                if after['count'] != focused['count']:
                    break
                time.sleep(0.5)
            self.assertNotEqual(after['count'], focused['count'],
                                '갱신 경로로 다시 그리지 않았다')
            self.assertEqual(after['tag'], 'g', '갱신 뒤 포커스가 흐름 노드를 떠났다')
            self.assertEqual(after['id'], focused['id'],
                             '갱신 뒤 포커스가 다른 노드로 갔다')
        finally:
            httpd.shutdown()
            httpd.server_close()
            shutil.rmtree(served, True)

    def test_text_only_plan_change_is_visible_in_the_rail(self):
        note = '15:2x 사용자 결정: 한도 알림톡 수신자를 운영자 번호에서 사이트 소유자 번호로 바꿈'
        self.load('cas1820')
        text = self.cdp.evaluate("document.querySelector('#v6rail').innerText")
        self.assertIn(note, text)


if __name__ == '__main__':
    unittest.main()
