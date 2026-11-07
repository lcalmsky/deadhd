import type {
  CommandRunInput,
  On,
  RenderElement,
  RenderPropsOf,
  SessionStartInput,
  TurnCompleteInput,
  TurnStartInput,
} from 'claude-code'
import type { Engine as TestEngine, MockClock } from 'claude-code/testing'
import { describe, expect, mock, test } from 'claude-code/testing'

import {
  bandAlertLine,
  bandLine,
  cellWidth,
  EMPTY_HUD,
  formatLine,
  normalize,
  resolveDivider,
  resolveHud,
  resolveView,
  statusLine,
} from './register'

const PLUGIN = 'deadhd'
const SESSION_ID = 'ed57a32e-b6cc-48e6-aca1-4d4bf18f60fc'
const STATE_PATH = `/tmp/deadhd-state/${SESSION_ID}.json`
const DATA_PATH = '/tmp/deadhd-cas-1161-r3.json'
const OUT_PATH = '/tmp/deadhd-cas-1161-r3.html'
const HOME = '/Users/tester'
const CONFIG_PATH = `${HOME}/.config/deadhd/config.json`

const SESSION: SessionStartInput = { cwd: '/work', surface: 'terminal', isInteractive: true }

/** Four minutes after the sample's current step started, and two after its last write. */
const NOW = Date.parse('2026-10-09T15:38:53+09:00')

/** What `state.py --off` writes into the state file when the person turns a session off. */
const OFF_MARK = '2026-10-09T15:35:30.123+09:00'

const BAND: RenderPropsOf['AbovePrompt'] = {
  hasSurvey: false,
  isWorking: false,
  maxRows: 20,
  bodyColumns: 100,
  scroll: { offset: 0, bodyRows: 19 },
  view: {},
}

/** The props the engine hands the PromptHint hook; the line itself comes from `next(e)`. */
const HINT: RenderPropsOf['PromptHint'] = {
  isDraft: false,
  isWorking: false,
  hint: '? for shortcuts',
}

/** The tree the engine draws under the deadhd line, as `next(e)` resolves to it. */
const ENGINE_HINT: RenderElement = { type: 'Text', children: ['? for shortcuts'] }

/** One state file, as the skill's state.py and render.py write it. */
const SAMPLE = {
  sessionId: SESSION_ID,
  view: 'band',
  data: DATA_PATH,
  out: OUT_PATH,
  status: 'working',
  since: '2026-10-09T15:34:53+09:00',
  message: null,
  lastTool: null,
  backgroundTasks: [
    { type: 'bash', description: 'watch' },
    { type: 'bash', description: 'build' },
  ],
  compactions: { count: 1, lastAt: '2026-10-09T15:00:00+09:00' },
  summary: {
    title: 'CAS-1161 콘솔 dev 회귀 3회차',
    key: 'CAS-1161',
    keyHref: 'https://example.atlassian.net/browse/CAS-1161',
    lang: 'ko',
    updated: '2026-10-09 15:35 KST',
    counts: { done: 3, now: 1, side: 0, left: 2, blocked: 1 },
    total: 6,
    nowLabel: '실제 화면 확인',
    pr: { text: 'app-api#512', href: 'https://github.com/example/app-api/pull/512' },
    eta: '2026-10-09T16:20:00+09:00' as string | null,
    // render.py 는 보정할 표본이 모자라면 이 키를 null 로 싣는다.
    etaCalibrated: null as string | null,
    allDone: false,
    // SKILL.md 가 데이터 JSON 을 마지막으로 쓴 시각. 「N분 전」 의 기준이다.
    dataAt: '2026-10-09T15:36:53+09:00',
  },
  updatedAt: '2026-10-09T15:36:53+09:00',
}

/** The data file the state file points at, as the skill's render.py reads it. */
const BOARD = {
  key: 'CAS-1161',
  title: 'CAS-1161 콘솔 dev 회귀 3회차',
  lanes: ['준비', '배포'],
  items: [
    { id: 'a', lane: 0, col: 0, label: '준비', sub: '완료', state: 'done' },
    { id: 'b', lane: 0, col: 1, label: 'setup 통합', state: 'left' },
    {
      id: 'c',
      lane: 1,
      col: 0,
      label: '실제 화면 확인',
      sub: '진행',
      state: 'now',
      startedAt: '2026-10-09T15:34:53+09:00',
    },
    { id: 'd', lane: 1, col: 1, label: '배포 검증', sub: '권한 대기', state: 'blocked' },
    { id: 'e', lane: 1, col: 2, label: '정리', state: 'left' },
    { id: 'f', lane: 1, col: 3, label: '보고', sub: '완료', state: 'done' },
  ],
}

const STATE = normalize(SAMPLE, BOARD)

/** One compaction of the sample's conversation, as the engine raises it. */
const COMPACTING = {
  trigger: 'manual' as const,
  messages: [{ role: 'user' as const, text: '이어서 진행해 줘', toolUses: [] }],
}

/** Where the clock starts in the tests that watch the session run: four minutes before NOW. */
const START = NOW - 4 * 60000

/** The first turn of a session, as the engine raises it. */
const TURN: TurnStartInput = { text: '이어서 진행해 줘', turnId: 'turn-1' }

/** That turn's end, as the engine raises it. */
const TURN_END: TurnCompleteInput = {
  answer: '다음 단계로 넘어갑니다.',
  durationMs: 240000,
  isAborted: false,
  turnId: 'turn-1',
  reason: 'answer',
}

/** The session's own state as the mod watches it while the sample's turn runs. */
const RUNNING = '● 작업 중 4분째'

/** The session's own state as the mod watches it with no turn behind it yet. */
const IDLE = '❯ 입력 대기 0분째'

/** The config file that names a view with no state file written yet, and any other key a test sets. */
const configOf = (view: string, extra: Record<string, string> = {}): Record<string, string> => ({
  [CONFIG_PATH]: JSON.stringify({ view, ...extra }),
})

/** The sample with a state-file field or a summary field put where a test wants it. */
const stateOf = (
  patch: Partial<typeof SAMPLE> = {},
  summary: Partial<typeof SAMPLE.summary> = {},
): typeof SAMPLE => ({ ...SAMPLE, ...patch, summary: { ...SAMPLE.summary, ...summary } })

/** The sample's state file with the view the status line's tests draw in. */
const statusState = (
  patch: Partial<typeof SAMPLE> = {},
  summary: Partial<typeof SAMPLE.summary> = {},
): typeof SAMPLE => stateOf({ view: 'statusline', ...patch }, summary)

/** Every file the two reads reach, as the session's directory holds them. */
const filesOf = (
  state: unknown = SAMPLE,
  board: unknown = BOARD,
): Record<string, string> => ({
  [STATE_PATH]: JSON.stringify(state),
  [DATA_PATH]: JSON.stringify(board),
})

/** One `/deadhd-open` run, as the engine raises it. */
const open: CommandRunInput = {
  command: 'deadhd-open',
  args: '',
  origin: { kind: 'composer' },
  presentation: { isFullscreen: false, columns: 100 },
}

/** One `/deadhd-band` run, as the engine raises it. */
const run: CommandRunInput = { ...open, command: 'deadhd-band' }

/** One `/deadhd-statusline` run, as the engine raises it. */
const statusRun: CommandRunInput = { ...open, command: 'deadhd-statusline' }

/** One command's answer, as the engine returns it. */
const result = { exitCode: 0, stderr: '' }

/**
 * The world beneath the plugin, in memory: the files the skill wrote, the
 * engine's own answers, and what the plugin asked the host to do.
 *
 * `skillInRoot` puts render.py at the plugin root rather than under it, which
 * is the skill-folder install; otherwise the skill is `${root}/skills/deadhd`.
 */
function worldOf(
  on: On,
  files: Readonly<Record<string, string>>,
  now = NOW,
  skillInRoot = false,
): {
  clock: MockClock
  registered: string[]
  toasts: string[]
  submitted: string[]
  runs: string[][]
  invalidates: string[]
  stats: string[]
  renderer: { exitCode: number; stdout: string; stderr: string }
  opener: { exitCode: number; stdout: string; stderr: string }
  /** What `next(e)` answers for the band; a test puts another plugin's tree here. */
  below: RenderElement
} {
  const clock = mock.clock(on, { now })
  const registered: string[] = []
  const toasts: string[] = []
  const submitted: string[] = []
  const runs: string[][] = []
  const invalidates: string[] = []
  const stats: string[] = []
  const renderer = { exitCode: 0, stdout: '', stderr: '' }
  const opener = { exitCode: 0, stdout: `opened: browser ${OUT_PATH}`, stderr: '' }

  const world = {
    clock,
    registered,
    toasts,
    submitted,
    runs,
    invalidates,
    stats,
    renderer,
    opener,
    below: ENGINE_NONE as RenderElement,
  }

  mock.env(on, { HOME })

  on('fs.read', ($, e) => {
    const body = files[e.path]

    return body === undefined ? { deny: `ENOENT: ${e.path}` } : { value: body }
  })
  on('fs.stat', ($, e) => {
    stats.push(e.path)

    return skillInRoot && e.path.endsWith('/render.py')
      ? { value: { kind: 'file' as const, size: 0, mtimeMs: 0, isLink: false } }
      : { deny: `ENOENT: ${e.path}` }
  })
  on('session.id', () => ({ value: SESSION_ID }))
  on('session.start', ($, e) => ({ cwd: e.cwd }))
  // 아래에 아무것도 없는 이벤트들: 엔진이 답할 자리를 테스트가 대신한다.
  on('turn.start', ($, e) => ({ turnId: e.turnId }))
  on('turn.complete', ($, e) => ({ text: e.answer }))
  on('session.compact', ($, e) => ({ messages: e.messages }))
  on('ui.toast', ($, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('prompt.submit', ($, e) => {
    submitted.push(e.text)

    return { text: e.text }
  })
  on('ui.invalidate', ($, e) => {
    invalidates.push(e.event)

    return { value: undefined }
  })
  on('command.register', ($, e) => {
    registered.push(e.name)

    return { value: { command: e.name } }
  })
  on('process.run', ($, e) => {
    runs.push([...e.argv])

    const which = e.argv.some(arg => String(arg).endsWith('render.py')) ? renderer : opener

    return {
      value: {
        exitCode: which.exitCode,
        stdout: which.stdout,
        stderr: which.stderr,
        isStdoutTruncated: false,
        isStderrTruncated: false,
      },
    }
  })
  // 아래에 아무것도 없는 답: 밴드를 그리는 훅이 아래 플러그인의 밴드를 물어볼 자리다.
  on('ui.render', () => world.below)

  return world
}

/** The status line's world: the files, the pinned-status answer and the engine's hint tree. */
const statusWorld = (
  on: On,
  files: Readonly<Record<string, string>>,
  hint: RenderElement = ENGINE_HINT,
  now = NOW,
): ReturnType<typeof worldOf> => {
  const world = worldOf(on, files, now)

  pinsNothing(on)
  world.below = hint

  return world
}

/**
 * Starts the session and its first turn where the clock stands, then lets the
 * clock reach NOW: the sample's own step and its own session state are both four
 * minutes in, as the state file says.
 */
async function startsRunning($: TestEngine, clock: MockClock): Promise<void> {
  await $.session.start(SESSION)
  await $.turn.start(TURN)
  await clock.advance(NOW - clock.now())
}

/** Every string a drawn tree holds, in drawing order, a Button's label included. */
const textOf = (node: unknown): string => {
  if (typeof node === 'string') {
    return node
  }

  if (node === null || typeof node !== 'object') {
    return ''
  }

  const element = node as { type?: string; props?: Record<string, unknown>; children?: unknown[] }
  const own = element.type === 'Button' && typeof element.props?.label === 'string' ? element.props.label : ''

  return own + (element.children ?? []).map(textOf).join('')
}

/** Every string a drawn tree draws: a Button's label names it without being drawn. */
const faceOf = (node: unknown): string => {
  if (typeof node === 'string') {
    return node
  }

  if (node === null || typeof node !== 'object') {
    return ''
  }

  const element = node as { children?: unknown[] }

  return (element.children ?? []).map(faceOf).join('')
}

/** A drawn tree as plain data: its own props and the children it holds. */
const elementOf = (node: unknown): { type?: string; props?: Record<string, unknown>; children?: unknown[] } =>
  node as { type?: string; props?: Record<string, unknown>; children?: unknown[] }

/** The rows a drawn tree holds, the outermost Box's children in order. */
const rowsOf = (drawn: unknown): unknown[] => elementOf(drawn).children ?? []

/** Every Button a drawn tree holds, its own props and children, in drawing order. */
const buttonsOf = (node: unknown): { props: Record<string, unknown>; children: unknown[] }[] => {
  if (node === null || typeof node !== 'object') {
    return []
  }

  const element = elementOf(node)
  const own =
    element.type === 'Button' ? [{ props: element.props ?? {}, children: element.children ?? [] }] : []

  return [...own, ...(element.children ?? []).flatMap(buttonsOf)]
}

/** One Text of a drawn line, as the colors, the chip background and the dim flag under test read it. */
type Painted = { text: string; color: unknown; bold: unknown; dim: unknown; background: unknown }

const paintedOf = async (ui: {
  findAll: (query: { type: string }) => Promise<readonly { text: string; props: Record<string, unknown> }[]>
}): Promise<Painted[]> =>
  (await ui.findAll({ type: 'Text' })).map(one => ({
    text: one.text,
    color: one.props.color,
    bold: one.props.bold,
    dim: one.props.dimColor,
    background: one.props.backgroundColor,
  }))

/**
 * The piece whose words are `text`; a trailing space before the button is not
 * part of it. A chip's own Text holds its pieces and shows their words too, so
 * the innermost Text wins.
 */
const pieceOf = (painted: readonly Painted[], text: string): Painted | undefined =>
  painted.find(one => one.text.trim() === text && one.background === undefined) ??
  painted.find(one => one.text.trim() === text)

/** The glyph cells a drawn tree holds; a button's own block is not one. */
const glyphCellsIn = (node: unknown): string[] => {
  if (node === null || typeof node !== 'object') {
    return []
  }

  const element = elementOf(node)

  if (element.type === 'Button') {
    return []
  }

  if (element.type === 'Text' && element.props?.backgroundColor !== undefined) {
    return [textOf(element).trim()]
  }

  return (element.children ?? []).flatMap(glyphCellsIn)
}

/** Answers the pinned-status call a statusline start makes, drawing nothing. */
const pinsNothing = (on: On): void => {
  on('ui.status', () => ({ value: undefined }))
}

const line = (parts: readonly { text: string }[]): string => parts.map(part => part.text).join('')

/** The piece of a drawn line whose words are `text`, the trailing space aside. */
const pieceIn = (
  parts: readonly { text: string; tone: string }[],
  text: string,
): { text: string; tone: string } | undefined => parts.find(part => part.text.trim() === text)

const MOUNT = { plugin: PLUGIN, component: 'AbovePrompt', props: BAND } as const
const MOUNT_HINT = { plugin: PLUGIN, component: 'PromptHint', props: HINT } as const

/** The mark both lines lead with, from the piece a test reads. */
const STATUS_MARK = '◆'

/** The pull request the sample's running step carries, as the row draws it. */
const PR_PIECE = '⎇ app-api#512'

/** The pull request's own words: the part the link wraps, the mark left outside it. */
const PR_TEXT = 'app-api#512'

/** The mark and the count as one piece: no separator falls between them. */
const MARK_COUNT = `${STATUS_MARK} ✓ 3/6`

/** One field as a chip draws it: the glyph alone on its cell, then the words already after one cell. */
const chip = (text: string): string => {
  const [glyph = '', ...rest] = Array.from(text)

  return ` ${glyph} ${rest.join('')}`
}

/** The gap between two fields: chips carry their own padding, so it is one cell. */
const GAP = ' '

/** The whole long row the sample draws, piece by piece. */
const LONG_ROW =
  `${MARK_COUNT} ▓▓▓░░░ · CAS-1161 콘솔 dev 회귀 3회차` +
  `${GAP}${chip('▶ 실제 화면 확인 4분째')}` +
  `${GAP}${chip(PR_PIECE)}` +
  `${GAP}${chip('› 다음 정리')}` +
  `${GAP}${chip('◷ 예상 16:20')}` +
  `${GAP}${chip('↻ 2분 전')}` +
  `${GAP}${chip('✕ 막힘 1: 배포 검증')}` +
  `${GAP}${chip('☐ 남음 2')}` +
  `${GAP}${chip('⇶ 백그라운드 2')}` +
  `${GAP}${chip('⇊ 압축 1')}`

/** The same row with the session's own state, which trails the run's own pieces. */
const LONG_ROW_RUNNING = `${LONG_ROW}${GAP}${chip(RUNNING)}`

/** A control as textOf reads it: its label, then the glyph it draws on its block. */
const controlText = (label: string, glyph: string): string => `${label} ${glyph} `

/** The two controls a line ends with, as textOf reads them. */
const OPENING = controlText('열기', '⧉')
const COLLAPSING = controlText('접기', '−')
const EXPANDING = controlText('펼치기', '+')

/** What the engine draws when the plugin leaves the component to it. */
const ENGINE_OWN: RenderElement = { type: 'Text', children: ['(the engine drew its own)'] }

/** A plugin's own band below deadhd, as `next(e)` resolves with one. */
const BELOW: RenderElement = { type: 'Text', children: ['현타 줄'] }

/** What core answers on the band when no plugin draws one: core's own tree, which draws nothing. */
const ENGINE_NONE: RenderElement = { type: 'engine', ref: 0 }

describe('the band', () => {
  for (const surface of ['terminal', 'desktop'] as const) {
    test(`draws the short line from the session's files, on the ${surface}`, async ($, on) => {
      const { clock } = worldOf(on, filesOf(), START)

      await startsRunning($, clock)

      const ui = await $.ui.mount({ ...MOUNT, surface })
      const drawn = textOf(await ui.drawn())

      expect(drawn).toContain(STATUS_MARK)
      expect(drawn).toContain('▓▓▓░░░ 3/6')
      expect(drawn).toContain('실제 화면 확인 4분째')
      // 조용한 나이 조각이 단계 이름보다 먼저 빠지므로 이 폭에서는 나이가 서지 않는다.
      expect(drawn).not.toContain('2분 전')
      // 다음 단계와 예상도 이 폭에서는 빠진다. 표지·진행·막힘·남음·세션 상태는 남는다.
      expect(drawn).not.toContain('다음 정리')
      expect(drawn).not.toContain('예상 16:20')
      expect(drawn).toContain('막힘 1')
      expect(drawn).toContain('남음 2')
      expect(drawn).toContain('작업 중 4분째')
      expect(drawn).toContain('열기')
      expect(drawn).toContain('접기')
      expect(drawn).not.toContain('CAS-1161')

      await ui.unmount()
    })
  }

  test('draws the session HUD with no state file at all', async ($, on) => {
    // /deadhd 를 실행하기 전이다. 설정이 밴드를 고른 세션에서 그린다.
    const { clock } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    // 상태 파일이 없으니 체크리스트도, 열 페이지도 없다. 열 자리에 켜기 버튼이 선다.
    expect(drawn).not.toContain('막힘')
    expect(drawn).not.toContain('열기')
    expect(drawn).toContain('켜기')
    expect(drawn).toContain('접기')

    await ui.unmount()
  })

  test('draws a session turned off like one with no state file', async ($, on) => {
    // /deadhd off 뒤다. 상태 파일은 남아 있지만 체크리스트는 더 갱신되지 않는다.
    const files = { ...configOf('band'), ...filesOf(stateOf({ offAt: OFF_MARK })) }
    const { clock } = worldOf(on, files, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    // 체크리스트가 빠지고 열기 자리에 켜기 버튼이 선다. 상태 파일이 없는 세션과 같다.
    expect(drawn).not.toContain('막힘')
    expect(drawn).not.toContain('실제 화면 확인')
    expect(drawn).not.toContain('열기')
    expect(drawn).toContain('켜기')
    expect(drawn).toContain('접기')

    await ui.unmount()
  })

  test('a session turned off keeps the view its state file names', async ($, on) => {
    // 설정이 html 을 고른 세션도 상태 파일이 밴드를 고르면 밴드로 그린다.
    const files = { ...configOf('html'), ...filesOf(stateOf({ offAt: OFF_MARK })) }
    const { clock } = worldOf(on, files, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain('켜기')

    await ui.unmount()
  })

  test('asks the model for the checklist when the enable button is pressed', async ($, on) => {
    const { clock, submitted, toasts } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'enable' })

    expect(submitted).toEqual(['deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.'])
    expect(toasts).toEqual(['체크리스트를 켜 달라고 보냈어요'])

    await ui.unmount()
  })

  test('asks once when the enable button is pressed twice', async ($, on) => {
    const { clock, submitted, toasts } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'enable' })
    await ui.press({ key: 'enable' })

    expect(submitted).toEqual(['deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.'])
    expect(toasts).toEqual([
      '체크리스트를 켜 달라고 보냈어요',
      '이미 켜 달라고 보냈어요. 지금 작업이 끝나면 실행돼요',
    ])

    await ui.unmount()
  })

  test('says the checklist will start after the current work when the session is working', async ($, on) => {
    const { clock, submitted, toasts } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({
      ...MOUNT,
      props: { ...BAND, isWorking: true },
      surface: 'terminal',
    })

    await ui.press({ key: 'enable' })

    expect(submitted).toEqual([
      'deadhd 스킬로 이 세션의 체크리스트를 띄워 줘. 이 요청은 앞 작업이 도는 동안 켜기 버튼으로 예약됐어. 그 작업이 끝나 남은 일이 없으면 켜지 말고 한 줄로만 알려 줘.',
    ])
    expect(toasts).toEqual(['지금 작업이 끝나면 체크리스트를 켤게요. 남은 일이 없으면 켜지 않아요'])

    await ui.unmount()
  })

  test('holds the mark until the queued prompt has run its own turn', async ($, on) => {
    const { clock, submitted } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'enable' })
    // 누른 시점에 돌던 턴은 대기 프롬프트의 턴이 아니다: 그 complete 로는 풀리지 않는다.
    await $.turn.complete(TURN_END)
    await ui.press({ key: 'enable' })

    expect(submitted).toHaveLength(1)

    // 대기 프롬프트의 턴이 시작·종료되면 표지가 풀린다.
    await $.turn.start({ ...TURN, turnId: 'turn-2' })
    await $.turn.complete({ ...TURN_END, turnId: 'turn-2' })
    await ui.press({ key: 'enable' })

    expect(submitted).toHaveLength(2)

    await ui.unmount()
  })

  test('asks again when the previous submit did not enter', async ($, on) => {
    const asked: string[] = []

    // 엔진이 submit 을 거절한다: 표지가 남아 다음 누름을 막으면 안 된다.
    on('prompt.submit', {}, ($, e) => {
      asked.push(e.text)

      return { drop: 'busy' }
    })

    const { clock, toasts } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'enable' })
    await ui.press({ key: 'enable' })

    expect(asked).toEqual([
      'deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.',
      'deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.',
    ])
    expect(toasts).toEqual([
      '체크리스트를 켜 달라고 보내지 못했어요',
      '체크리스트를 켜 달라고 보내지 못했어요',
    ])

    await ui.unmount()
  })

  test('with nothing naming the band the engine keeps the row it draws', async ($, on) => {
    worldOf(on, {}).below = ENGINE_OWN

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toBe('(the engine drew its own)')

    await ui.unmount()
  })

  test('a survey on the band is left to the engine', async ($, on) => {
    worldOf(on, filesOf()).below = { type: 'Text', children: ['(a survey)'] }

    await $.session.start(SESSION)

    const ui = await $.ui.mount({
      ...MOUNT,
      surface: 'terminal',
      props: { ...BAND, hasSurvey: true },
    })

    expect(textOf(await ui.drawn())).toBe('(a survey)')

    await ui.unmount()
  })

  test('adds a second row when a step is stuck', async ($, on) => {
    const waiting = stateOf({ status: 'waiting_permission' })

    const { clock } = worldOf(on, filesOf(waiting), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())

    // 권한 대기는 엔진의 다이얼로그라 관측되지 않는다: 상태 파일의 말이 그대로 나온다.
    expect(textOf(rows[0])).toContain('권한 승인 대기 4분째')
    expect(textOf(rows[0])).not.toContain('작업 중')
    expect(textOf(rows[1])).toContain('막힘: 배포 검증 (권한 대기)')

    await ui.unmount()
  })

  test('keeps to one row while nothing needs attention', async ($, on) => {
    const clean = stateOf({}, { counts: { done: 4, now: 1, side: 0, left: 1, blocked: 0 } })

    const { clock } = worldOf(
      on,
      filesOf(clean, { items: BOARD.items.filter(item => item.state !== 'blocked') }),
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain('남음 1')
    expect(drawn).toContain('작업 중 4분째')
    expect(drawn).not.toContain('막힘')
    expect(drawn).not.toContain('막힘:')

    await ui.unmount()
  })

  test('drops the second row when the band has room for one', async ($, on) => {
    const { clock } = worldOf(on, filesOf(stateOf({ status: 'waiting_permission' })), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({
      ...MOUNT,
      surface: 'terminal',
      props: { ...BAND, maxRows: 1 },
    })
    const drawn = textOf(await ui.drawn())

    // 둘째 줄이 사라도 세션 상태는 첫 줄에 남는다.
    expect(rowsOf(await ui.drawn())).toHaveLength(1)
    expect(drawn).toContain('막힘 1')
    expect(drawn).toContain('권한 승인 대기 4분째')
    expect(drawn).not.toContain('막힘:')

    await ui.unmount()
  })

  test('gives the alert row the whole region, since it carries no button', async ($, on) => {
    const board = {
      ...BOARD,
      items: BOARD.items.map(item =>
        item.state === 'blocked' ? { ...item, label: '아주 긴 막힌 단계 이름이 여기에 들어 있다' } : item,
      ),
    }
    const { clock } = worldOf(on, filesOf(SAMPLE, board), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({
      ...MOUNT,
      surface: 'terminal',
      props: { ...BAND, bodyColumns: 60 },
    })
    const rows = rowsOf(await ui.drawn())
    const whole = line(bandAlertLine(normalize(SAMPLE, board), NOW, 60))

    // 1줄째는 버튼 두 개의 폭(18칸)을 뺀 42칸이지만, 2줄째는 60칸을 다 쓴다.
    expect(cellWidth(line(bandAlertLine(normalize(SAMPLE, board), NOW, 42)))).toBeLessThan(
      cellWidth(whole),
    )
    expect(textOf(rows[1])).toBe(`${whole} `)

    await ui.unmount()
  })

  test('folds to one line and opens again from it', async ($, on) => {
    const { clock } = worldOf(on, filesOf(), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain('접기')

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    const folded = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const summary = textOf(await folded.drawn())

    // 접힌 줄은 표지와 세션 상태 한 조각만 남긴다.
    expect(summary).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    expect(summary).not.toContain('/deadhd-band')
    expect(summary).toContain('열기')
    expect(summary).toContain('펼치기')
    expect(summary).not.toContain('막힘')

    await folded.press({ key: 'expand' })
    await folded.unmount()

    const opened = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await opened.drawn())).toContain('막힘 1')

    await opened.unmount()
  })

  test('folds with no state file and carries no way to a page', async ($, on) => {
    const { clock } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    const folded = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const summary = textOf(await folded.drawn())

    expect(summary).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    expect(summary).toContain('펼치기')
    expect(summary).not.toContain('열기')
    expect(summary).toContain('켜기')

    await folded.unmount()
  })

  test('opens again when a step gets stuck while it is folded', async ($, on) => {
    const files = filesOf()

    const { clock } = worldOf(on, files, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    files[STATE_PATH] = JSON.stringify(
      stateOf({}, { counts: { ...SAMPLE.summary.counts, blocked: 2 } }),
    )

    await clock.advance(5000)

    const after = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await after.drawn())

    expect(drawn).toContain('막힘 2')
    expect(drawn).toContain('접기')

    await after.unmount()
  })

  test('stays folded as the turns end', async ($, on) => {
    const files = filesOf()

    const { clock } = worldOf(on, files, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    // 턴이 끝나면 세션은 다시 입력을 기다린다. 접기를 풀 만한 변화는 아니다.
    await $.turn.complete(TURN_END)
    files[STATE_PATH] = JSON.stringify(stateOf({ status: 'idle' }))

    await clock.advance(15000)

    const after = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await after.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip('❯ 입력 대기 0분째')}`)
    expect(drawn).toContain('펼치기')
    expect(drawn).not.toContain('막힘')

    await after.unmount()
  })

  for (const surface of ['terminal', 'desktop'] as const) {
    test(`paints each piece with its theme key, on the ${surface}`, async ($, on) => {
      const { clock } = worldOf(on, filesOf(), START)

      await startsRunning($, clock)

      const ui = await $.ui.mount({ ...MOUNT, surface })
      const painted = await paintedOf(ui)
      const separators = painted.filter(one => one.text.includes('·'))

      expect(pieceOf(painted, STATUS_MARK)).toMatchObject({ color: 'claude', bold: true })
      expect(pieceOf(painted, '▓▓▓')?.color).toBe('success')
      expect(pieceOf(painted, '░░░')?.color).toBe('subtle')
      expect(pieceOf(painted, '3/6')).toMatchObject({ color: 'success', bold: true })
      expect(pieceOf(painted, '실제 화면 확인')).toMatchObject({
        color: 'suggestion',
        bold: true,
      })
      expect(pieceOf(painted, '4분째')).toMatchObject({ color: 'suggestion', bold: true })
      expect(pieceOf(painted, '막힘 1')).toMatchObject({ color: 'error', bold: true })
      expect(pieceOf(painted, '남음 2')?.color).toBe('text')
      expect(pieceOf(painted, '작업 중 4분째')).toMatchObject({ color: 'suggestion', bold: true })
      expect(separators.length).toBeGreaterThan(0)
      expect(separators.every(one => one.color === 'subtle')).toBe(true)

      await ui.unmount()
    })
  }

  test('paints the stuck step on the second row and the session state on the first', async ($, on) => {
    const { clock } = worldOf(on, filesOf(stateOf({ status: 'idle' })), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const painted = await paintedOf(ui)

    expect(pieceOf(painted, '막힘:')).toMatchObject({ color: 'error', bold: true })
    expect(pieceOf(painted, '배포 검증 (권한 대기)')).toMatchObject({ color: 'error', bold: true })
    // 상태 파일이 idle 이라 해도 관측한 턴이 그 위에 선다.
    expect(pieceOf(painted, '작업 중 4분째')).toMatchObject({ color: 'suggestion', bold: true })
    expect(pieceOf(painted, '입력 대기 4분째')).toBeUndefined()

    await ui.unmount()
  })

  test('ends with 완료 once every step is done', async ($, on) => {
    const ended = stateOf(
      {},
      {
        allDone: true,
        counts: { done: 6, now: 0, side: 0, left: 0, blocked: 0 },
      },
    )

    const done = BOARD.items.map(item => ({ ...item, state: 'done' }))

    worldOf(on, filesOf(ended, { ...BOARD, items: done }))

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain('완료')

    await ui.unmount()
  })

  test("draws the band a plugin below draws, under deadhd's own line", async ($, on) => {
    const world = worldOf(on, filesOf(), START)

    world.below = BELOW

    await startsRunning($, world.clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain(STATUS_MARK)
    expect(drawn).toContain('현타 줄')
    expect(drawn.indexOf(STATUS_MARK)).toBeLessThan(drawn.indexOf('현타 줄'))

    await ui.unmount()
  })

  test('draws the band below it while it is folded', async ($, on) => {
    const world = worldOf(on, filesOf(), START)

    world.below = BELOW

    await startsRunning($, world.clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    const folded = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const summary = textOf(await folded.drawn())

    expect(summary).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    expect(summary).toContain('현타 줄')
    expect(summary.indexOf(STATUS_MARK)).toBeLessThan(summary.indexOf('현타 줄'))

    await folded.unmount()
  })

  test("draws only its own line when core answers the band's own empty tree", async ($, on) => {
    const world = worldOf(on, filesOf(), START)

    world.below = ENGINE_NONE

    await startsRunning($, world.clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = await ui.drawn()

    expect(textOf(drawn)).toContain(STATUS_MARK)
    expect(textOf(drawn)).not.toContain('현타 줄')
    // 엔진의 빈 트리는 행이 되지 않는다: 밴드 줄과 막힘 줄, 두 줄 그대로다.
    expect(rowsOf(drawn)).toHaveLength(2)
    expect(JSON.stringify(drawn)).not.toContain('"engine"')

    await ui.unmount()
  })

  test('draws the band a plugin below draws when the session has no state file', async ($, on) => {
    const world = worldOf(on, configOf('band'), START)

    world.below = BELOW

    await startsRunning($, world.clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    expect(drawn).toContain('켜기')
    expect(drawn).toContain('현타 줄')
    expect(drawn.indexOf(STATUS_MARK)).toBeLessThan(drawn.indexOf('현타 줄'))

    await ui.unmount()
  })
})

describe('the band line', () => {
  test('carries the progress, the current step, the next step, the estimate, the age and the counts', () => {
    expect(line(bandLine(STATE, NOW, 200))).toBe(
      `${STATUS_MARK} · ▓▓▓░░░ 3/6` +
        `${GAP}${chip('▶ 실제 화면 확인 4분째')}` +
        `${GAP}${chip('› 다음 정리')}` +
        `${GAP}${chip('◷ 예상 16:20')}` +
        `${GAP}${chip('↻ 2분 전')}` +
        `${GAP}${chip('✕ 막힘 1')}` +
        `${GAP}${chip('☐ 남음 2')}`,
    )
  })

  test('leads with the mark the status line leads with, not the command name', () => {
    const drawn = line(bandLine(STATE, NOW, 200))

    expect(drawn.startsWith(`${STATUS_MARK} ·`)).toBe(true)
    expect(drawn).not.toContain('/deadhd-band')
  })

  test('marks work running in parallel with its own glyph and color', () => {
    const parallel = normalize(
      stateOf({}, { counts: { done: 0, now: 0, side: 1, left: 0, blocked: 0 } }),
      { items: [{ label: '병렬 작업', state: 'side', lane: 0, col: 0 }] },
    )
    const parts = bandLine(parallel, NOW, 200)

    expect(line(parts)).toContain('병렬 작업')
    expect(parts.find(part => part.text.includes('◐'))?.tone).toBe('autoAccept')
  })

  test('leaves out what the session does not have', () => {
    const bare = normalize({ status: 'working', summary: { title: '', lang: 'ko', total: 1, counts: { done: 1 } } })

    expect(line(bandLine(bare, NOW, 200))).toBe(`${STATUS_MARK} · ▓▓▓▓▓▓ 1/1`)
  })

  test('cuts the current step so the row fits', () => {
    const long = {
      ...STATE!,
      current: { ...STATE!.current!, label: '아주 긴 단계 이름이 여기에 들어 있다' },
    }
    const drawn = line(bandLine(long, NOW, 60))

    expect(cellWidth(drawn)).toBeLessThanOrEqual(60)
    expect(drawn).toContain('…')
    expect(drawn).toContain('3/6')
    expect(drawn).toContain('남음 2')
  })

  test('drops the current step when not even one column of it fits', () => {
    const long = {
      ...STATE!,
      current: { ...STATE!.current!, label: '아주 긴 단계 이름이 여기에 들어 있다' },
    }

    // Past the step, the left count is the next piece the band's row spares.
    // The mark leaves the row's other pieces 31 cells before not one of the
    // step's own is left.
    expect(line(bandLine(long, NOW, 31))).toBe(`${STATUS_MARK} · ▓▓▓░░░ 3/6${GAP}${chip('✕ 막힘 1')}`)
  })

  test('fits the row in 60 and 40 cells, as the status line does', () => {
    const long = {
      ...STATE!,
      current: { ...STATE!.current!, label: '아주 긴 단계 이름이 여기에 들어 있다' },
    }

    for (const maxCols of [60, 40]) {
      expect(cellWidth(line(bandLine(long, NOW, maxCols)))).toBeLessThanOrEqual(maxCols)
    }
  })

  test('keeps the step name whole on every width that still draws the next step or the estimate', () => {
    for (let maxCols = 20; maxCols <= 80; maxCols++) {
      const drawn = line(bandLine(STATE, NOW, maxCols))

      // 다음 단계와 예상은 단계 이름보다 먼저 빠지므로, 둘 중 하나가 서 있는 폭에는 이름이 온전하다.
      if (drawn.includes('›') || drawn.includes('◷')) {
        expect(drawn).toContain('실제 화면 확인')
      }
    }
  })

  test('gives the estimate up after the next step', () => {
    const estimateAlone: number[] = []
    const nextAlone: number[] = []

    for (let maxCols = 20; maxCols <= 80; maxCols++) {
      const drawn = line(bandLine(STATE, NOW, maxCols))

      if (drawn.includes('◷') && !drawn.includes('›')) estimateAlone.push(maxCols)
      if (drawn.includes('›') && !drawn.includes('◷')) nextAlone.push(maxCols)
    }

    expect(estimateAlone.length).toBeGreaterThan(0)
    expect(nextAlone).toEqual([])
  })
})

describe('the single-tone symbols and the icon cells', () => {
  /** The emoji the lines drew before the symbols took their places. */
  const EMOJI = ['⏭', '⏱', '🔄', '⏳', '🧵', '⌨️', '🔐', '🔧', '🗜', '🔀', '⛔', '🛑', '⚠️']

  const expectNoEmoji = (drawn: string): void => {
    for (const one of EMOJI) {
      expect([one, drawn.includes(one)]).toEqual([one, false])
    }
  }

  test('draws no emoji on the long row', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expectNoEmoji(textOf(await ui.drawn()))

    await ui.unmount()
  })

  test('draws no emoji on the band or its alert row', async ($, on) => {
    const { clock } = worldOf(on, filesOf(), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expectNoEmoji(textOf(await ui.drawn()))

    await ui.unmount()
  })

  test('draws no emoji on the folded row', async ($, on) => {
    const { clock } = worldOf(on, filesOf(), START)

    await startsRunning($, clock)
    await $.command.run(run)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expectNoEmoji(textOf(await ui.drawn()))
    // 접힌 줄의 세션 상태도 기호 칸을 얻는다. 접기 버튼의 바탕은 칩이 아니다.
    expect(glyphCellsIn(await ui.drawn())).toEqual(['●'])

    await ui.unmount()
  })

  test('draws each chip field with its glyph on a tone cell and the words bare', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const drawn = await ui.drawn()
    const painted = await paintedOf(ui)

    expect(glyphCellsIn(drawn)).toEqual(['▶', '⎇', '›', '◷', '↻', '✕', '☐', '⇶', '⇊', '●'])

    for (const [glyph, background] of [
      ['▶', 'suggestion'],
      ['⎇', 'permission'],
      ['›', 'inactive'],
      ['◷', 'planMode'],
      // 조용한 조각은 그 바탕이 inverseText 를 읽히지 않아 inactive 로 칠한다.
      ['↻', 'inactive'],
      ['✕', 'error'],
      ['☐', 'text'],
      ['⇶', 'ide'],
      ['⇊', 'remember'],
      ['●', 'suggestion'],
    ] as const) {
      expect(pieceOf(painted, glyph)).toMatchObject({ background, color: 'inverseText', bold: true })
    }

    // 글자 부분은 바탕 없이 제 색과 굵기를 그대로 쓴다.
    expect(pieceOf(painted, '실제 화면 확인')).toMatchObject({
      background: undefined,
      color: 'suggestion',
      bold: true,
    })
    expect(pieceOf(painted, '다음 정리')).toMatchObject({ background: undefined, color: 'inactive' })
    expect(pieceOf(painted, '2분 전')).toMatchObject({ background: undefined, color: 'subtle' })

    // 회색 칩은 어디에도 남지 않는다. 버튼이 스스로 칠한 바탕은 칩이 아니다.
    expect(
      painted.filter(one => one.background === 'subtle' && !['−', '+'].includes(one.text.trim())),
    ).toEqual([])

    // 표지·진행·제목은 바탕 없이 그린다.
    expect(pieceOf(painted, STATUS_MARK)?.background).toBeUndefined()
    expect(pieceOf(painted, '✓ 3/6')?.background).toBeUndefined()
    expect(pieceOf(painted, 'CAS-1161')?.background).toBeUndefined()
    expect(pieceOf(painted, '콘솔 dev 회귀 3회차')?.background).toBeUndefined()

    await ui.unmount()
  })

  test('gives the fields that opened with no glyph one, on its own tone cell', () => {
    const iconsOf = (parts: readonly { text: string; background?: string }[], glyph: string) =>
      parts.find(part => part.text.trim() === glyph)

    const band = bandLine(STATE, NOW, 200)
    expect(line(band)).toContain(chip('✕ 막힘 1'))
    expect(line(band)).toContain(chip('☐ 남음 2'))
    expect(iconsOf(band, '✕')?.background).toBe('error')
    expect(iconsOf(band, '☐')?.background).toBe('text')

    const done = bandLine({ ...STATE!, blocked: 0, left: 0, allDone: true }, NOW, 200)
    expect(line(done)).toContain(chip('✓ 완료'))
    expect(iconsOf(done, '✓')?.background).toBe('success')

    const board = {
      ...BOARD,
      items: BOARD.items.map(item =>
        item.state === 'blocked' ? { ...item, ask: '권한을 승인해 주세요' } : item,
      ),
    }
    const alert = bandAlertLine(normalize(SAMPLE, board), NOW, 200)
    expect(line(alert)).toContain(chip('✎ 할 일: 권한을 승인해 주세요'))
    expect(iconsOf(alert, '✎')?.background).toBe('warning')
  })

  test('sets the dot only between the plain fields, never beside a chip', () => {
    for (const parts of [bandLine(STATE, NOW, 200), statusLine(STATE, NOW, 240)]) {
      const dots = parts.flatMap((part, at) => (part.text === ' · ' ? [at] : []))

      // 표지·진행과 제목 사이 한 곳에만 구분점이 선다.
      expect(dots).toHaveLength(1)

      for (const at of dots) {
        expect(parts[at - 1]?.chip).not.toBe(true)
        expect(parts[at + 1]?.chip).not.toBe(true)
      }

      // 칩은 기호를 제 칸에 홀로 세우고, 그 뒤 글자를 바탕 없이 잇는다.
      let at = 0

      while (at < parts.length) {
        if (parts[at]?.chip !== true) {
          at += 1
          continue
        }

        const run: { text: string; background?: string }[] = []

        while (at < parts.length && parts[at]?.chip === true) {
          run.push(parts[at]!)
          at += 1
        }

        expect(run[0]?.text).toMatch(/^ \S+ $/)
        expect(run[0]?.background).toBeDefined()
        expect(run.slice(1).every(part => part.background === undefined)).toBe(true)
        expect(run.length).toBeGreaterThanOrEqual(2)
      }
    }
  })

  test('keeps every drawn row inside the cells it was given, with a long title and every field', () => {
    const long = { ...STATE!, title: '아주 긴 제목이 여기에 들어 있다 '.repeat(6) }
    const watched = {
      ...EMPTY_HUD,
      startedAt: '2026-10-09T15:34:53+09:00',
      turnAt: '2026-10-09T15:34:53+09:00',
      tool: 'Bash',
      toolAt: '2026-10-09T15:38:41+09:00',
      compactions: 1,
    }

    // 40칸 아래로는 줄이 반드시 지켜야 하는 조각(표지·진행·세션 상태)만으로도 예산을 넘는다.
    for (let maxCols = 40; maxCols <= 240; maxCols++) {
      expect([maxCols, cellWidth(line(statusLine(long, NOW, maxCols, watched))) <= maxCols]).toEqual([
        maxCols,
        true,
      ])
      expect([maxCols, cellWidth(line(bandLine(long, NOW, maxCols, watched))) <= maxCols]).toEqual([
        maxCols,
        true,
      ])
    }
  })
})

describe('the freshness piece', () => {
  /** The sample written `minutes` ago, as the summary's `dataAt` says. */
  const behind = (minutes: number, patch: object = {}, summary: object = {}) =>
    normalize(
      stateOf(patch, { dataAt: new Date(NOW - minutes * 60000).toISOString(), ...summary }),
      BOARD,
    )

  test('draws the age after the step a line marks', () => {
    const parts = bandLine(STATE, NOW, 200)

    expect(parts.findIndex(one => one.text.includes('▶'))).toBeGreaterThanOrEqual(0)
    expect(parts.findIndex(one => one.text.includes('↻'))).toBeGreaterThan(
      parts.findIndex(one => one.text.includes('▶')),
    )
  })

  test('gives the quiet age up before the step name when the band is narrow', () => {
    const written = behind(2)
    const quiet: string[] = []

    // 다음 단계와 예상 조각이 줄에 더해져, 조용한 나이가 설 수 있는 폭은 70칸보다 넓다.
    for (let maxCols = 20; maxCols <= 100; maxCols++) {
      const drawn = line(bandLine(written, NOW, maxCols))

      if (drawn.includes('↻')) {
        quiet.push(drawn)
      }
    }

    // 조용한 나이는 단계 이름보다 먼저 빠진다: 나이가 서 있는 폭에는 이름이 온전하다.
    expect(quiet.length).toBeGreaterThan(0)
    expect(quiet.every(one => one.includes('실제 화면 확인'))).toBe(true)
  })

  test('keeps a loud age while the step name gives way beside it', () => {
    const written = behind(45)
    const shortened: string[] = []

    for (let maxCols = 20; maxCols <= 70; maxCols++) {
      const drawn = line(bandLine(written, NOW, maxCols))

      if (drawn.includes('▶') && !drawn.includes('실제 화면 확인')) {
        shortened.push(drawn)
      }
    }

    // 낡음 조각은 조용한 나이와 달리 먼저 빠지지 않는다: 이름이 깎이는 폭에도 아직 서 있다.
    expect(shortened.length).toBeGreaterThan(0)
    expect(shortened.every(one => one.includes('낡음 45분 전'))).toBe(true)
  })

  test("names the age as 낡음 while the session works and falls behind", () => {
    const parts = bandLine(behind(45), NOW, 200)

    expect(pieceIn(parts, '낡음 45분 전')?.tone).toBe('error')
    expect(formatLine(behind(45), NOW, 240)).toContain('낡음 45분 전')
  })

  test('keeps the age quiet while the session waits on the person', () => {
    // startedAt 만 있고 도는 턴도 끝난 턴도 없으면 입력 대기다. 상태 파일이 낡아도 경고는 없다.
    const waiting = { ...EMPTY_HUD, startedAt: new Date(START).toISOString() }

    expect(line(bandLine(behind(45), NOW, 200, waiting))).toContain('45분 전')
    expect(formatLine(behind(45), NOW, 240, waiting)).toContain('45분 전')
  })

  test('keeps the age quiet once the checklist is done', () => {
    const done = behind(45, {}, { allDone: true })

    expect(line(bandLine(done, NOW, 200))).toContain('45분 전')
  })

  test('keeps the age quiet while the person has to approve something', () => {
    const permission = behind(45, { status: 'waiting_permission' })

    expect(line(bandLine(permission, NOW, 200))).toContain('45분 전')
  })

  test('keeps a step run of time whole when the row is cut', () => {
    const running = {
      ...STATE!,
      current: {
        ...STATE!.current!,
        label: 'PR·머지',
        startedAt: new Date(NOW - 105 * 60000).toISOString(),
      },
    }

    for (let maxCols = 20; maxCols <= 70; maxCols++) {
      const drawn = line(bandLine(running, NOW, maxCols))

      expect(drawn).not.toMatch(/[0-9]…/)
      // 단계 조각이 남아 있으면 걸린 시간도 온전히 남는다.
      if (drawn.includes('▶')) {
        expect(drawn).toContain('105분째')
      }
    }
  })

  test('cuts a label inside a number without leaving half of it', () => {
    const numbered = { ...STATE!, current: { ...STATE!.current!, label: 'PR 1059 리뷰', startedAt: null } }
    const drawn: string[] = []

    for (let maxCols = 20; maxCols <= 70; maxCols++) {
      drawn.push(line(bandLine(numbered, NOW, maxCols)))
    }

    // 숫자 중간에서 끊긴 조각은 남지 않는다: 1…, 10…, 105… 는 어느 폭에도 없다.
    for (const row of drawn) {
      expect(row).not.toMatch(/1(?:0(?:5)?)?…/)
    }

    // 실제로 그 자리에서 잘리는 폭이 있어야 위의 확인이 의미를 갖는다.
    expect(drawn.some(one => one.includes('PR …'))).toBe(true)
  })

  test('keeps the run of time on the status line too', () => {
    const running = {
      ...STATE!,
      title: '',
      key: null,
      current: {
        ...STATE!.current!,
        label: 'PR·머지',
        startedAt: new Date(NOW - 105 * 60000).toISOString(),
      },
    }

    for (let maxCols = 20; maxCols <= 200; maxCols++) {
      const drawn = line(statusLine(running, NOW, maxCols))

      expect(drawn).not.toMatch(/[0-9]…/)
      if (drawn.includes('▶')) {
        expect(drawn).toContain('105분째')
      }
    }
  })
})

describe('the band alerts', () => {
  test('names the stuck step', () => {
    const waiting = { ...STATE!, status: 'waiting_permission' }

    expect(line(bandAlertLine(waiting, NOW, 200))).toBe(chip('✕ 막힘: 배포 검증 (권한 대기)'))
  })

  test('is empty while the session works and no step is stuck', () => {
    const clean = { ...STATE!, blocked: 0, stuck: null }

    expect(bandAlertLine(clean, NOW, 200)).toEqual([])
  })

  test('names what the user has to do beside the stuck step', () => {
    const board = {
      ...BOARD,
      items: BOARD.items.map(item =>
        item.state === 'blocked' ? { ...item, ask: '권한을 승인해 주세요' } : item,
      ),
    }
    const stuck = normalize(SAMPLE, board)

    expect(line(bandAlertLine(stuck, NOW, 200))).toBe(
      `${chip('✕ 막힘: 배포 검증 (권한 대기)')}${GAP}${chip('✎ 할 일: 권한을 승인해 주세요')}`,
    )

    for (const maxCols of [40, 60]) {
      expect(cellWidth(line(bandAlertLine(stuck, NOW, maxCols)))).toBeLessThanOrEqual(maxCols)
    }
  })

  test('keeps the stuck step named wherever the ask beside it still shows', () => {
    // 할 일이 보이는 폭에서는 막힌 단계 이름도 최소 한 글자는 남아야 한다.
    const board = {
      ...BOARD,
      items: BOARD.items.map(item =>
        item.state === 'blocked' ? { ...item, ask: '권한을 승인해 주세요' } : item,
      ),
    }
    const stuck = normalize(SAMPLE, board)

    for (let maxCols = 20; maxCols <= 70; maxCols++) {
      const drawn = line(bandAlertLine(stuck, NOW, maxCols))

      expect(cellWidth(drawn)).toBeLessThanOrEqual(maxCols)

      if (drawn.includes('할 일')) {
        expect(drawn).toMatch(/✕  막힘: \S/)
      }
    }
  })

  test('leaves the alert row empty for an ask on a step that is not blocked', () => {
    // 막힘을 풀며 state 만 바꾸고 ask 를 남긴 데이터다. 그 ask 는 어디에도 그리지 않는다.
    const board = {
      ...BOARD,
      items: BOARD.items.filter(item => item.state !== 'blocked').map(item =>
        item.state === 'now' ? { ...item, ask: '화면을 확인해 주세요' } : item,
      ),
    }
    const state = normalize(
      stateOf({}, { counts: { done: 3, now: 1, side: 0, left: 2, blocked: 0 } }),
      board,
    )

    expect(bandAlertLine(state, NOW, 200)).toEqual([])
  })
})

describe('the status hint', () => {
  for (const surface of ['terminal', 'desktop'] as const) {
    test(`draws the long row and the engine hint as two rows, on the ${surface}`, async ($, on) => {
      const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

      await startsRunning($, clock)

      const ui = await $.ui.mount({ ...MOUNT_HINT, surface })
      const drawn = await ui.drawn()
      const rows = rowsOf(drawn)

      expect(elementOf(drawn).props?.flexDirection).toBe('column')
      expect(rows).toHaveLength(2)
      // 버튼 두 개는 줄 뒤에 나란히 붙는다.
      expect(textOf(rows[0])).toBe(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)
      // 엔진이 훅을 떠나는 트리에 붙이는 소유 표지(`part`)는 비교에서 뺀다.
      expect(rows[1]).toMatchObject(ENGINE_HINT)

      await ui.unmount()
    })

    test(`links the key and the pull request, on the ${surface}`, async ($, on) => {
      statusWorld(on, filesOf(statusState()))

      await $.session.start(SESSION)

      const ui = await $.ui.mount({ ...MOUNT_HINT, surface })
      const links = await ui.findAll({ type: 'Link' })
      const drawn = textOf(await ui.drawn())

      expect(links.map(one => one.props.href)).toEqual([
        'https://example.atlassian.net/browse/CAS-1161',
        'https://github.com/example/app-api/pull/512',
      ])
      expect(textOf(links[0])).toBe('CAS-1161')
      expect(textOf(links[1])).toBe(PR_TEXT)
      expect(drawn).toContain(chip(PR_PIECE))
      expect(drawn).toContain('열기')

      await ui.unmount()
    })
  }

  test('links the key and the pull request words alone, their neighbours left outside', async ($, on) => {
    statusWorld(on, filesOf(statusState({}, { title: '다른 제목' })))

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const links = await ui.findAll({ type: 'Link' })

    expect(textOf(links[0])).toBe('CAS-1161')
    expect(textOf(links[1])).toBe(PR_TEXT)

    await ui.unmount()
  })

  test('keeps the buttons and the session state on the folded row, naming no command', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)
    await $.command.run(statusRun)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const drawn = textOf(await ui.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    // 접힌 줄은 명령 이름 대신 버튼 두 개로 되돌아가는 길을 알린다.
    expect(drawn).toContain('열기')
    expect(drawn).toContain('펼치기')
    expect(drawn).not.toContain('/deadhd-statusline')
    expect(drawn).not.toContain('남음 2')

    await ui.unmount()
  })

  test('opens the page from the hint button, in the same two steps as the band', async ($, on) => {
    const { toasts, runs } = statusWorld(on, filesOf(statusState()))

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    await ui.press({ key: 'open' })
    await ui.unmount()

    expect(runs).toHaveLength(2)
    expect(runs[0]?.slice(0, 1)).toEqual(['python3'])
    expect(runs[0]?.[1]?.endsWith('/render.py')).toBe(true)
    expect(runs[0]?.slice(2)).toEqual(['--page', '--session', SESSION_ID, DATA_PATH, OUT_PATH])
    expect(runs[1]?.[0]).toBe('bash')
    expect(runs[1]?.[1]?.endsWith('/open.sh')).toBe(true)
    expect(runs[1]?.[2]).toBe(OUT_PATH)
    expect(toasts).toEqual(['HTML 페이지를 열었어요'])
  })

  test('leaves the engine hint its own tree and color', async ($, on) => {
    const hint: RenderElement = { type: 'Text', props: { color: 'warning' }, children: ['esc to interrupt'] }

    statusWorld(on, filesOf(statusState()), hint)

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const painted = await paintedOf(ui)

    expect(pieceOf(painted, 'esc to interrupt')?.color).toBe('warning')

    await ui.unmount()
  })

  for (const surface of ['terminal', 'desktop'] as const) {
    test(`paints each piece with its theme key, on the ${surface}`, async ($, on) => {
      const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

      await startsRunning($, clock)

      const ui = await $.ui.mount({ ...MOUNT_HINT, surface })
      const painted = await paintedOf(ui)
      const separators = painted.filter(one => one.text.includes('·'))

      expect(pieceOf(painted, STATUS_MARK)).toMatchObject({ color: 'claude', bold: true })
      expect(pieceOf(painted, '✓ 3/6')).toMatchObject({ color: 'success', bold: true })
      expect(pieceOf(painted, '▓▓▓')?.color).toBe('success')
      expect(pieceOf(painted, '░░░')?.color).toBe('subtle')
      expect(pieceOf(painted, 'CAS-1161')).toMatchObject({ color: 'permission', bold: true })
      expect(pieceOf(painted, '콘솔 dev 회귀 3회차')?.color).toBe('text')
      expect(pieceOf(painted, '실제 화면 확인')).toMatchObject({
        color: 'suggestion',
        bold: true,
      })
      expect(pieceOf(painted, '4분째')).toMatchObject({ color: 'suggestion', bold: true })
      expect(pieceOf(painted, '⎇')).toMatchObject({ color: 'inverseText', background: 'permission' })
      expect(pieceOf(painted, PR_TEXT)).toMatchObject({ color: 'permission' })
      expect(pieceOf(painted, '다음 정리')?.color).toBe('inactive')
      expect(pieceOf(painted, '예상 16:20')?.color).toBe('planMode')
      expect(pieceOf(painted, '2분 전')?.color).toBe('subtle')
      expect(pieceOf(painted, '막힘 1')).toMatchObject({ color: 'error', bold: true })
      expect(pieceOf(painted, ': 배포 검증')).toMatchObject({ color: 'error', bold: true })
      expect(pieceOf(painted, '남음 2')?.color).toBe('text')
      expect(pieceOf(painted, '백그라운드 2')?.color).toBe('ide')
      expect(pieceOf(painted, '압축 1')?.color).toBe('remember')
      expect(pieceOf(painted, '작업 중 4분째')).toMatchObject({ color: 'suggestion', bold: true })
      expect(separators.length).toBeGreaterThan(0)
      expect(separators.every(one => one.color === 'subtle')).toBe(true)

      await ui.unmount()
    })
  }

  test('falls quiet, warns, then stops, as the last write falls behind', async ($, on) => {
    const written = (minutes: number): typeof SAMPLE =>
      statusState({}, { dataAt: new Date(NOW - minutes * 60000).toISOString() })

    const { clock } = statusWorld(on, filesOf(written(11)))

    // 경고와 낡음은 작업 중인 세션에만 붙는다. 턴을 띄워 그 상태로 그린다.
    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const painted = await paintedOf(ui)

    expect(pieceOf(painted, '11분 전')?.color).toBe('warning')

    await ui.unmount()
  })

  test('keeps the row whole under a long engine hint', async ($, on) => {
    const { clock } = statusWorld(
      on,
      filesOf(statusState()),
      { type: 'Text', children: ['x'.repeat(200)] },
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())
    const painted = await paintedOf(ui)

    expect(textOf(rows[0])).toBe(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)
    expect(textOf(rows[1])).toBe('x'.repeat(200))
    expect(pieceOf(painted, '남음 2')).toBeDefined()

    await ui.unmount()
  })

  test('cuts the long row to its budget', async ($, on) => {
    const long = statusState({}, { title: '아주 긴 제목이 여기에 들어 있다 '.repeat(12) })

    statusWorld(on, filesOf(long))

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())
    const painted = await paintedOf(ui)

    // 기호로 그린 버튼의 칸을 세야 한다. textOf 는 접근성 이름인 label 까지 읽는다.
    expect(cellWidth(faceOf(rows[0]))).toBeLessThanOrEqual(240)
    expect(textOf(rows[0])).toContain('…')
    expect(pieceOf(painted, '남음 2')).toBeDefined()
    // The button is drawn outside the budget, so the row keeps it however tight it gets.
    expect(textOf(rows[0])).toContain('열기')
    expect(faceOf(rows[0])).toContain('⧉')

    await ui.unmount()
  })

  test('cuts the long row to the width the surface measured', async ($, on) => {
    const long = statusState({}, { title: '아주 긴 제목이 여기에 들어 있다 '.repeat(12) })

    statusWorld(on, filesOf(long))

    await $.session.start(SESSION)

    const narrow = await $.ui.mount({
      ...MOUNT_HINT,
      surface: 'terminal',
      viewport: { columns: 120, rows: 24 },
    })
    const cut = textOf(rowsOf(await narrow.drawn())[0])

    await narrow.unmount()

    const wide = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const whole = textOf(rowsOf(await wide.drawn())[0])

    await wide.unmount()

    // PromptHint hands the tree no width of its own, so the viewport's cells are
    // the budget: the narrow surface gives way where a 240-cell one keeps the pieces.
    expect(whole).toContain('실제 화면 확인')
    expect(whole).toContain(chip(PR_PIECE))
    expect(cut).not.toContain('실제 화면 확인')
    expect(cut).not.toContain('압축 1')
    expect(cut).toContain(chip(PR_PIECE))
    expect(cut).toContain('남음 2')
    expect(cut).toContain('✓ 3/6')
    expect(cellWidth(cut)).toBeLessThan(cellWidth(whole))
    // The hint line is drawn indented, so of the screen's 120 cells the four of
    // indent and the two three-cell buttons with the space before each are not
    // the line's to draw in.
    expect(cellWidth(formatLine(normalize(long, BOARD), NOW, 108))).toBeLessThanOrEqual(108)
    expect(cellWidth(cut)).toBeLessThan(cellWidth(whole))
  })

  test('keeps the line and its two buttons inside the viewport', async ($, on) => {
    const long = statusState({}, { title: '아주 긴 제목이 여기에 들어 있다 '.repeat(12) })

    statusWorld(on, filesOf(long))

    await $.session.start(SESSION)

    const ui = await $.ui.mount({
      ...MOUNT_HINT,
      surface: 'terminal',
      viewport: { columns: 120, rows: 24 },
    })
    const row = faceOf(rowsOf(await ui.drawn())[0])

    // 120칸에서 들여쓰기 4칸과 3칸짜리 버튼 두 개, 그 앞 여백 한 칸씩을 뺀 108칸이 줄의 몫이다.
    // 버튼 자리를 걷어내면 끝 글자까지 107칸이 남는다.
    expect(cellWidth(row.replace(/\s+⧉\s+−\s*$/, '').trimEnd())).toBe(107)
    // 줄에 붙은 여백과 기호 버튼까지 더해도 화면 안에 남는다.
    expect(cellWidth(row)).toBeLessThanOrEqual(120)

    await ui.unmount()
  })

  test('with no state file draws the session HUD and keeps the state file out of it', async ($, on) => {
    // /deadhd 를 실행하기 전, 설정이 상태줄을 고른 세션이다.
    const { clock } = statusWorld(on, configOf('statusline'), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())
    const drawn = textOf(rows[0])

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    // 상태 파일이 없으니 체크리스트도, 열 페이지도 없다. 열 자리에 켜기 버튼이 선다.
    expect(drawn).not.toContain('남음')
    expect(drawn).not.toContain('열기')
    expect(drawn).toContain('켜기')
    expect(drawn).toContain('접기')
    // 엔진이 훅을 떠나는 트리에 붙이는 소유 표지(`part`)는 비교에서 뺀다.
    expect(rows[1]).toMatchObject(ENGINE_HINT)

    await ui.unmount()
  })

  test('asks the model for the checklist when the enable button is pressed', async ($, on) => {
    const { clock, submitted, toasts } = statusWorld(on, configOf('statusline'), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    await ui.press({ key: 'enable' })

    expect(submitted).toEqual(['deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.'])
    expect(toasts).toEqual(['체크리스트를 켜 달라고 보냈어요'])

    await ui.unmount()
  })

  test('with nothing naming the status line the engine keeps its own hint', async ($, on) => {
    worldOf(on, {}).below = ENGINE_OWN
    pinsNothing(on)

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toBe('(the engine drew its own)')

    await ui.unmount()
  })

  test('clears the pinned line once and never draws a status text', async ($, on) => {
    const statuses: (string | undefined)[] = []

    const { clock } = worldOf(on, filesOf(statusState()))
    on('ui.status', ($, e) => {
      statuses.push(e.text)

      return { value: undefined }
    })

    await $.session.start(SESSION)
    await clock.advance(5000)
    await $.command.run(open)

    expect(statuses).toEqual([undefined])
  })
})

describe('the control buttons', () => {
  type DrawnControl = { props: Record<string, unknown>; children: unknown[] }

  /** The controls a drawn tree holds, by the key a press names. */
  const controlsOf = (drawn: unknown): Map<string, DrawnControl> =>
    new Map(
      buttonsOf(drawn)
        .filter(one => typeof one.props.key === 'string')
        .map(one => [one.props.key as string, one]),
    )

  /** One control's face: the glyph it draws on its block, its colors and weight. */
  const expectFace = (
    control: DrawnControl | undefined,
    label: string,
    glyph: string,
    background: string,
    color: string,
  ): void => {
    expect(control?.props.label).toBe(label)
    expect(control?.props.plain).toBe(true)

    const face = elementOf(control?.children[0])

    expect(face.type).toBe('Text')
    expect(face.children).toEqual([` ${glyph} `])
    expect(face.props).toMatchObject({ backgroundColor: background, color, bold: true })
  }

  test('draws the actions in the accent and the fold in quiet grey, naming each by its label', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const controls = controlsOf(await ui.drawn())

    expectFace(controls.get('open'), '열기', '⧉', 'claude', 'inverseText')
    expectFace(controls.get('collapse'), '접기', '−', 'subtle', 'text')

    await ui.press({ key: 'collapse' })
    await ui.unmount()

    const folded = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const foldedControls = controlsOf(await folded.drawn())

    expectFace(foldedControls.get('open'), '열기', '⧉', 'claude', 'inverseText')
    expectFace(foldedControls.get('expand'), '펼치기', '+', 'subtle', 'text')

    await folded.unmount()
  })

  test('stands the enable button on the open one where no state file is there', async ($, on) => {
    const { clock } = worldOf(on, configOf('band'), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const controls = controlsOf(await ui.drawn())

    expectFace(controls.get('enable'), '켜기', '⏵', 'claude', 'inverseText')
    expectFace(controls.get('collapse'), '접기', '−', 'subtle', 'text')

    await ui.unmount()
  })

  test('leaves the band line the width the two three-cell controls do not take', async ($, on) => {
    const long = stateOf({}, { title: '아주 긴 제목이 여기에 들어 있다 '.repeat(12) })
    const { clock } = worldOf(on, filesOf(long), START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })
    const row = faceOf(rowsOf(await ui.drawn())[0])

    // 본문 100칸에서 3칸짜리 버튼 두 개와 그 앞 여백 한 칸씩을 뺀 92칸이 줄의 몫이다.
    // 이 폭에서는 예상·다음·나이가 빠지고, 남는 조각이 79칸을 채운다.
    expect(cellWidth(row.replace(/\s+⧉\s+−\s*$/, '').trimEnd())).toBe(79)
    expect(cellWidth(row)).toBeLessThanOrEqual(100)

    await ui.unmount()
  })
})

describe('the session the mod watches', () => {
  test('names the tool in flight, then the one that just ran', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    // 도구 하나가 아직 도는 동안. 아래에 답이 없으면 이 호출은 끝나지 않는다.
    let release = (): void => {}
    const held = new Promise<{ result: unknown }>(resolve => {
      release = () => resolve({ result: { stdout: '', stderr: '', interrupted: false } })
    })

    on('tool.call', () => held)

    await startsRunning($, clock)

    const call = $.tool.call({ tool: 'Bash', command: 'sleep 1' })

    await clock.settle()

    const working = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await working.drawn())).toContain('Bash 실행 중')

    await working.unmount()

    release()
    await call
    await clock.advance(12000)

    const after = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await after.drawn())).toContain('Bash 12초 전')

    await after.unmount()
  })

  test("leaves a subagent's own calls to the loop it runs in", async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    on('tool.call', () => ({ result: {} }))

    await startsRunning($, clock)

    await $.tool.call({ tool: 'Read', file_path: '/work/a.md', agentId: 'agent-1' })

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).not.toContain('⚙')

    await ui.unmount()
  })

  test("counts the compactions it watched over the state file's own count", async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)
    await $.session.compact(COMPACTING)
    await $.session.compact(COMPACTING)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    // 상태 파일은 1 이라고 적고 있지만, 이 세션이 본 것은 2 다.
    expect(textOf(await ui.drawn())).toContain('압축 2')

    await ui.unmount()
  })

  test('goes on watching when a recording throws', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)
    let broken = false

    // 지켜본 값을 읽지 못하는 세션: 다음 한 번의 적기가 값이 아닌 것에 손을 대고 넘어진다.
    on('state.get', { plugin: PLUGIN, key: 'hud' }, async ($, e, next) => {
      const answer = await next(e)

      if (!broken) {
        return answer
      }

      broken = false

      return { ...answer, value: null }
    })
    on('tool.call', () => ({ result: {} }))

    await startsRunning($, clock)
    await $.tool.call({ tool: 'Read', file_path: '/work/a.md' })
    await clock.advance(12000)

    broken = true

    // 넘어진 적기 하나가 훅을 끝내지 않는다: 엔진이 준 답이 그대로 나오고,
    await expect($.tool.call({ tool: 'Bash', command: 'sleep 1' })).resolves.toEqual({ result: {} })

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    // 지켜보던 도구를 본 시각은 방금으로 남는다(넘어진 적기가 그것을 되돌리지 않는다).
    expect(textOf(await ui.drawn())).toContain('Read 0초 전')

    await ui.unmount()
  })

  test('carries the call through when the clock cannot be read', async ($, on) => {
    let broken = false

    // 시계를 한 번 읽지 못하는 세션: 다음 한 번의 읽기가 넘어진다. 이 훅은 mock.clock 의
    // 답 위에 서야 하므로 세계보다 먼저 등록한다(나중에 등록하면 그 아래라 닿지 않는다).
    on('clock.now', {}, ($, e, next) => {
      if (!broken) {
        return next(e)
      }

      broken = false

      throw new Error('no clock')
    })

    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    on('tool.call', () => ({ result: {} }))

    await startsRunning($, clock)
    await $.tool.call({ tool: 'Read', file_path: '/work/a.md' })
    await clock.advance(12000)

    broken = true

    // 넘어진 시계 하나가 호출을 막지 않는다: 엔진이 준 답이 그대로 나오고,
    await expect($.tool.call({ tool: 'Bash', command: 'sleep 1' })).resolves.toEqual({ result: {} })
    await clock.advance(12000)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    // 훅도 끝까지 돈다: 넘어진 적기가 건너뛰어 실행 중 셈이 서지 않아도, 마지막 호출을 본
    // 시각은 이 호출의 끝으로 다시 맞춰진다(훅이 통째로 건너뛰어지면 24초 전에 멈춘다).
    expect(textOf(await ui.drawn())).toContain('Read 12초 전')

    await ui.unmount()
  })

  test("leaves a subagent's own turn end to the loop it runs in", async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    // 하위 에이전트의 턴도 이 훅에 닿는다. 끝난 것은 그 루프의 턴이지 이 세션의 턴이 아니다.
    await $.turn.complete({ ...TURN_END, agentId: 'agent-1' })

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain('작업 중 4분째')

    await ui.unmount()
  })

  test('counts a call out again when the engine refuses it', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    on('tool.call', () => {
      throw new Error('refused')
    })

    await startsRunning($, clock)

    await expect($.tool.call({ tool: 'Bash', command: 'sleep 1' })).rejects.toThrow()
    await clock.advance(12000)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    // 거절당한 호출이 「실행 중」으로 남으면 줄이 영영 그렇게 말한다.
    expect(textOf(await ui.drawn())).toContain('Bash 12초 전')

    await ui.unmount()
  })

  test('leaves no call running once the turn ends', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    // 끝나지 않은 호출 하나를 남긴 채 턴이 끝나는 경우: 중단된 턴이 그런 모양이다.
    let release = (): void => {}
    const held = new Promise<{ result: unknown }>(resolve => {
      release = () => resolve({ result: {} })
    })

    on('tool.call', () => held)

    await startsRunning($, clock)

    const call = $.tool.call({ tool: 'Bash', command: 'sleep 1' })

    await clock.settle()
    await $.turn.complete(TURN_END)
    await clock.advance(12000)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain('Bash 12초 전')

    await ui.unmount()

    release()
    await call
  })

  test('leaves no call running when the next turn begins', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    on('tool.call', () => new Promise<{ result: unknown }>(() => {}))

    await startsRunning($, clock)
    void $.tool.call({ tool: 'Bash', command: 'sleep 1' })

    await clock.settle()
    await $.turn.start({ ...TURN, turnId: 'turn-2' })

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).not.toContain('실행 중')

    await ui.unmount()
  })

  test('keeps the session state when the row has room for nothing else', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({
      ...MOUNT_HINT,
      surface: 'terminal',
      viewport: { columns: 60, rows: 24 },
    })
    const row = textOf(rowsOf(await ui.drawn())[0])

    expect(row).toContain('작업 중 4분째')
    expect(row).toContain('✓ 3/6')
    expect(row).not.toContain('남음 2')
    expect(row).not.toContain('⇊')

    await ui.unmount()
  })
})

describe('the status line command', () => {
  test('folds and unfolds from the buttons beside it, as the command does', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    const long = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const open = textOf(await long.drawn())

    expect(open).toContain(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)
    expect(open).not.toContain('펼치기')

    await long.press({ key: 'collapse' })
    await long.unmount()

    const folded = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const shut = textOf(await folded.drawn())

    expect(shut).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)} ${OPENING}${EXPANDING}`)
    expect(shut).not.toContain('접기')

    await folded.press({ key: 'expand' })
    await folded.unmount()

    const opened = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await opened.drawn())).toContain('남음 2')
    // 버튼이 바꾸는 것은 /deadhd-statusline 이 토글하는 것과 같은 접힘 상태다.
    expect((await $.command.run(statusRun)).text).toBe('상태줄을 접었어요')

    await opened.unmount()
  })

  test('folds and opens the line, answering each time', async ($, on) => {
    const { clock } = statusWorld(on, filesOf(statusState()), ENGINE_HINT, START)

    await startsRunning($, clock)

    expect((await $.command.run(statusRun)).text).toBe('상태줄을 접었어요')

    const folded = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const drawn = textOf(await folded.drawn())

    expect(drawn).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)
    expect(drawn).not.toContain('남음 2')
    // The engine's own hint stays under the line whether or not it is folded.
    expect(drawn).toContain('? for shortcuts')

    await folded.unmount()

    expect((await $.command.run(statusRun)).text).toBe('상태줄을 펼쳤어요')
  })

  test('opens again when a step gets stuck while it is folded', async ($, on) => {
    const files = filesOf(statusState())

    const { clock } = statusWorld(on, files, ENGINE_HINT, START)

    await startsRunning($, clock)
    await $.command.run(statusRun)

    const folded = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await folded.drawn())).toContain(`${STATUS_MARK}${GAP}${chip(RUNNING)}`)

    await folded.unmount()

    files[STATE_PATH] = JSON.stringify(
      statusState({}, { counts: { ...SAMPLE.summary.counts, blocked: 2 } }),
    )

    await clock.advance(5000)

    const after = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await after.drawn())).toContain('막힘 2')

    await after.unmount()
  })

  test('is declared while the status line draws', async ($, on) => {
    const { registered } = statusWorld(on, filesOf(statusState()))

    await $.session.start(SESSION)

    expect(registered).toEqual(['deadhd-band', 'deadhd-statusline', 'deadhd-open'])
  })

  test('tells the person to switch views when the view is not the status line', async ($, on) => {
    worldOf(on, filesOf())

    await $.session.start(SESSION)

    expect((await $.command.run(statusRun)).text).toBe(
      '지금은 상태줄 모드가 아니에요. /deadhd setup 에서 상태줄을 고르면 보여요.',
    )
  })
})

describe('the view', () => {
  test('resolves the state file first, then the config, then html', () => {
    expect(resolveView('statusline', 'band')).toBe('statusline')
    expect(resolveView(null, 'statusline')).toBe('statusline')
    expect(resolveView(null, null)).toBe('html')
    expect(resolveView('html', 'band')).toBe('html')
    expect(resolveView('paper', 'band')).toBe('band')
  })

  test('draws nothing for a session with no view anywhere', async ($, on) => {
    worldOf(on, filesOf(stateOf({ view: undefined }))).below = ENGINE_OWN
    pinsNothing(on)

    await $.session.start(SESSION)

    const band = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await band.drawn())).toBe('(the engine drew its own)')

    await band.unmount()
  })

  test('takes the config file when the state file names no view', async ($, on) => {
    worldOf(on, {
      ...filesOf(stateOf({ view: undefined })),
      [CONFIG_PATH]: JSON.stringify({ view: 'band' }),
    })

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain(STATUS_MARK)

    await ui.unmount()
  })

  test('lets the state file beat the config file', async ($, on) => {
    statusWorld(on, {
      ...filesOf(statusState()),
      [CONFIG_PATH]: JSON.stringify({ view: 'band' }),
    })

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toContain(STATUS_MARK)

    await ui.unmount()
  })

  test('draws nothing in the html view', async ($, on) => {
    worldOf(on, filesOf(stateOf({ view: 'html' }))).below = ENGINE_OWN
    pinsNothing(on)

    await $.session.start(SESSION)

    const band = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await band.drawn())).toBe('(the engine drew its own)')

    await band.unmount()

    const hint = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await hint.drawn())).toBe('(the engine drew its own)')

    await hint.unmount()
  })

  test('follows a change of view without a restart', async ($, on) => {
    const files = filesOf()

    const { clock } = statusWorld(on, files)

    await $.session.start(SESSION)

    const band = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await band.drawn())).toContain(STATUS_MARK)

    await band.unmount()

    files[STATE_PATH] = JSON.stringify(statusState())

    await clock.advance(5000)

    const hint = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await hint.drawn())).toContain(STATUS_MARK)

    await hint.unmount()
  })
})

describe('the HUD setting', () => {
  test('reads off as off, and an unset or unknown value as on', () => {
    expect(resolveHud('off')).toBe(false)
    expect(resolveHud('on')).toBe(true)
    expect(resolveHud(undefined)).toBe(true)
    expect(resolveHud(null)).toBe(true)
    expect(resolveHud('maybe')).toBe(true)
  })

  test('draws the HUD over the checklist while the config leaves hud unset', async ($, on) => {
    const { clock } = statusWorld(
      on,
      { ...filesOf(statusState()), [CONFIG_PATH]: JSON.stringify({ view: 'statusline' }) },
      ENGINE_HINT,
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(rowsOf(await ui.drawn())[0])).toBe(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)

    await ui.unmount()
  })

  test('draws no band before the checklist when the config turns the HUD off', async ($, on) => {
    const world = worldOf(on, configOf('band', { hud: 'off' }), START)

    world.below = ENGINE_OWN

    await startsRunning($, world.clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toBe('(the engine drew its own)')

    await ui.unmount()
  })

  test('draws no status line before the checklist when the config turns the HUD off', async ($, on) => {
    statusWorld(on, configOf('statusline', { hud: 'off' }), ENGINE_OWN, START)

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toBe('(the engine drew its own)')

    await ui.unmount()
  })

  test('draws the checklist alone when the config turns the HUD off', async ($, on) => {
    const { clock } = statusWorld(
      on,
      { ...filesOf(statusState()), [CONFIG_PATH]: JSON.stringify({ hud: 'off' }) },
      ENGINE_HINT,
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    // 상태 파일이 그대로이므로 체크리스트 줄은 서고, mod 가 지켜본 조각만 빠진다.
    expect(textOf(rowsOf(await ui.drawn())[0])).toBe(`${LONG_ROW} ${OPENING}${COLLAPSING}`)

    await ui.unmount()
  })

  test('draws the band from the state file alone when the config turns the HUD off', async ($, on) => {
    const { clock } = worldOf(on, { ...filesOf(), [CONFIG_PATH]: JSON.stringify({ hud: 'off' }) }, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(rowsOf(await ui.drawn())[0])).toBe(
      `${STATUS_MARK} · ▓▓▓░░░ 3/6` +
        `${GAP}${chip('▶ 실제 화면 확인 4분째')}` +
        `${GAP}${chip('◷ 예상 16:20')}` +
        `${GAP}${chip('↻ 2분 전')}` +
        `${GAP}${chip('✕ 막힘 1')}` +
        `${GAP}${chip('☐ 남음 2')} ${OPENING}${COLLAPSING}`,
    )

    await ui.unmount()
  })

  test('stops drawing the HUD on the next refresh when the config turns it off', async ($, on) => {
    const files: Record<string, string> = { ...configOf('band') }

    const world = worldOf(on, files, START)

    world.below = ENGINE_OWN

    await startsRunning($, world.clock)

    const before = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await before.drawn())).toContain('작업 중 4분째')

    await before.unmount()

    files[CONFIG_PATH] = JSON.stringify({ view: 'band', hud: 'off' })

    await world.clock.advance(5000)

    const after = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await after.drawn())).toBe('(the engine drew its own)')

    await after.unmount()
  })
})

describe('the divider setting', () => {
  /** The config that names the status line, with any other key a test sets. */
  const statusConfig = (extra: Record<string, string> = {}): Record<string, string> => ({
    ...filesOf(statusState()),
    [CONFIG_PATH]: JSON.stringify({ view: 'statusline', ...extra }),
  })

  test('reads on as on, and an unset or unknown value as off', () => {
    expect(resolveDivider('on')).toBe(true)
    expect(resolveDivider('off')).toBe(false)
    expect(resolveDivider(undefined)).toBe(false)
    expect(resolveDivider(null)).toBe(false)
    expect(resolveDivider('maybe')).toBe(false)
  })

  test('draws no rule while the config leaves divider unset', async ($, on) => {
    const { clock } = statusWorld(on, statusConfig(), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())

    expect(rows).toHaveLength(2)
    expect(textOf(rows[0])).toBe(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)

    await ui.unmount()
  })

  test('draws the rule as the first row, filled to the hint slot', async ($, on) => {
    const { clock } = statusWorld(on, statusConfig({ divider: 'on' }), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({
      ...MOUNT_HINT,
      surface: 'terminal',
      viewport: { columns: 120, rows: 24 },
    })
    const rows = rowsOf(await ui.drawn())
    const rule = textOf(rows[0])

    expect(rows).toHaveLength(3)
    expect(rule.startsWith('── 진행 ')).toBe(true)
    // 120칸에서 들여쓰기 4칸을 뺀 만큼을 채운다.
    expect(cellWidth(rule)).toBe(116)

    const painted = await paintedOf(ui)

    expect(painted.find(one => one.text.startsWith('── 진행'))?.color).toBe('subtle')

    await ui.unmount()
  })

  test('keeps the long row and the engine hint under the rule', async ($, on) => {
    const { clock } = statusWorld(on, statusConfig({ divider: 'on' }), ENGINE_HINT, START)

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())

    expect(textOf(rows[1])).toBe(`${LONG_ROW_RUNNING} ${OPENING}${COLLAPSING}`)
    expect(textOf(rows[2])).toBe('? for shortcuts')

    await ui.unmount()
  })

  test('writes the rule in English when the state says en', async ($, on) => {
    const { clock } = statusWorld(
      on,
      {
        ...filesOf(statusState({}, { lang: 'en' })),
        [CONFIG_PATH]: JSON.stringify({ view: 'statusline', divider: 'on' }),
      },
      ENGINE_HINT,
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(rowsOf(await ui.drawn())[0])).toMatch(/^── progress ─+$/)

    await ui.unmount()
  })

  test('keeps the rule above the folded row', async ($, on) => {
    const { clock } = statusWorld(on, statusConfig({ divider: 'on' }), ENGINE_HINT, START)

    await startsRunning($, clock)
    await $.command.run(statusRun)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })
    const rows = rowsOf(await ui.drawn())

    expect(textOf(rows[0]).startsWith('── 진행 ')).toBe(true)
    expect(textOf(rows[1])).toBe(`${STATUS_MARK}${GAP}${chip(RUNNING)} ${OPENING}${EXPANDING}`)

    await ui.unmount()
  })

  test('draws no rule in the band', async ($, on) => {
    const { clock } = worldOf(
      on,
      { ...filesOf(), [CONFIG_PATH]: JSON.stringify({ view: 'band', divider: 'on' }) },
      START,
    )

    await startsRunning($, clock)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).not.toContain('── 진행')
    expect(textOf(rowsOf(await ui.drawn())[0])).toContain(STATUS_MARK)

    await ui.unmount()
  })

  test('draws nothing in the html view', async ($, on) => {
    worldOf(on, {
      ...filesOf(stateOf({ view: 'html' })),
      [CONFIG_PATH]: JSON.stringify({ divider: 'on' }),
    }).below = ENGINE_OWN
    pinsNothing(on)

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(await ui.drawn())).toBe('(the engine drew its own)')

    await ui.unmount()
  })

  test('draws the rule on the next refresh when the config turns it on', async ($, on) => {
    const files = statusConfig()

    const { clock } = statusWorld(on, files, ENGINE_HINT, START)

    await startsRunning($, clock)

    const before = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(rowsOf(await before.drawn())).toHaveLength(2)

    await before.unmount()

    files[CONFIG_PATH] = JSON.stringify({ view: 'statusline', divider: 'on' })

    await clock.advance(5000)

    const after = await $.ui.mount({ ...MOUNT_HINT, surface: 'terminal' })

    expect(textOf(rowsOf(await after.drawn())[0]).startsWith('── 진행 ')).toBe(true)

    await after.unmount()
  })
})

describe('formatLine', () => {
  test('draws the long row in order', () => {
    expect(formatLine(STATE, NOW, 240)).toBe(LONG_ROW)
  })

  test('leaves out the pieces the session does not have', () => {
    const bare = normalize({
      status: 'working',
      summary: { title: '작은 판', lang: 'ko', total: 1, counts: { done: 1 } },
    })

    expect(formatLine(bare, NOW, 240)).toBe(`${STATUS_MARK} ✓ 1/1 ▓▓▓▓▓▓ · 작은 판`)
  })

  test('draws the mark against the count, no separator between them', () => {
    const row = formatLine(STATE, NOW, 240)

    expect(row.startsWith(MARK_COUNT)).toBe(true)
    expect(row).not.toContain(`${STATUS_MARK} ·`)
    // The bar's own cells go without the mark going with them: the mark is the
    // count's first piece, not a field the row can drop.
    expect(formatLine({ ...STATE!, key: null, title: '' }, NOW, 4)).toBe(MARK_COUNT)
  })

  test('names the next left step after the current one, not before it', () => {
    expect(formatLine(STATE, NOW, 240)).toContain('다음 정리')
  })

  test('draws the calibrated estimate when the summary carries one, else the raw one', () => {
    const raw = normalize(stateOf(), BOARD)
    const calibrated = normalize(stateOf({}, { etaCalibrated: '2026-10-09T16:48:00+09:00' }), BOARD)

    expect(raw?.eta).toBe('2026-10-09T16:20:00+09:00')
    expect(formatLine(raw, NOW, 240)).toContain('예상 16:20')

    // render.py 가 보정값을 실으면 그쪽이 실제 완료 예상이다. 형식은 둘 다 같다.
    expect(calibrated?.eta).toBe('2026-10-09T16:48:00+09:00')
    expect(formatLine(calibrated, NOW, 240)).toContain('예상 16:48')
  })

  test('leaves the estimate out when the summary carries neither', () => {
    const none = normalize(stateOf({}, { eta: null }), BOARD)

    expect(none?.eta).toBeNull()
    expect(formatLine(none, NOW, 240)).not.toContain('◷')
  })

  test('draws from the summary alone when the data file is gone', () => {
    const alone = normalize(stateOf({ data: '' }))

    expect(formatLine(alone, NOW, 240)).toBe(
      `${MARK_COUNT} ▓▓▓░░░ · CAS-1161 콘솔 dev 회귀 3회차` +
        `${GAP}${chip('▶ 실제 화면 확인')}` +
        `${GAP}${chip(PR_PIECE)}` +
        `${GAP}${chip('◷ 예상 16:20')}` +
        `${GAP}${chip('↻ 2분 전')}` +
        `${GAP}${chip('✕ 막힘 1')}` +
        `${GAP}${chip('☐ 남음 2')}` +
        `${GAP}${chip('⇶ 백그라운드 2')}` +
        `${GAP}${chip('⇊ 압축 1')}`,
    )
  })

  test('gives way in the order the pieces can spare it', () => {
    const long = { ...STATE!, title: '아주 긴 제목이 여기에 들어 있다 '.repeat(4) }
    const full = cellWidth(formatLine(long, NOW, 240))

    // One cell short of the whole row: only the title gives way, and only a cell of it.
    const cut = formatLine(long, NOW, full - 1)

    expect(cut).toContain('…')
    expect(cut).toContain('다음 정리')
    expect(cut).toContain('배포 검증')

    // What the mod watched by itself goes before the run's own pieces: the two
    // counts are dropped while the next step and the blocked label stay, and the
    // title takes the cells they leave back.
    const keyed = cellWidth(formatLine({ ...STATE!, title: '' }, NOW, 240))
    const dropped = formatLine(long, NOW, keyed - 20)

    expect(dropped).not.toContain('백그라운드 2')
    expect(dropped).not.toContain('압축 1')
    expect(dropped).toContain('아주…')
    expect(dropped).toContain('다음 정리')
    expect(dropped).toContain('배포 검증')

    // Past those, the next step is the piece that goes, and the last write stays.
    const tighter = formatLine(long, NOW, keyed - 45)

    expect(tighter).not.toContain('›')
    expect(tighter).toContain('예상 16:20')
    expect(tighter).toContain('2분 전')

    // Anywhere between, the row keeps inside the cells it was given.
    expect(cellWidth(formatLine(long, NOW, keyed - 15))).toBeLessThanOrEqual(keyed - 15)
  })

  test('gives the pieces up in the order the row can spare them, down to the count', () => {
    const bare = { ...STATE!, key: null, title: '' }
    // Everything but the mark and the count goes before the bar's own cells do.
    const kept = `${MARK_COUNT} ▓▓▓░░░`
    const bar = MARK_COUNT

    expect(formatLine(bare, NOW, cellWidth(kept))).toBe(kept)
    expect(formatLine(bare, NOW, cellWidth(bar))).toBe(bar)
    // Under the count's own cells the row stops giving way: the mark, the count
    // and a wait the session is in are not the fit's to drop.
    expect(formatLine(bare, NOW, 4)).toBe(bar)
    expect(formatLine({ ...bare, status: 'waiting_permission' }, NOW, 4)).toContain(bar)
  })

  test('gives up the pull request before the count, the title taking the cells it leaves', () => {
    const withPr = `${MARK_COUNT} ▓▓▓░░░ · CAS-1161${GAP}${chip(PR_PIECE)}`

    expect(formatLine(STATE, NOW, cellWidth(withPr))).toBe(withPr)

    // A cell short of that row the pull request is the piece that goes, and the
    // title, which gave its body away first, takes the cells it leaves: the
    // count stays and the title's own words are back beside it.
    const freed = formatLine(STATE, NOW, cellWidth(withPr) - 1)

    expect(freed).not.toContain(chip(PR_PIECE))
    expect(freed).toContain('✓ 3/6')
    expect(freed).toContain('CAS-1161 콘솔 dev 회귀…')
    expect(cellWidth(freed)).toBeLessThanOrEqual(cellWidth(withPr) - 1)
  })

  test('draws the words in English for a state file that says en', () => {
    const english = formatLine(normalize(stateOf({}, { lang: 'en' }), BOARD), NOW, 240)

    expect(english).toContain('실제 화면 확인 4m in')
    expect(english).toContain('next 정리')
    expect(english).toContain('ETA 16:20')
    expect(english).toContain('2m ago')
    expect(english).toContain('blocked 1: 배포 검증')
    expect(english).toContain('left 2')
    expect(english).toContain('background 2')
    expect(english).toContain('compacted 1')
  })

  test('warns, then stops, as the last write falls behind', () => {
    const written = (minutes: number): typeof SAMPLE =>
      stateOf({}, { dataAt: new Date(NOW - minutes * 60000).toISOString() })

    expect(formatLine(normalize(written(10), BOARD), NOW, 240)).toContain('10분 전')
    expect(formatLine(normalize(written(11), BOARD), NOW, 240)).toContain('11분 전')
    expect(formatLine(normalize(written(30), BOARD), NOW, 240)).toContain('30분 전')
    expect(formatLine(normalize(written(31), BOARD), NOW, 240)).toContain('낡음 31분 전')
  })

  test('counts from the data write, not the state write the hooks keep fresh', () => {
    const stalled = stateOf(
      { updatedAt: new Date(NOW).toISOString() },
      { dataAt: new Date(NOW - 31 * 60000).toISOString() },
    )

    expect(formatLine(normalize(stalled, BOARD), NOW, 240)).toContain('낡음 31분 전')
  })

  test('falls back to the state write for a state file with no data write', () => {
    const older = stateOf({ updatedAt: new Date(NOW - 31 * 60000).toISOString() }, { dataAt: undefined })

    expect(formatLine(normalize(older, BOARD), NOW, 240)).toContain('낡음 31분 전')
  })

  test('draws the session HUD with no state file at all', () => {
    const watched = {
      ...EMPTY_HUD,
      startedAt: '2026-10-09T15:34:53+09:00',
      turnAt: '2026-10-09T15:34:53+09:00',
    }

    expect(formatLine(null, NOW, 240, watched)).toBe(`${STATUS_MARK}${GAP}${chip('● 작업 중 4분째')}`)
    // 관측한 것도 상태 파일도 없으면 표지만 남는다.
    expect(formatLine(null, NOW, 240)).toBe(STATUS_MARK)
  })

  test('draws the compactions it watched with no state file at all', () => {
    const watched = { ...EMPTY_HUD, compactions: 2 }

    expect(formatLine(null, NOW, 240, watched)).toBe(`${STATUS_MARK}${GAP}${chip('⇊ 압축 2')}`)
    // 밴드는 압축을 그리지 않는다: 상태 파일이 있는 세션과 같은 줄이어야 한다.
    expect(line(bandLine(null, NOW, 240, watched))).toBe(STATUS_MARK)
  })

  test('draws the key a title opens with once, not beside a copy of it', () => {
    const row = formatLine(STATE, NOW, 240)

    expect(row).toContain('CAS-1161 콘솔 dev 회귀 3회차')
    expect(row).not.toContain('CAS-1161 CAS-1161')
    // The key an opening title repeats is still the run's own piece, cut and
    // colored as the key; the title's words after it are the title.
    expect(pieceIn(statusLine(STATE, NOW, 240), 'CAS-1161')?.tone).toBe('permission')
    expect(pieceIn(statusLine(STATE, NOW, 240), '콘솔 dev 회귀 3회차')?.tone).toBe('text')
  })

  test('keeps the key beside a title that does not open with it', () => {
    const other = normalize(stateOf({}, { title: '다른 제목' }), BOARD)
    const row = formatLine(other, NOW, 240)

    expect(row).toContain('CAS-1161 다른 제목')
    expect(row).not.toContain('CAS-1161 CAS-1161')
  })

  test('reads a key only where a word ends, not inside a longer one', () => {
    const longer = normalize(stateOf({}, { title: 'CAS-11610 회귀' }), BOARD)

    expect(formatLine(longer, NOW, 240)).toContain('CAS-1161 CAS-11610 회귀')
  })

  test('draws the whole line in 60 and 40 cells', () => {
    for (const maxCols of [60, 40]) {
      expect(cellWidth(formatLine(STATE, NOW, maxCols))).toBeLessThanOrEqual(maxCols)
    }
  })

  test('draws the title again in the cells the fields before it left', () => {
    // A row far too long for its cells: the title gives its body away at once,
    // and takes back the cells the pieces the mod watched drop leave behind.
    const long = normalize(stateOf({}, { title: '아주 긴 제목이 여기에 들어 있다 '.repeat(12) }), BOARD)
    const keyed = cellWidth(formatLine({ ...long, title: '' }, NOW, 240))
    const row = formatLine(long, NOW, keyed - 20)

    expect(row).toContain('아주')
    expect(row).toContain('…')
    expect(row).toContain('남음 2')
    expect(cellWidth(row)).toBeLessThanOrEqual(keyed - 20)
  })
})

describe('the live clock', () => {
  test('repaints the status line as the minutes move', async ($, on) => {
    const { clock, invalidates } = statusWorld(on, filesOf(statusState()))

    await $.session.start(SESSION)

    const after = invalidates.length

    await clock.advance(5000)

    expect(invalidates.length).toBe(after)

    await clock.advance(60000)

    expect(invalidates.length).toBeGreaterThan(after)
  })

  test('repaints the band as the minutes move', async ($, on) => {
    const { clock, invalidates } = worldOf(on, filesOf())

    await $.session.start(SESSION)

    const after = invalidates.length

    await clock.advance(5000)

    expect(invalidates.length).toBe(after)

    await clock.advance(60000)

    expect(invalidates.length).toBeGreaterThan(after)
  })
})

describe('the open button and command', () => {
  test('renders the page, then opens it, and toasts the answer', async ($, on) => {
    const { toasts, runs } = worldOf(on, filesOf())

    await $.session.start(SESSION)

    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'open' })
    await ui.unmount()

    expect(runs).toHaveLength(2)
    expect(runs[0]?.slice(0, 1)).toEqual(['python3'])
    expect(runs[0]?.[1]?.endsWith('/render.py')).toBe(true)
    expect(runs[0]?.slice(2)).toEqual(['--page', '--session', SESSION_ID, DATA_PATH, OUT_PATH])
    expect(runs[1]?.[0]).toBe('bash')
    expect(runs[1]?.[1]?.endsWith('/open.sh')).toBe(true)
    expect(runs[1]?.[2]).toBe(OUT_PATH)
    expect(toasts).toEqual(['HTML 페이지를 열었어요'])
  })

  test('answers the same sentence as a command', async ($, on) => {
    const { toasts, runs } = worldOf(on, filesOf())

    await $.session.start(SESSION)

    const answered = await $.command.run(open)
    const ui = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    await ui.press({ key: 'open' })
    await ui.unmount()

    expect(answered.text).toBe('HTML 페이지를 열었어요')
    expect(toasts).toEqual([answered.text])
    expect(runs).toHaveLength(4)
  })

  test('says there is no page yet when the state names none', async ($, on) => {
    const { runs } = worldOf(on, filesOf(stateOf({ out: '' })))
    pinsNothing(on)

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('아직 HTML 페이지가 없어요')
    expect(runs).toEqual([])
  })

  test('says there is no page yet when the state names no data file', async ($, on) => {
    const { runs } = worldOf(on, filesOf(stateOf({ data: '' })))
    pinsNothing(on)

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('아직 HTML 페이지가 없어요')
    expect(runs).toEqual([])
  })

  test('reports the exit code and the first line when the render fails', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.renderer.exitCode = 1
    world.renderer.stderr = 'render.py: 데이터를 읽지 못했다\nstack'

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe(
      'HTML 페이지를 열지 못했어요: exit 1: render.py: 데이터를 읽지 못했다',
    )
    expect(world.runs).toHaveLength(1)
  })

  test('reports the exit code and the first line of what the opener wrote', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.exitCode = 2
    world.opener.stderr = 'no such file: /tmp/x.html\nstack'

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe(
      'HTML 페이지를 열지 못했어요: exit 2: no such file: /tmp/x.html',
    )
    expect(world.runs).toHaveLength(2)
  })

  test('gives the fallback path when the opener fails with the page written', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.exitCode = 3
    world.opener.stdout = 'fallback: claude-artifact /tmp/deadhd-x.html\n'

    await $.session.start(SESSION)

    const text = (await $.command.run(open)).text

    expect(text).toContain('/tmp/deadhd-x.html')
    expect(text).not.toContain('exit 3')
  })

  test('keeps the exit code when the opener fails with no fallback line', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.exitCode = 1

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('HTML 페이지를 열지 못했어요: exit 1')
  })

  test('says the page opened with a browser and leaves the sentence alone', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.stdout = 'opened: browser /tmp/x.html'

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('HTML 페이지를 열었어요')
  })

  test('says the page opened with an Orca tab and leaves the sentence alone', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.stdout = 'opened: orca-tab /tmp/x.html\nurl: http://127.0.0.1:47320/x.html\n'

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('HTML 페이지를 열었어요')
  })

  test('gives the path when the opener leaves the page to the desktop app', async ($, on) => {
    const world = worldOf(on, filesOf())
    pinsNothing(on)

    world.opener.stdout = `opened: desktop ${OUT_PATH}`

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe(
      `Claude 데스크톱 앱에서 이 경로를 눌러 주세요: ${OUT_PATH}`,
    )
  })

  test('runs the opener while the status line draws', async ($, on) => {
    const { runs } = worldOf(on, filesOf(statusState()))
    pinsNothing(on)

    await $.session.start(SESSION)

    expect((await $.command.run(open)).text).toBe('HTML 페이지를 열었어요')
    expect(runs).toHaveLength(2)
  })

  test('reaches the skill folder when the plugin root is the skill', async ($, on) => {
    const { runs, stats } = worldOf(on, filesOf(), NOW, true)
    pinsNothing(on)

    await $.session.start(SESSION)

    await $.command.run(open)

    // 스킬 폴더가 곧 플러그인 루트다. 탐침한 render.py 가 그대로 실행된다.
    expect(stats[0]?.endsWith('/render.py')).toBe(true)
    expect(runs[0]?.[1]).toBe(stats[0])
  })

  test('falls back to the skill under the plugin root', async ($, on) => {
    const { runs, stats } = worldOf(on, filesOf())
    pinsNothing(on)

    await $.session.start(SESSION)

    await $.command.run(open)

    // 루트에 render.py 가 없으면 플러그인 루트 아래 skills/deadhd 로 내려간다.
    expect(runs[0]?.[1]).toBe((stats[0] ?? '').replace(/\/render\.py$/, '/skills/deadhd/render.py'))
  })
})

describe('the command', () => {
  test('folds and opens the band, answering each time', async ($, on) => {
    worldOf(on, filesOf())

    await $.session.start(SESSION)

    const folded = await $.command.run(run)

    expect(folded.text).toBe('밴드를 접었어요')

    const band = await $.ui.mount({ ...MOUNT, surface: 'terminal' })

    expect(textOf(await band.drawn())).toContain('펼치기')

    await band.unmount()

    const opened = await $.command.run(run)

    expect(opened.text).toBe('밴드를 펼쳤어요')
  })

  test('is declared while the band draws', async ($, on) => {
    const { registered } = worldOf(on, filesOf())

    await $.session.start(SESSION)

    expect(registered).toEqual(['deadhd-band', 'deadhd-statusline', 'deadhd-open'])
  })

  test('tells the person to switch views when the view is not the band', async ($, on) => {
    worldOf(on, filesOf(statusState()))

    await $.session.start(SESSION)

    expect((await $.command.run(run)).text).toBe(
      '지금은 밴드 모드가 아니에요. /deadhd setup 에서 밴드를 고르면 보여요.',
    )
  })
})

describe('cellWidth', () => {
  test('counts a cell a code point, two for a wide one', () => {
    expect(cellWidth('abc')).toBe(3)
    expect(cellWidth('한글')).toBe(4)
    expect(cellWidth('é')).toBe(1)
    expect(cellWidth('🙂')).toBe(2)
  })

  test('counts a symbol drawn with emoji presentation as two cells', () => {
    expect(cellWidth('🙂')).toBe(2)
    expect(cellWidth('⌨️')).toBe(2)
  })

  test('counts every symbol the lines draw as one cell', () => {
    const symbols = ['›', '◷', '↻', '⚠', '⊘', '✕', '☐', '⚑', '⇶', '⇊', '❯', '⚙', '⎇']

    for (const glyph of symbols) {
      expect([glyph, cellWidth(glyph)]).toEqual([glyph, 1])
    }

    for (const glyph of ['✓', '▶', '●', '↗', '▓', '░', '◇', '◐', '·']) {
      expect([glyph, cellWidth(glyph)]).toEqual([glyph, 1])
    }
  })

  test('reads a whole row by the same metric', () => {
    expect(cellWidth('✓ 3/6')).toBe(5)
    expect(cellWidth('✕ 막힘 1')).toBe(8)
  })
})

describe('normalize', () => {
  test('folds a shape it does not know to the neutral values', () => {
    expect(normalize({ status: 7, summary: { counts: { done: 'x' }, lang: 'de' } })).toEqual({
      status: 'working',
      lang: 'ko',
      key: null,
      keyHref: null,
      title: '',
      pr: null,
      done: 0,
      now: 0,
      side: 0,
      left: 0,
      blocked: 0,
      total: 0,
      allDone: false,
      current: null,
      next: null,
      stuck: null,
      eta: null,
      updatedAt: null,
      since: null,
      background: 0,
      compactions: 0,
      view: null,
      data: null,
      out: null,
      off: false,
    })
  })

  test('marks a session the skill turned off', () => {
    expect(normalize(stateOf({ offAt: OFF_MARK }))?.off).toBe(true)
    expect(normalize(stateOf({ offAt: '' }))?.off).toBe(false)
    expect(STATE?.off).toBe(false)
  })

  test('is null for what is not a state file at all', () => {
    expect(normalize(null)).toBeNull()
    expect(normalize('[1,2,3]')).toBeNull()
    expect(normalize('a string')).toBeNull()
  })

  test('reads the view, the data path and the page path off the state file', () => {
    expect(STATE?.view).toBe('band')
    expect(STATE?.data).toBe(DATA_PATH)
    expect(STATE?.out).toBe(OUT_PATH)
    expect(normalize(stateOf({ view: 'paper' }))?.view).toBeNull()
  })

  test('reads the running step, the next one and the stuck one out of the data file', () => {
    expect(STATE?.current).toMatchObject({ state: 'now', label: '실제 화면 확인' })
    expect(STATE?.next).toMatchObject({ state: 'left', label: '정리' })
    expect(STATE?.stuck).toMatchObject({ state: 'blocked', label: '배포 검증', sub: '권한 대기' })
    expect(STATE?.background).toBe(2)
    expect(STATE?.compactions).toBe(1)
  })

  test('gives a step without a column the next free one in its lane', () => {
    const board = {
      items: [
        { label: '하나', state: 'done', lane: 0, col: 0 },
        { label: '둘', state: 'now', lane: 0 },
        { label: '셋', state: 'left', lane: 0 },
      ],
    }

    const state = normalize(SAMPLE, board)

    expect(state?.next).toMatchObject({ label: '셋' })
  })

  test('names the blocked step from the summary when the data file is gone', () => {
    const alone = normalize(
      stateOf({}, { counts: { done: 3, now: 0, side: 0, left: 2, blocked: 1 } }),
    )

    expect(alone?.current).toBeNull()
    expect(alone?.stuck).toMatchObject({ state: 'blocked', label: '실제 화면 확인' })
    expect(alone?.next).toBeNull()
  })

  test('survives a data file that is not JSON', () => {
    const broken = normalize(stateOf(), '{not json')

    expect(broken?.current).toMatchObject({ label: '실제 화면 확인' })
    expect(broken?.stuck).toBeNull()
  })
})
