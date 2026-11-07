import { atom, read, update } from 'claude-code'
import type { Elements, EngineInterface, Register, RenderElement, ThemeKey } from 'claude-code'

import type {
  DeadhdHud,
  DeadhdLang,
  DeadhdPr,
  DeadhdState,
  DeadhdStep,
  DeadhdView,
} from '../types'

const DEFAULT_STATE_DIR = '/tmp/deadhd-state'
const REFRESH_MS = 5000

/** PromptHint hands the tree no width, so this is the budget its pieces are cut to. */
const STATUS_COLS = 240
/**
 * Cells the hint line is indented by, the indent on both sides together, inside
 * the surface's own width: `e.viewport.columns` is the whole screen, so the line
 * drawn in the indented slot must have them taken off its budget.
 */
const HINT_INSET = 4
/** Cells the progress bar draws; `done/total` is rounded onto them. */
const BAR_CELLS = 6
const SEP = ' · '
const OPEN_TIMEOUT_MS = 15000

/** The mark both lines open with, so a folded row names no command. */
const STATUS_MARK = '◆'

/** With no state file and no config the session draws in this view, as render.py decides too. */
export const DEFAULT_VIEW: DeadhdView = 'html'

/** The HUD of a mod that has watched nothing yet: what a line with no observation draws from. */
export const EMPTY_HUD: DeadhdHud = {
  startedAt: null,
  turnAt: null,
  endedAt: null,
  tool: null,
  toolAt: null,
  running: 0,
  compactions: 0,
}

const VIEWS: readonly DeadhdView[] = ['html', 'band', 'statusline']

/** The theme keys a piece may name; `plain` leaves the text the person's own color. */
export type Tone =
  | 'plain'
  | Extract<
      ThemeKey,
      | 'claude'
      | 'permission'
      | 'text'
      | 'success'
      | 'subtle'
      | 'planMode'
      | 'warning'
      | 'error'
      | 'suggestion'
      | 'inactive'
      | 'autoAccept'
      | 'merged'
      | 'ide'
      | 'remember'
    >

/**
 * One drawn piece of a line: `text` is what shows, `tone` what colors it, and
 * `href` the address the piece links to when it has one. `background` paints a
 * block behind the piece and `color` stands in for its tone there. `chip` marks
 * a piece of a field drawn with an icon cell.
 */
export type Segment = {
  text: string
  tone: Tone
  bold?: boolean
  href?: string
  background?: ThemeKey
  color?: ThemeKey
  chip?: boolean
}

/** One field of a line: its pieces drawn side by side, with a gap before the next field. */
type Field = { tag: string; parts: Segment[] }

/**
 * The fields drawn with their leading glyph alone on a colored cell. The line's
 * own mark, its progress and its title are drawn plain; every other field a
 * line can carry is one of these.
 */
const CHIP_FIELDS: ReadonlySet<string> = new Set([
  'current',
  'next',
  'eta',
  'etaBand',
  'ago',
  'agoQuiet',
  'stuck',
  'left',
  'leftCount',
  'allDone',
  'pr',
  'blocked',
  'ask',
  'background',
  'compacted',
  'session',
  'tool',
])

const isChip = (tag: string): boolean => CHIP_FIELDS.has(tag)

/** Cells a chip's glyph cell keeps before the glyph, and after it. */
const CHIP_PAD = 1

/** The theme key a cell is painted with: a quiet tone borrows the key its inverse words read on. */
const cellBacking = (tone: Tone): ThemeKey => (tone === 'subtle' ? 'inactive' : tone === 'plain' ? 'text' : tone)

/** The glyph a chip field opens with, a trailing emoji selector included. */
const leadingGlyph = (text: string): string => {
  const points = Array.from(text)
  const glyph = points[0] ?? ''

  return points[1] === String.fromCodePoint(VS16) ? glyph + points[1] : glyph
}

const WORDS: Record<
  DeadhdLang,
  {
    blocked: string
    left: string
    allDone: string
    ask: string
    next: string
    eta: string
    background: string
    compacted: string
    collapse: string
    expand: string
    open: string
    enable: string
    enablePrompt: string
    enableQueuedPrompt: string
    enableSent: string
    enableWaiting: string
    enableQueued: string
    enableFailed: string
    folded: string
    unfolded: string
    statusFolded: string
    statusUnfolded: string
    bandOnly: string
    statusOnly: string
    permission: string
    input: string
    running: string
    stale: string
    toolRunning: string
    progress: string
    opened: string
    noPage: string
    openFailed: string
    desktopPath: string
  }
> = {
  ko: {
    blocked: '막힘',
    left: '남음',
    allDone: '완료',
    ask: '할 일',
    next: '다음',
    eta: '예상',
    background: '백그라운드',
    compacted: '압축',
    collapse: '접기',
    expand: '펼치기',
    open: '열기',
    enable: '켜기',
    enablePrompt: 'deadhd 스킬로 이 세션의 체크리스트를 띄워 줘.',
    enableQueuedPrompt: 'deadhd 스킬로 이 세션의 체크리스트를 띄워 줘. 이 요청은 앞 작업이 도는 동안 켜기 버튼으로 예약됐어. 그 작업이 끝나 남은 일이 없으면 켜지 말고 한 줄로만 알려 줘.',
    enableSent: '체크리스트를 켜 달라고 보냈어요',
    enableWaiting: '지금 작업이 끝나면 체크리스트를 켤게요. 남은 일이 없으면 켜지 않아요',
    enableQueued: '이미 켜 달라고 보냈어요. 지금 작업이 끝나면 실행돼요',
    enableFailed: '체크리스트를 켜 달라고 보내지 못했어요',
    folded: '밴드를 접었어요',
    unfolded: '밴드를 펼쳤어요',
    statusFolded: '상태줄을 접었어요',
    statusUnfolded: '상태줄을 펼쳤어요',
    bandOnly: '지금은 밴드 모드가 아니에요. /deadhd setup 에서 밴드를 고르면 보여요.',
    statusOnly: '지금은 상태줄 모드가 아니에요. /deadhd setup 에서 상태줄을 고르면 보여요.',
    permission: '권한 승인 대기',
    input: '입력 대기',
    running: '작업 중',
    stale: '낡음',
    toolRunning: '실행 중',
    progress: '진행',
    opened: 'HTML 페이지를 열었어요',
    noPage: '아직 HTML 페이지가 없어요',
    openFailed: 'HTML 페이지를 열지 못했어요',
    desktopPath: 'Claude 데스크톱 앱에서 이 경로를 눌러 주세요:',
  },
  en: {
    blocked: 'blocked',
    left: 'left',
    allDone: 'all done',
    ask: 'your move',
    next: 'next',
    eta: 'ETA',
    background: 'background',
    compacted: 'compacted',
    collapse: 'Collapse',
    expand: 'Expand',
    open: 'Open',
    enable: 'Enable',
    enablePrompt: "Show this session's checklist with the deadhd skill.",
    enableQueuedPrompt: "Show this session's checklist with the deadhd skill. This request was queued with the Enable button while the previous work was running. If that work has finished and nothing is left to do, do not turn the checklist on; say so in one line.",
    enableSent: 'Asked Claude to show the checklist.',
    enableWaiting: 'The checklist will start once the current work finishes, unless nothing is left to do.',
    enableQueued: 'Already asked. It runs once the current work finishes.',
    enableFailed: 'Could not ask Claude to show the checklist.',
    folded: 'Band collapsed.',
    unfolded: 'Band expanded.',
    statusFolded: 'Collapsed the status line',
    statusUnfolded: 'Expanded the status line',
    bandOnly: 'The band is not drawn in this view. Choose band with /deadhd setup.',
    statusOnly: 'The status line is not drawn in this view. Choose statusline with /deadhd setup.',
    permission: 'waiting for permission',
    input: 'waiting for input',
    running: 'working',
    stale: 'stale',
    toolRunning: 'running',
    progress: 'progress',
    opened: 'Opened the HTML.',
    noPage: 'No HTML page yet.',
    openFailed: 'Could not open the HTML',
    desktopPath: 'Press this path in the Claude desktop app to open the page:',
  },
}

/** The glyph each control draws, the same in both languages; its label names the action. */
const GLYPHS = {
  enable: '⏵',
  open: '⧉',
  collapse: '−',
  expand: '+',
} as const

type Control = keyof typeof GLYPHS

/** The block a control's glyph sits on: the two actions in the accent, the fold in quiet grey. */
const FACES: Record<Control, { backgroundColor: ThemeKey; color: ThemeKey }> = {
  enable: { backgroundColor: 'claude', color: 'inverseText' },
  open: { backgroundColor: 'claude', color: 'inverseText' },
  collapse: { backgroundColor: 'subtle', color: 'text' },
  expand: { backgroundColor: 'subtle', color: 'text' },
}

const live = atom({ plugin: 'deadhd', key: 'state' } as const, null)
const collapsed = atom({ plugin: 'deadhd', key: 'collapsed' } as const, false)
const shown = atom({ plugin: 'deadhd', key: 'view' } as const, DEFAULT_VIEW)
/** Whether the config asks the mod to draw the HUD it watches; an unset config reads as on. */
const hudOn = atom({ plugin: 'deadhd', key: 'hud-on' } as const, true)
/** Whether the config asks for a rule above the status line; an unset config reads as off. */
const dividerOn = atom({ plugin: 'deadhd', key: 'divider-on' } as const, false)
/** The enable button's mark while its prompt is queued; null when nothing is pending. */
const asked = atom({ plugin: 'deadhd', key: 'enable-asked' } as const, null)

/** What the mod watched of this session by itself, before any state file is there to read. */
const seen = atom({ plugin: 'deadhd', key: 'hud' } as const, EMPTY_HUD)

/**
 * The text each mode last asked a repaint for, so a refresh whose line did not
 * move stays quiet. A hot reload losing it costs one extra repaint.
 */
const painted: Partial<Record<'band' | 'status', string>> = {}

/**
 * The cells each mode's line may take, as the surface last measured them: the
 * band's region without its buttons, the status line's viewport without the
 * button beside it. A refresh cuts the line it compares to the same width; the
 * fixed budget stands in until a drawing has measured one.
 */
const widths: Record<'band' | 'status', number> = { band: STATUS_COLS, status: STATUS_COLS }

/**
 * Code point ranges that take two cells in a terminal's monospace metric:
 * East Asian Wide, plus the emoji blocks a terminal draws with emoji
 * presentation (a symbol below U+1F300 like `✅` or `⏳` is one of these).
 */
const WIDE: readonly (readonly [number, number])[] = [
  [0x1100, 0x115f],
  [0x231a, 0x231b],
  [0x23e9, 0x23f3],
  [0x25fd, 0x25fe],
  [0x2614, 0x2615],
  [0x2648, 0x2653],
  [0x267f, 0x267f],
  [0x2693, 0x2693],
  [0x26a1, 0x26a1],
  [0x26aa, 0x26ab],
  [0x26bd, 0x26be],
  [0x26c4, 0x26c5],
  [0x26ce, 0x26ce],
  [0x26d4, 0x26d4],
  [0x26ea, 0x26ea],
  [0x26f2, 0x26f3],
  [0x26f5, 0x26f5],
  [0x26fa, 0x26fa],
  [0x26fd, 0x26fd],
  [0x2705, 0x2705],
  [0x270a, 0x270b],
  [0x2728, 0x2728],
  [0x274c, 0x274c],
  [0x274e, 0x274e],
  [0x2753, 0x2755],
  [0x2757, 0x2757],
  [0x2795, 0x2797],
  [0x27b0, 0x27b0],
  [0x27bf, 0x27bf],
  [0x2b1b, 0x2b1c],
  [0x2b50, 0x2b50],
  [0x2b55, 0x2b55],
  [0x2e80, 0xa4cf],
  [0xac00, 0xd7a3],
  [0xf900, 0xfaff],
  [0xfe30, 0xfe4f],
  [0xff00, 0xff60],
  [0xffe0, 0xffe6],
  [0x1f300, 0x1faff],
  [0x20000, 0x3fffd],
]

/** Code point ranges that take no cell of their own (combining and zero width). */
const ZERO: readonly (readonly [number, number])[] = [
  [0x0300, 0x036f],
  [0x200b, 0x200f],
  [0xfe00, 0xfe0f],
]

/** The variation selector that asks for a glyph's emoji drawing. */
const VS16 = 0xfe0f

const within = (code: number, ranges: readonly (readonly [number, number])[]): boolean =>
  ranges.some(([low, high]) => code >= low && code <= high)

/**
 * How many terminal cells `text` takes, one code point at a time. A symbol
 * drawn as text (`✓`, `▶`, `↗`, `▓`) is one cell, an emoji-presentation one is
 * two, and a base character followed by U+FE0F is drawn as the emoji it selects.
 */
export function cellWidth(text: string): number {
  const points = Array.from(text, code => code.codePointAt(0) ?? 0)
  let cells = 0

  for (let at = 0; at < points.length; at += 1) {
    const point = points[at] ?? 0

    if (within(point, ZERO)) {
      // The selector itself is no cell; the character it follows gains the one
      // that makes it an emoji.
      const before = points[at - 1]

      if (point === VS16 && before !== undefined && !within(before, WIDE) && !within(before, ZERO)) {
        cells += 1
      }

      continue
    }

    cells += within(point, WIDE) ? 2 : 1
  }

  return cells
}

/** Cells a control takes when drawn: ` glyph ` on its block, the padding included. */
const buttonCols = (glyph: string): number => cellWidth(glyph) + 2

/** The colors a Text draws with: what a piece's tone names, or the block it stands on. */
type Paint = { color?: ThemeKey; backgroundColor?: ThemeKey }

/** The Text props a tone names: the theme key itself, or the text's own color. */
const paint = (tone: Tone): Paint => (tone === 'plain' ? {} : { color: tone })

/** The Text props a piece draws with: its own color, and the block behind it when it has one. */
const look = (part: Segment): Paint => {
  const colors = part.color === undefined ? paint(part.tone) : { color: part.color }

  return part.background === undefined ? colors : { ...colors, backgroundColor: part.background }
}

/** One control: the glyph alone on its block, the label the name it answers to. */
const control = (
  { Button, Text }: Pick<Elements['terminal'], 'Button' | 'Text'>,
  which: Control,
  label: string,
  onPress: () => void,
): RenderElement => (
  <Button key={which} label={label} plain onPress={onPress}>
    <Text {...FACES[which]} bold>{` ${GLYPHS[which]} `}</Text>
  </Button>
)

/**
 * One line's segments as drawn elements: each piece a Text of its own, the icon
 * cell on the block its tone names and the words after it bare. A linked piece
 * keeps its Link. The space before the controls is drawn after the line, so the
 * line takes exactly the cells counted for it.
 */
const lineElements = (
  ui: Pick<Elements['terminal'], 'Text' | 'Link'>,
  parts: readonly Segment[],
  prefix: string,
): RenderElement[] => {
  const { Text, Link } = ui
  const inline = (part: Segment, key: string): RenderElement =>
    part.href === undefined ? (
      <Text key={key} bold={part.bold === true} {...look(part)}>
        {part.text}
      </Text>
    ) : (
      <Link key={key} href={part.href}>
        <Text bold={part.bold === true} {...look(part)}>
          {part.text}
        </Text>
      </Link>
    )
  const nodes: RenderElement[] = parts.map((part, at) => inline(part, `${prefix}-${at}`))

  nodes.push(<Text key={`${prefix}-tail`}> </Text>)

  return nodes
}

const record = (value: unknown): Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}

const count = (value: unknown): number =>
  typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0

const text = (value: unknown, fallback: string): string =>
  typeof value === 'string' ? value : fallback

/** A value the config or a state file may spell as a view; anything else has no reading. */
const asView = (value: unknown): DeadhdView | null =>
  typeof value === 'string' && (VIEWS as readonly string[]).includes(value)
    ? (value as DeadhdView)
    : null

/** The view in force: the state file's own, else the config file's, else the default. */
export function resolveView(stateView: unknown, configView: unknown): DeadhdView {
  return asView(stateView) ?? asView(configView) ?? DEFAULT_VIEW
}

/** A lane or column as the data file may spell it; a non-integer has no reading. */
const asIndex = (value: unknown): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value >= 0 ? Math.floor(value) : null
  }

  if (typeof value === 'string' && /^\d+$/.test(value)) {
    return Number(value)
  }

  return null
}

/** An instant as the HUD keeps it: ISO 8601, the shape `minutesBetween` reads. */
const instant = (now: number): string => new Date(now).toISOString()

/** Whole seconds between an ISO instant and `now`, or null when either does not read as one. */
const secondsBetween = (from: string | null, now: number): number | null => {
  if (from === null) {
    return null
  }

  const at = Date.parse(from)

  if (!Number.isFinite(at) || now < at) {
    return null
  }

  return Math.floor((now - at) / 1000)
}

/** Whole minutes between an ISO instant and `now`, or null when either does not read as one. */
const minutesBetween = (from: string | null, now: number): number | null => {
  const seconds = secondsBetween(from, now)

  return seconds === null ? null : Math.floor(seconds / 60)
}

/** `8분째` / `8m in`: how long a step has been running. */
const since = (minutes: number, lang: DeadhdLang): string =>
  lang === 'en' ? `${minutes}m in` : `${minutes}분째`

/** `8분 전` / `8m ago`: how long since the state file was written. */
const ago = (minutes: number, lang: DeadhdLang): string =>
  lang === 'en' ? `${minutes}m ago` : `${minutes}분 전`

/** `12초 전` / `12s ago`: how long since the tool a line names last ran. */
const toolAgo = (seconds: number, lang: DeadhdLang): string =>
  lang === 'en' ? `${seconds}s ago` : `${seconds}초 전`

/** The `HH:MM` an eta carries, in the offset its writer used; null for anything else. */
const clockOf = (eta: string | null): string | null => {
  if (eta === null) {
    return null
  }

  const match = /T(\d{2}:\d{2})/.exec(eta)

  return match === null ? null : (match[1] ?? null)
}

/** The first line of a command's stderr, trimmed; `''` when it wrote none. */
const firstLine = (output: string): string => (output.split('\n')[0] ?? '').trim()

/**
 * `label` cut to `room` cells, its ellipsis counted, or `…` when not even one
 * cell is left. A cut that would land inside a number drops that whole run of
 * digits first, so `PR 1059 리뷰` in 7 cells reads `PR …` rather than a number
 * a reader would take for another one.
 */
const cut = (label: string, room: number): string => {
  if (cellWidth(label) <= room) {
    return label
  }

  if (room <= 1) {
    return '…'
  }

  const codes = [...label]
  let kept = ''
  let used = 0
  let at = 0

  for (; at < codes.length; at++) {
    const code = codes[at] ?? ''
    const wide = cellWidth(code)

    if (used + wide > room - 1) {
      break
    }

    kept += code
    used += wide
  }

  if (/[0-9][0-9.,:]*$/.test(kept) && /^[0-9]$/.test(codes[at] ?? '')) {
    const body = kept.replace(/[0-9.,:]+$/, '')
    const spaced = /\s$/.test(body) ? body.trimEnd() + ' ' : body

    return spaced === '' ? '…' : spaced + '…'
  }

  return `${kept.trimEnd()}…`
}

const barParts = (done: number, total: number): Segment[] => {
  const cells = Math.max(0, Math.min(BAR_CELLS, Math.round((done / total) * BAR_CELLS)))
  const parts: Segment[] = []

  if (cells > 0) {
    parts.push({ text: '▓'.repeat(cells), tone: 'success' })
  }

  if (cells < BAR_CELLS) {
    parts.push({ text: '░'.repeat(BAR_CELLS - cells), tone: 'subtle' })
  }

  return parts
}

/** The glyph and color a marked step carries: work running in parallel draws its own. */
const stepMark = (state: string, running: string): Segment =>
  state === 'side'
    ? { text: '◐', tone: 'autoAccept' }
    : { text: running, tone: 'suggestion', bold: true }

/**
 * The piece for the step a line marks, colored and marked by that step's own
 * state. The mark and the label are their own piece so a line too narrow for
 * the whole step gives up the label's words, never the run of time drawn
 * beside them: a duration cut in the middle of its digits reads as another one.
 */
const stepField = (step: DeadhdStep, lang: DeadhdLang, now: number, running: string): Field => {
  const mark = stepMark(step.state, running)
  const minutes = minutesBetween(step.startedAt, now)
  const tail = minutes === null ? '' : ` ${since(minutes, lang)}`
  const label: Segment = { text: `${mark.text} ${step.label}`, tone: mark.tone, bold: mark.bold === true }

  return {
    tag: 'current',
    parts: tail === '' ? [label] : [label, { text: tail, tone: mark.tone, bold: mark.bold === true }],
  }
}

/** One session-state piece: the mark, the word for the state, and how long it has lasted. */
const sessionPiece = (
  mark: string,
  word: string,
  tone: Tone,
  from: string | null,
  now: number,
  lang: DeadhdLang,
): Field => {
  const minutes = minutesBetween(from, now)
  const tail = minutes === null ? '' : ` ${since(minutes, lang)}`

  return { tag: 'session', parts: [{ text: `${mark} ${word}${tail}`, tone, bold: true }] }
}

/**
 * The session's own state: the wait it is in, and since when. The mod watches
 * the turn itself, so its own word for working and for waiting beats the state
 * file's; the permission dialog is the engine's own and raises no event the mod
 * can watch, so that one word is the state file's.
 */
const sessionField = (
  state: DeadhdState | null,
  hud: DeadhdHud,
  now: number,
  lang: DeadhdLang,
): Field | null => {
  const words = WORDS[lang]

  if (state !== null && state.status === 'waiting_permission') {
    return sessionPiece('⚑', words.permission, 'warning', state.since, now, lang)
  }

  // `●`, not the `▶` the run's own current step carries: one row draws both, so
  // the mark has to say which of the two a reader is looking at.
  if (hud.turnAt !== null) {
    return sessionPiece('●', words.running, 'suggestion', hud.turnAt, now, lang)
  }

  // A mod that loaded into a running session watched no turn either way, so the
  // state file's own word for the wait stands where it names one.
  const from = hud.endedAt ?? hud.startedAt ?? (state !== null && state.status === 'idle' ? state.since : null)

  return from === null ? null : sessionPiece('❯', words.input, 'merged', from, now, lang)
}

/** The tool the main loop called last, or the one it runs now; a subagent's own calls are not its own. */
const toolField = (hud: DeadhdHud, now: number, lang: DeadhdLang): Field | null => {
  if (hud.tool === null) {
    return null
  }

  if (hud.running > 0) {
    return { tag: 'tool', parts: [{ text: `⚙ ${hud.tool} ${WORDS[lang].toolRunning}`, tone: 'ide', bold: true }] }
  }

  const seconds = secondsBetween(hud.toolAt, now)

  return seconds === null
    ? null
    : { tag: 'tool', parts: [{ text: `⚙ ${hud.tool} ${toolAgo(seconds, lang)}`, tone: 'subtle' }] }
}

/** The compaction piece: the count the mod watched, the state file's own standing in for its miss. */
const compactedField = (state: DeadhdState | null, hud: DeadhdHud, lang: DeadhdLang): Field | null => {
  // Both counts are of this session, so the larger one missed fewer of its events.
  const compactions = Math.max(hud.compactions, state?.compactions ?? 0)

  return compactions === 0
    ? null
    : {
        tag: 'compacted',
        parts: [{ text: `⇊ ${WORDS[lang].compacted} ${compactions}`, tone: 'remember' }],
      }
}

/**
 * The session's own state and the tool it last called: the fields no state file
 * is needed for. The status line draws the compactions watched here too, since
 * that count is the mod's own watch; the band draws the session state and the
 * tool alone.
 */
const hudFields = (
  state: DeadhdState | null,
  hud: DeadhdHud,
  now: number,
  lang: DeadhdLang,
  compacted: boolean,
): Field[] => {
  const fields: Field[] = []
  const session = sessionField(state, hud, now, lang)
  const tool = toolField(hud, now, lang)
  const compaction = compacted ? compactedField(state, hud, lang) : null

  // Ahead of the session's own state: the status line drew the compaction there
  // while the field was the run's own.
  if (compaction !== null) {
    fields.push(compaction)
  }

  if (session !== null) {
    fields.push(session)
  }

  if (tool !== null) {
    fields.push(tool)
  }

  return fields
}

/** The mark a line opens with, on its own while the session has nothing else to draw. */
const markField = (): Field => ({ tag: 'name', parts: [{ text: STATUS_MARK, tone: 'claude', bold: true }] })

/** The band's first row: how far the run has come, and what is on it, then the session's own state. */
const bandFields = (state: DeadhdState | null, hud: DeadhdHud, now: number): Field[] => {
  const lang = state?.lang ?? 'ko'

  return [
    ...(state === null ? [markField()] : bandRun(state, hud, now)),
    ...hudFields(state, hud, now, lang, false),
  ]
}

/**
 * Whether the session is working on a checklist it has not finished: the case
 * a behind-age piece is drawn as `낡음` for. It follows the two things the mod
 * already reads as working — the `●` `sessionField` draws for a turn in flight,
 * and the state file's own word for a session the mod loaded into mid-run.
 */
const busyNow = (state: DeadhdState, hud: DeadhdHud): boolean =>
  !state.allDone &&
  state.status !== 'waiting_permission' &&
  (hud.turnAt !== null || (hud.endedAt === null && hud.startedAt === null && state.status === 'working'))

/** The run's own pieces on the band's first row: the progress, the step it marks and the counts. */
const bandRun = (state: DeadhdState, hud: DeadhdHud, now: number): Field[] => {
  const words = WORDS[state.lang]
  const fields: Field[] = [markField()]

  if (state.total > 0) {
    fields.push({
      tag: 'bar',
      parts: [
        ...barParts(state.done, state.total),
        { text: ' ', tone: 'plain' },
        { text: `${state.done}/${state.total}`, tone: 'success', bold: true },
      ],
    })
  }

  if (state.current !== null) {
    fields.push(stepField(state.current, state.lang, now, '▶'))
  }

  if (state.next !== null) {
    fields.push({
      tag: 'next',
      parts: [{ text: `› ${words.next} ${state.next.label}`, tone: 'inactive' }],
    })
  }

  const eta = clockOf(state.eta)

  if (eta !== null) {
    fields.push({ tag: 'etaBand', parts: [{ text: `◷ ${words.eta} ${eta}`, tone: 'planMode' }] })
  }

  const behind = minutesBetween(state.updatedAt, now)

  if (behind !== null) {
    const piece = updatePiece(behind, state.lang, busyNow(state, hud))

    fields.push({ tag: piece.tone === 'subtle' ? 'agoQuiet' : 'ago', parts: [piece] })
  }

  if (state.blocked > 0) {
    fields.push({
      tag: 'stuck',
      parts: [{ text: `✕ ${words.blocked} ${state.blocked}`, tone: 'error', bold: true }],
    })
  }

  if (state.left > 0) {
    fields.push({ tag: 'leftCount', parts: [{ text: `☐ ${words.left} ${state.left}`, tone: 'text' }] })
  }

  if (state.allDone) {
    fields.push({ tag: 'allDone', parts: [{ text: `✓ ${words.allDone}`, tone: 'success', bold: true }] })
  }

  return fields
}

/** The band's second row: the step that got stuck, when one is. */
const bandAlertFields = (state: DeadhdState): Field[] => {
  const words = WORDS[state.lang]
  const fields: Field[] = []

  if (state.stuck !== null) {
    const note = state.stuck.sub === '' ? state.stuck.label : `${state.stuck.label} (${state.stuck.sub})`

    fields.push({
      tag: 'blocked',
      parts: [
        { text: `✕ ${words.blocked}: `, tone: 'error', bold: true },
        { text: note, tone: 'error', bold: true },
      ],
    })
  }

  if (state.stuck !== null && state.stuck.state === 'blocked' && state.stuck.ask !== '') {
    fields.push({
      tag: 'ask',
      parts: [
        { text: `✎ ${words.ask}: `, tone: 'warning', bold: true },
        { text: state.stuck.ask, tone: 'text' },
      ],
    })
  }

  return fields
}

/** The status line's pieces, in the order the long row draws them. */
const statusFields = (state: DeadhdState | null, hud: DeadhdHud, now: number): Field[] => {
  const lang = state?.lang ?? 'ko'

  return [
    ...(state === null ? [markField()] : statusRun(state, hud, now)),
    ...hudFields(state, hud, now, lang, true),
  ]
}

/** The run's own pieces on the long row, in the order it draws them. */
const statusRun = (state: DeadhdState, hud: DeadhdHud, now: number): Field[] => {
  const words = WORDS[state.lang]
  const fields: Field[] = []

  if (state.total > 0) {
    // The mark rides in the count's own field, so no separator falls between it
    // and the count; the bar's cells can go without taking the mark with them.
    fields.push({
      tag: 'count',
      parts: [
        { text: `${STATUS_MARK} `, tone: 'claude', bold: true },
        { text: `✓ ${state.done}/${state.total}`, tone: 'success', bold: true },
        { text: ' ', tone: 'plain' },
        ...barParts(state.done, state.total),
      ],
    })
  } else {
    fields.push(markField())
  }

  const heading = headingParts(state)

  if (heading.length > 0) {
    fields.push({ tag: 'title', parts: heading })
  }

  if (state.current !== null) {
    fields.push(stepField(state.current, state.lang, now, '▶'))
  }

  if (state.pr !== null) {
    fields.push({
      tag: 'pr',
      parts: [
        { text: '⎇ ', tone: 'permission' },
        { text: state.pr.text, tone: 'permission', href: state.pr.href },
      ],
    })
  }

  if (state.next !== null) {
    fields.push({
      tag: 'next',
      parts: [{ text: `› ${words.next} ${state.next.label}`, tone: 'inactive' }],
    })
  }

  const eta = clockOf(state.eta)

  if (eta !== null) {
    fields.push({ tag: 'eta', parts: [{ text: `◷ ${words.eta} ${eta}`, tone: 'planMode' }] })
  }

  const behind = minutesBetween(state.updatedAt, now)

  if (behind !== null) {
    fields.push({ tag: 'ago', parts: [updatePiece(behind, state.lang, busyNow(state, hud))] })
  }

  if (state.blocked > 0) {
    const parts: Segment[] = [
      { text: `✕ ${words.blocked} ${state.blocked}`, tone: 'error', bold: true },
    ]

    if (state.stuck !== null) {
      parts.push({ text: `: ${state.stuck.label}`, tone: 'error', bold: true })
    }

    fields.push({ tag: 'blocked', parts })
  }

  if (state.left > 0) {
    fields.push({ tag: 'left', parts: [{ text: `☐ ${words.left} ${state.left}`, tone: 'text' }] })
  }

  if (state.background > 0) {
    fields.push({
      tag: 'background',
      parts: [{ text: `⇶ ${words.background} ${state.background}`, tone: 'ide' }],
    })
  }

  return fields
}

/**
 * The title's pieces: the key it opens with, colored and, when the state names
 * one, linked, then the rest of the title. A title that opens with the key
 * itself draws the key once, out of the title's own cells, rather than beside
 * it as a copy.
 */
const headingParts = (state: DeadhdState): Segment[] => {
  const key = state.key

  if (key === null) {
    return state.title === '' ? [] : [{ text: state.title, tone: 'text' }]
  }

  const link = state.keyHref === null ? {} : { href: state.keyHref }
  const piece: Segment = { text: key, tone: 'permission', bold: true, ...link }
  const body = titleAfterKey(state.title, key)

  if (body === null) {
    return state.title === '' ? [piece] : [piece, { text: ` ${state.title}`, tone: 'text' }]
  }

  return body === '' ? [piece] : [piece, { text: body, tone: 'text' }]
}

/**
 * What is left of `title` past the `key` it opens with, or null when it opens
 * with something else. The key must end where a word does: the string, a space
 * or a punctuation mark, so `CAS-11` is not read as the key of `CAS-1159`.
 */
const titleAfterKey = (title: string, key: string): string | null => {
  const trimmed = title.trimStart()

  if (!trimmed.startsWith(key)) {
    return null
  }

  const after = trimmed.slice(key.length)

  return after === '' || /^[\s\p{P}]/u.test(after) ? after : null
}

/**
 * The last-update piece: quiet while the skill keeps up, louder as it falls
 * behind. A session that is not working raises no alarm however old the write
 * is — a wait or a finished run is not a stale one.
 */
const updatePiece = (minutes: number, lang: DeadhdLang, busy: boolean): Segment => {
  const body = ago(minutes, lang)

  if (busy && minutes > 30) {
    return { text: `⊘ ${WORDS[lang].stale} ${body}`, tone: 'error' }
  }

  if (busy && minutes > 10) {
    return { text: `⚠ ${body}`, tone: 'warning' }
  }

  return { text: `↻ ${body}`, tone: 'subtle' }
}

const fieldWidth = (field: Field): number =>
  field.parts.reduce((cells, part) => cells + cellWidth(part.text), 0)

/** The gap between two fields: a chip's glyph cell spans the air the separator would. */
const gapOf = (left: Field, right: Field): string =>
  isChip(left.tag) || isChip(right.tag) ? ' ' : SEP

/** Cells the whole line takes: its pieces, every chip's glyph-cell air and the gaps between fields. */
const lineWidth = (fields: readonly Field[]): number => {
  let cells = 0

  fields.forEach((field, index) => {
    cells += fieldWidth(field)

    if (isChip(field.tag)) {
      cells += CHIP_PAD * 2
    }

    const before = fields[index - 1]

    if (before !== undefined) {
      cells += cellWidth(gapOf(before, field))
    }
  })

  return cells
}

/** Cuts a field's last piece to the cells left for it, or drops that piece when none are. */
const cutLast = (field: Field, room: number): void => {
  const last = field.parts[field.parts.length - 1]

  if (last === undefined) {
    return
  }

  const fixed = field.parts
    .slice(0, -1)
    .reduce((cells, part) => cells + cellWidth(part.text), 0)
  const left = room - fixed

  if (left <= 1) {
    field.parts.pop()

    return
  }

  field.parts[field.parts.length - 1] = { ...last, text: cut(last.text, left) }
}

/**
 * Cuts the marked step's label to the cells left once its run of time is kept
 * whole. Too few cells for the label at all leaves the field untouched, so the
 * drop that follows takes the whole step rather than the mark with a bare `…`.
 */
const cutStepLabel = (field: Field, room: number): void => {
  const label = field.parts[0]

  if (label === undefined) {
    return
  }

  const tail = field.parts.slice(1).reduce((cells, part) => cells + cellWidth(part.text), 0)
  const left = room - tail

  if (left <= 1) {
    return
  }

  field.parts[0] = { ...label, text: cut(label.text, left) }
}

/** Cells the stuck step's label keeps while the ask beside it gives way first. */
const STUCK_KEEP = 8

/**
 * Brings a line inside `maxCols` cells, giving way in the order the fields can
 * spare it: the title's body first, then what the mod watched of the session by
 * itself (the compaction and background counts, then the last tool), the next step,
 * the band's quiet age piece (`↻`, which goes before the step's label; an age loud
 * enough to warn or read stale keeps the last-write age's own place below), the
 * band's estimate (`etaBand`, which goes just after that quiet age), the
 * second row's blocked label down to the few cells it keeps while an ask sits
 * beside it, then that ask (`ask`, which gives its own sentence away and then
 * goes), the blocked step's label, and the blocked field itself, the label the
 * step a line marks carries and then the field itself, the last-write age, the
 * estimate, the left count, the pull request, and the progress bar's own cells.
 * The band's row carries the same pieces under its own names (`leftCount` for the
 * left count, `bar` for the count's bar, `stuck` for the blocked label) and gives
 * them up in the same places. Still too wide, the title falls back to its key alone and then goes.
 * A title that stayed draws the beginning of what it gave away into the cells
 * the dropped fields left, so a line too long to hold it whole shows the title's
 * own words rather than the key alone. What a line must not lose stays: the
 * state the session is in, the mark or command it opens with, and the
 * `done/total` the bar's cells are rounded onto — so a row narrower than those
 * keeps drawing them.
 */
const fit = (fields: Field[], maxCols: number): Field[] => {
  const shrink = (tag: string): void => {
    const field = fields.find(one => one.tag === tag)

    if (field === undefined) {
      return
    }

    cutLast(field, maxCols - (lineWidth(fields) - fieldWidth(field)))
  }

  /** The marked step gives its label away alone: the mark and the run's time stay. */
  const shrinkStep = (tag: string): void => {
    const field = fields.find(one => one.tag === tag)

    if (field !== undefined) {
      cutStepLabel(field, maxCols - (lineWidth(fields) - fieldWidth(field)))
    }
  }

  /** The stuck step keeps a few cells of its own label while the ask beside it gives its sentence away. */
  const shrinkStuck = (): void => {
    if (!fields.some(one => one.tag === 'ask')) {
      return
    }

    const field = fields.find(one => one.tag === 'blocked')

    if (field === undefined) {
      return
    }

    const last = field.parts[field.parts.length - 1]

    if (last === undefined) {
      return
    }

    const fixed = field.parts
      .slice(0, -1)
      .reduce((cells, part) => cells + cellWidth(part.text), 0)
    const room =
      Math.max(maxCols - (lineWidth(fields) - fieldWidth(field)) - fixed, STUCK_KEEP)

    field.parts[field.parts.length - 1] = { ...last, text: cut(last.text, room) }
  }

  const drop = (tag: string): void => {
    const at = fields.findIndex(one => one.tag === tag)

    if (at >= 0) {
      fields.splice(at, 1)
    }
  }

  /** The bar's cells go while the `done/total` drawn beside them stays. */
  const shrinkBar = (tag: string): void => {
    const field = fields.find(one => one.tag === tag)

    if (field === undefined) {
      return
    }

    const kept = field.parts.filter(part => !/^[▓░]+$/.test(part.text))

    // The space the bar was drawn behind goes with it.
    field.parts = kept.filter((part, at) => at < kept.length - 1 || part.text.trim() !== '')
  }

  /** The title keeps only the key it opens with; a title without one is left to go. */
  const keyOnly = (tag: string): void => {
    const field = fields.find(one => one.tag === tag)

    if (field === undefined || field.parts.length < 2) {
      return
    }

    const first = field.parts[0]

    if (first !== undefined) {
      field.parts = [{ ...first, text: first.text.trimEnd() }]
    }
  }

  // The title's own pieces as they came in: it gives its body away first, and
  // takes the room the fields after it left back at the end.
  const title = fields.find(one => one.tag === 'title')
  const whole = title?.parts.map(part => ({ ...part }))

  if (lineWidth(fields) > maxCols) shrink('title')
  if (lineWidth(fields) > maxCols) drop('compacted')
  if (lineWidth(fields) > maxCols) drop('background')
  if (lineWidth(fields) > maxCols) drop('tool')
  if (lineWidth(fields) > maxCols) drop('next')
  if (lineWidth(fields) > maxCols) drop('agoQuiet')
  if (lineWidth(fields) > maxCols) drop('etaBand')
  if (lineWidth(fields) > maxCols) shrinkStuck()
  if (lineWidth(fields) > maxCols) shrink('ask')
  if (lineWidth(fields) > maxCols) drop('ask')
  if (lineWidth(fields) > maxCols) shrink('blocked')
  if (lineWidth(fields) > maxCols) drop('blocked')
  if (lineWidth(fields) > maxCols) shrinkStep('current')
  if (lineWidth(fields) > maxCols) drop('current')
  if (lineWidth(fields) > maxCols) drop('ago')
  if (lineWidth(fields) > maxCols) drop('eta')
  if (lineWidth(fields) > maxCols) drop('left')
  if (lineWidth(fields) > maxCols) drop('leftCount')
  if (lineWidth(fields) > maxCols) drop('pr')
  if (lineWidth(fields) > maxCols) shrinkBar('count')
  if (lineWidth(fields) > maxCols) shrinkBar('bar')
  if (lineWidth(fields) > maxCols) drop('stuck')
  if (lineWidth(fields) > maxCols) keyOnly('title')
  if (lineWidth(fields) > maxCols) drop('title')

  // The line fits again, so the title draws the beginning of the body it gave
  // away into the cells the dropped fields left. A title that went stays gone.
  if (title !== undefined && whole !== undefined && whole.length > 1 && fields.includes(title)) {
    title.parts = whole.map(part => ({ ...part }))
    cutLast(title, maxCols - (lineWidth(fields) - fieldWidth(title)))
  }

  return fields.filter(field => field.parts.length > 0)
}

/**
 * One line's fields as the pieces a drawing lays out, the gaps between fields
 * included. A chip field opens with its glyph on its own cell, one cell of air
 * on each side and the cell painted in the field's tone, then the words after
 * the glyph bare. The two pieces take the cells the glyph's padding did.
 */
const flatten = (fields: readonly Field[]): Segment[] => {
  const parts: Segment[] = []

  fields.forEach((field, index) => {
    const before = fields[index - 1]

    if (before !== undefined) {
      parts.push({ text: gapOf(before, field), tone: 'subtle' })
    }

    const first = field.parts[0]

    if (!isChip(field.tag) || first === undefined) {
      parts.push(...field.parts)

      return
    }

    const glyph = leadingGlyph(first.text)
    const padded = ' '.repeat(CHIP_PAD)

    parts.push({
      text: `${padded}${glyph}${padded}`,
      tone: first.tone,
      bold: true,
      background: cellBacking(first.tone),
      color: 'inverseText',
      chip: true,
    })

    const rest = first.text.slice(glyph.length)

    if (rest !== '') {
      parts.push({ ...first, text: rest, chip: true })
    }

    for (const part of field.parts.slice(1)) {
      parts.push({ ...part, chip: true })
    }
  })

  return parts
}

/** The band's first row, cut to `maxCols` cells. */
export function bandLine(
  state: DeadhdState | null,
  now: number,
  maxCols: number,
  hud: DeadhdHud = EMPTY_HUD,
): Segment[] {
  return flatten(fit(bandFields(state, hud, now), maxCols))
}

/** The band's second row, empty while no step is stuck. */
export function bandAlertLine(state: DeadhdState | null, now: number, maxCols: number): Segment[] {
  if (state === null) {
    return []
  }

  return flatten(fit(bandAlertFields(state), maxCols))
}

const segmentsText = (parts: readonly Segment[]): string => parts.map(part => part.text).join('')

/** The status line's pieces, cut to `maxCols` cells. */
export function statusLine(
  state: DeadhdState | null,
  now: number,
  maxCols: number,
  hud: DeadhdHud = EMPTY_HUD,
): Segment[] {
  return flatten(fit(statusFields(state, hud, now), maxCols))
}

/** The status line as plain text: the same pieces a drawing lays out, joined. */
export function formatLine(
  state: DeadhdState | null,
  now: number,
  maxCols: number,
  hud: DeadhdHud = EMPTY_HUD,
): string {
  return segmentsText(statusLine(state, now, maxCols, hud))
}

/**
 * A folded line's one row: the mark and the state the session is in, nothing
 * else. The buttons drawn at the row's end carry the way back to the long line,
 * so the row itself names no command.
 */
function foldedSegments(
  state: DeadhdState | null,
  hud: DeadhdHud,
  now: number,
): Segment[] {
  const session = sessionField(state, hud, now, state?.lang ?? 'ko')

  return flatten(session === null ? [markField()] : [markField(), session])
}

/** The rule drawn above the status line, filled with `─` to `cells` cells. */
function dividerText(label: string, cells: number): string {
  const head = `── ${label} `

  return head + '─'.repeat(Math.max(0, cells - cellWidth(head)))
}

/** The data file's items in lane·column order; a column the data leaves out follows its lane's last. */
const readSteps = (data: unknown): DeadhdStep[] => {
  const board = record(data)
  const raw = board.items

  if (!Array.isArray(raw)) {
    return []
  }

  const items: readonly unknown[] = raw
  const lanes: readonly unknown[] = Array.isArray(board.lanes) ? board.lanes : []

  const laneOf = (value: unknown): number => {
    const direct = asIndex(value)

    if (direct !== null) {
      return direct
    }

    if (typeof value === 'string') {
      const at = lanes.findIndex(
        lane => lane === value || record(lane).id === value || record(lane).label === value,
      )

      if (at >= 0) {
        return at
      }
    }

    return 0
  }

  const filled = new Map<number, number>()

  return items
    .map((item, index) => {
      const source = record(item)
      const lane = laneOf(source.lane)
      const given = asIndex(source.col)
      const col = given ?? filled.get(lane) ?? 0

      filled.set(lane, col + 1)

      const step: DeadhdStep = {
        state: text(source.state, ''),
        label: text(source.label, ''),
        sub: text(source.sub, ''),
        ask: text(source.ask, ''),
        startedAt: typeof source.startedAt === 'string' ? source.startedAt : null,
        lane,
        col,
      }

      return { step, index }
    })
    .sort(
      (left, right) =>
        left.step.lane - right.step.lane ||
        left.step.col - right.step.col ||
        left.index - right.index,
    )
    .map(one => one.step)
}

/** The first `left` step after `current`, in lane·column order. */
const nextStep = (steps: readonly DeadhdStep[], current: DeadhdStep | null): DeadhdStep | null => {
  const from = current === null ? 0 : steps.indexOf(current) + 1

  for (let at = Math.max(0, from); at < steps.length; at += 1) {
    const step = steps[at]

    if (step !== undefined && step.state === 'left') {
      return step
    }
  }

  return null
}

/** The non-empty string a state file field holds, or null. */
const path = (value: unknown): string | null =>
  typeof value === 'string' && value !== '' ? value : null

/** The http(s) address a summary field holds, or null; another scheme links nowhere. */
const httpHref = (value: unknown): string | null =>
  typeof value === 'string' && /^https?:\/\//i.test(value) ? value : null

/** The summary's `pr` entry, or null when it names no http(s) address with words to show. */
const prOf = (value: unknown): DeadhdPr | null => {
  const entry = record(value)
  const text = path(entry.text)
  const href = httpHref(entry.href)

  return text === null || href === null ? null : { text, href }
}

/**
 * The completion estimate a summary carries: render.py's calibrated instant when
 * it calibrated one, else the estimate it computed from the steps alone. Both
 * are ISO 8601 instants with an offset, so the clock reads either.
 */
const etaOf = (summary: Record<string, unknown>): string | null => {
  const calibrated = summary.etaCalibrated

  if (typeof calibrated === 'string') {
    return calibrated
  }

  return typeof summary.eta === 'string' ? summary.eta : null
}

/**
 * One session's state file and data file together, as the two lines read them.
 * A shape this build does not know, or a data file that is missing or broken,
 * costs the parts that read it, never the whole line.
 */
export function normalize(raw: unknown, data?: unknown): DeadhdState | null {
  if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
    return null
  }

  const source = record(raw)
  const summary = record(source.summary)
  const counts = record(summary.counts)
  const steps = readSteps(data)
  const nowLabel = text(summary.nowLabel, '')
  // The hooks rewrite the state file on every event, so its own write time stays
  // fresh while the skill stalls. The data file's last write is the honest clock,
  // and a state file that carries none (an older one) falls back to `updatedAt`.
  const dataAt = typeof summary.dataAt === 'string' && summary.dataAt !== '' ? summary.dataAt : null
  const done = count(counts.done)
  const now = count(counts.now)
  const side = count(counts.side)
  const left = count(counts.left)
  const blocked = count(counts.blocked)

  // Without a data file the summary still names what runs, its nowLabel falling
  // back to the blocked step; the step's own state and start time are then lost.
  const summaryStep: DeadhdStep | null =
    steps.length === 0 && nowLabel !== ''
      ? {
          state: now > 0 ? 'now' : 'blocked',
          label: nowLabel,
          sub: '',
          ask: '',
          startedAt: null,
          lane: 0,
          col: 0,
        }
      : null
  const running = steps.find(step => step.state === 'now') ?? steps.find(step => step.state === 'side') ?? null

  return {
    status: text(source.status, 'working'),
    lang: summary.lang === 'en' ? 'en' : 'ko',
    key: typeof summary.key === 'string' && summary.key !== '' ? summary.key : null,
    keyHref: httpHref(summary.keyHref),
    title: text(summary.title, ''),
    pr: prOf(summary.pr),
    done,
    now,
    side,
    left,
    blocked,
    total: count(summary.total),
    allDone: summary.allDone === true,
    current: running ?? (now > 0 ? summaryStep : null),
    next: nextStep(steps, running),
    stuck: steps.find(step => step.state === 'blocked') ?? (now === 0 && blocked > 0 ? summaryStep : null),
    eta: etaOf(summary),
    updatedAt: dataAt ?? (typeof source.updatedAt === 'string' ? source.updatedAt : null),
    since: typeof source.since === 'string' ? source.since : null,
    background: Array.isArray(source.backgroundTasks) ? source.backgroundTasks.length : 0,
    compactions: count(record(source.compactions).count),
    view: asView(source.view),
    data: path(source.data),
    out: path(source.out),
    off: path(source.offAt) !== null,
  }
}

/** One session as the two files leave it; null when the state file is not there or is not JSON. */
async function load($: EngineInterface): Promise<DeadhdState | null> {
  try {
    const dir = (await $.env.get('DEADHD_STATE_DIR')) ?? DEFAULT_STATE_DIR
    const session = await $.session.id()
    const raw: unknown = JSON.parse(await $.fs.read(`${dir}/${session}.json`))
    const data = path(record(raw).data)
    let board: unknown = null

    if (data !== null) {
      try {
        board = JSON.parse(await $.fs.read(data))
      } catch {
        board = null
      }
    }

    return normalize(raw, board)
  } catch {
    return null
  }
}

/** The deadhd config file's path, by the rule config.py's `config_path()` writes it. */
async function configPath($: EngineInterface): Promise<string | null> {
  const override = await $.env.get('DEADHD_CONFIG')

  if (typeof override === 'string' && override !== '') {
    return override
  }

  const xdg = await $.env.get('XDG_CONFIG_HOME')

  if (typeof xdg === 'string' && xdg !== '') {
    return `${xdg}/deadhd/config.json`
  }

  const home = await $.env.get('HOME')

  return typeof home === 'string' && home !== '' ? `${home}/.config/deadhd/config.json` : null
}

/** The view the deadhd config file saves, or null when it saves none this build knows. */
async function configView($: EngineInterface): Promise<DeadhdView | null> {
  const file = await configPath($)

  if (file === null) {
    return null
  }

  try {
    const raw: unknown = JSON.parse(await $.fs.read(file))

    return asView(record(raw).view)
  } catch {
    return null
  }
}

/** The view in force for this session: the state file's, else the config's, else `html`. */
async function viewOf($: EngineInterface, state: DeadhdState | null): Promise<DeadhdView> {
  return resolveView(state?.view ?? null, await configView($))
}

/** Whether a config's `hud` value asks for the session HUD; only `off` turns it off. */
export function resolveHud(configHud: unknown): boolean {
  return configHud !== 'off'
}

/** Whether the deadhd config file asks for the session HUD, by the rule config.py writes it. */
async function configHud($: EngineInterface): Promise<boolean> {
  const file = await configPath($)

  if (file === null) {
    return true
  }

  try {
    return resolveHud(record(JSON.parse(await $.fs.read(file))).hud)
  } catch {
    return true
  }
}

/** Whether a config's `divider` value asks for a rule above the status line; only `on` turns it on. */
export function resolveDivider(configDivider: unknown): boolean {
  return configDivider === 'on'
}

/** Whether the deadhd config file asks for a rule above the status line, by the rule config.py writes it. */
async function configDivider($: EngineInterface): Promise<boolean> {
  const file = await configPath($)

  if (file === null) {
    return false
  }

  try {
    return resolveDivider(record(JSON.parse(await $.fs.read(file))).divider)
  } catch {
    return false
  }
}

/**
 * The skill folder beside this module. It is the plugin root for a
 * skill-folder install and `${root}/skills/deadhd` for a marketplace one;
 * the one that holds render.py answers.
 */
async function skillDir($: EngineInterface): Promise<string> {
  const root = $.plugin.root

  try {
    await $.fs.stat(`${root}/render.py`)

    return root
  } catch {
    return `${root}/skills/deadhd`
  }
}

/**
 * Whether the fresh state asks for the person: a new blockage, or a wait for
 * permission. A turn's end also reads as `idle`, so an idle status alone must
 * not unfold a line the person folded.
 */
const needsAttention = (fresh: DeadhdState, previous: DeadhdState): boolean =>
  fresh.blocked > previous.blocked ||
  (fresh.status === 'waiting_permission' && previous.status !== 'waiting_permission')

/**
 * The line the current view would draw now, as plain text: what a refresh
 * compares against the last to tell whether a repaint would move anything.
 * A folded line carries the session's own state alone, and no state file is
 * needed to draw either line.
 */
const paintText = (
  state: DeadhdState | null,
  hud: DeadhdHud,
  now: number,
  folded: boolean,
  view: DeadhdView,
): string => {
  const mode = view === 'band' ? 'band' : 'status'
  const cells = widths[mode]

  return view === 'band'
    ? folded
      ? segmentsText(foldedSegments(state, hud, now))
      : segmentsText(bandLine(state, now, cells, hud))
    : folded
      ? segmentsText(foldedSegments(state, hud, now))
      : formatLine(state, now, cells, hud)
}

/** The kind and the path `open.sh` names on its `opened:` line, or null. */
const openedOf = (output: string): { kind: string; path: string } | null => {
  const match = /^opened: (\S+) (.*)$/m.exec(output)

  return match === null ? null : { kind: match[1] ?? '', path: (match[2] ?? '').trim() }
}

/** The path `open.sh` names on its `fallback:` line when it could not open the page. */
const fallbackOf = (output: string): string | null => {
  const match = /^fallback: claude-artifact (.*)$/m.exec(output)

  return match === null ? null : (match[1] ?? '').trim()
}

/** What opening the page answers, in the words the button toasts and `/deadhd-open` returns. */
async function openText($: EngineInterface, state: DeadhdState | null): Promise<string> {
  const words = WORDS[state?.lang ?? 'ko']
  const out = state?.out ?? null
  const data = state?.data ?? null

  if (out === null || data === null) {
    return words.noPage
  }

  const dir = await skillDir($)

  try {
    // A session drawing in a band or status line has no page yet; this is what writes one.
    const session = await $.session.id()
    const page = await $.process.run(
      ['python3', `${dir}/render.py`, '--page', '--session', session, data, out],
      { timeoutMs: OPEN_TIMEOUT_MS },
    )

    if (page.exitCode !== 0) {
      const reason = firstLine(page.stderr)

      return `${words.openFailed}: exit ${page.exitCode}${reason === '' ? '' : `: ${reason}`}`
    }

    const opened = await $.process.run(['bash', `${dir}/open.sh`, out], { timeoutMs: OPEN_TIMEOUT_MS })

    if (opened.exitCode !== 0) {
      // The page was written but not opened; give the path instead of the exit code.
      const fallback = fallbackOf(opened.stdout)

      if (fallback !== null) {
        return `${words.openFailed}: ${fallback}`
      }

      const reason = firstLine(opened.stderr)

      return `${words.openFailed}: exit ${opened.exitCode}${reason === '' ? '' : `: ${reason}`}`
    }

    // The exit code alone is not the answer: `desktop` exits 0 with the page
    // unopened, so the path goes into the sentence the person reads.
    const result = openedOf(opened.stdout)

    if (result === null || result.kind === 'orca-tab' || result.kind === 'browser') {
      return words.opened
    }

    return `${words.desktopPath} ${result.path}`
  } catch (error) {
    return `${words.openFailed}: ${firstLine(String(error))}`
  }
}

/**
 * Asks the model to run this skill, so a session the skill has not made a
 * checklist for yet gets one. The button standing where `열기` does calls this;
 * the prompt is queued and runs once the session is idle.
 *
 * The queue cannot be read back, so the mark in `asked` stands from before the
 * submit until the queued prompt's own turn has run. A press while the mark
 * stands answers from it instead of queueing the prompt a second time; a submit
 * that did not enter clears the mark, so the next press asks again. `working`
 * picks the words: a press while a turn runs waits for its end, so its prompt
 * says it was queued and the skill leaves the checklist off when nothing is
 * left by then.
 */
async function askToEnable(
  $: EngineInterface,
  state: DeadhdState | null,
  working: boolean,
): Promise<void> {
  const words = WORDS[state?.lang ?? 'ko']
  let marked: { started: boolean } | null = null

  // Reading and setting the mark in one update, so two quick presses cannot both
  // find it empty. An unreadable mark is no mark: the press still asks.
  await watch(() =>
    update($, asked, held => {
      marked = held

      return held ?? { started: false }
    }),
  )

  if (marked !== null) {
    $.ui.toast(words.enableQueued)

    return
  }

  try {
    const entered = await $.prompt.submit({
      text: working ? words.enableQueuedPrompt : words.enablePrompt,
    })

    if (entered.drop !== undefined) {
      await watch(() => update($, asked, () => null))
      $.ui.toast(words.enableFailed)

      return
    }

    $.ui.toast(working ? words.enableWaiting : words.enableSent)
  } catch {
    await watch(() => update($, asked, () => null))
    $.ui.toast(words.enableFailed)
  }
}

/**
 * Reads the session's two files, the view in force, and, when the state
 * changed, puts it in the atoms the render hooks draw from. A new blockage or
 * a wait for permission opens a folded line again. An interval whose line moved (`8분째`
 * becoming `9분째`) asks the mode's component to draw again, so the clock keeps
 * up without a state write. Its own failures are swallowed: a refresh that
 * cannot read or write leaves the last line standing.
 */
async function refresh($: EngineInterface): Promise<void> {
  try {
    const fresh = await load($)
    // The view stays the state file's even when the session is off, so a session
    // the person turned off keeps drawing in the line it was drawn in.
    const view = await viewOf($, fresh)
    // A session turned off draws like one with no state file at all: the checklist
    // drops out and the button standing where `열기` does asks to turn it back on.
    const drawn = fresh !== null && fresh.off ? null : fresh
    // The checklist is there: the call the enable button asked for has landed,
    // so the mark that stood for it is spent.
    if (drawn !== null && (await read($, asked)) !== null) {
      await watch(() => update($, asked, () => null))
    }
    const previous = await read($, live)
    const previousView = await read($, shown)
    const watching = await configHud($)
    const previousHud = await read($, hudOn)
    const ruled = await configDivider($)
    const previousDivider = await read($, dividerOn)

    if (JSON.stringify(previous) !== JSON.stringify(drawn)) {
      await update($, live, () => drawn)
    }

    // The view, the HUD and the divider are re-read every interval, so a change in
    // the config reaches the lines without a restart; the hooks read these atoms
    // rather than the file.
    if (previousView !== view) {
      await update($, shown, () => view)
    }

    if (previousHud !== watching) {
      await update($, hudOn, () => watching)
    }

    if (previousDivider !== ruled) {
      await update($, dividerOn, () => ruled)
    }

    if (drawn !== null && previous !== null && needsAttention(drawn, previous)) {
      await update($, collapsed, () => false)
    }

    // A line in the html view is the page's, not the mod's; the band and the
    // status line draw the session's own state whether or not a file is there.
    if (view === 'html') {
      return
    }

    const mode = view === 'band' ? 'band' : 'status'
    const folded = await read($, collapsed)
    const now = await $.clock.now()
    // With the HUD off the config asks for no line until the skill has written
    // the checklist; once it is there the line draws from the state file's own
    // values, with the watched pieces left out.
    const line =
      drawn === null && !watching
        ? ''
        : paintText(drawn, watching ? await read($, seen) : EMPTY_HUD, now, folded, view)
    const before = painted[mode]

    painted[mode] = line

    // The rule is drawn above the status line alone, so only that mode repaints for it.
    if (before !== undefined && (before !== line || (mode === 'status' && previousDivider !== ruled))) {
      $.ui.invalidate('ui.render')
    }
  } catch {
    // Left as it stands.
  }
}

/**
 * One write of what the mod watched. These hooks only watch: the events are the
 * engine's own and none of them is the mod's to hold up or refuse, so a write
 * that fails leaves the last value standing and the event goes on.
 */
async function watch(write: () => Promise<void>): Promise<void> {
  try {
    await write()
  } catch {
    // The last value stands.
  }
}

/**
 * Whether `next(e)` answered with a plugin's own tree. Core's answer for the
 * band is `{ type: 'engine', ref: 0 }`, which draws nothing: the band is where
 * surveys and plugins draw, and core's own mark sits outside the tree.
 */
const isPluginTree = (below: RenderElement): boolean => below.type !== 'engine'

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await watch(async () => {
      const at = instant(await $.clock.now())

      await update($, seen, () => ({ ...EMPTY_HUD, startedAt: at }))
    })

    await refresh($)

    if ((await read($, shown)) === 'statusline') {
      // The status line comes from the PromptHint hook; clear any line an
      // earlier build pinned with `$.ui.status`.
      $.ui.status(undefined)
    }

    await $.command.register({
      name: 'deadhd-band',
      description: 'Fold or open the deadhd band above the prompt.',
    })
    await $.command.register({
      name: 'deadhd-statusline',
      description: 'Fold or open the deadhd status line under the prompt.',
    })
    await $.command.register({
      name: 'deadhd-open',
      description: 'Open the deadhd progress page in a browser.',
    })

    $.clock.every(REFRESH_MS, () => {
      void refresh($)
    })

    return next(e)
  })

  on('turn.start', async ($, e, next) => {
    const ran = await next(e)

    await watch(async () => {
      const at = instant(await $.clock.now())

      // A turn beginning is this loop running again, whatever a call left behind.
      await update($, seen, held => ({ ...held, turnAt: at, endedAt: null, running: 0 }))
    })

    // The queued enable prompt runs as the main loop's own turn: its start
    // says the queue has emptied, and its end spends the mark. Apart from the
    // HUD's write, so a clock that cannot be read never keeps the mark standing.
    if (e.agentId === undefined) {
      await watch(() => update($, asked, held => (held === null ? null : { started: true })))
    }
    void refresh($)

    return ran
  })

  on('turn.complete', async ($, e, next) => {
    const ran = await next(e)

    // A subagent's own run ends with its own turn.complete, with an `agentId`; the
    // line draws the session's loop, so the HUD is left to the main loop's turn.
    if (e.agentId === undefined) {
      await watch(async () => {
        const at = instant(await $.clock.now())

        await update($, seen, held => ({ ...held, turnAt: null, endedAt: at, running: 0 }))
      })
      // A turn that began after the press was the queued prompt: its end
      // spends the mark, so the next press asks again.
      await watch(() => update($, asked, held => (held?.started === true ? null : held)))
      void refresh($)
    }

    return ran
  })

  on('session.compact', async ($, e, next) => {
    const ran = await next(e)

    await watch(() => update($, seen, held => ({ ...held, compactions: held.compactions + 1 })))
    void refresh($)

    return ran
  }).catch(($, e, next) => next(e))

  on('tool.call', async ($, e, next) => {
    // A subagent's own calls carry the loop's `agentId`; the line names what the
    // session's own loop last called.
    const mine = e.agentId === undefined
    const name = mine ? text(e.tool, '') : null

    if (name !== null) {
      await watch(async () => {
        const at = instant(await $.clock.now())

        await update($, seen, held => ({ ...held, tool: name, toolAt: at, running: held.running + 1 }))
      })
    }

    try {
      return await next(e)
    } finally {
      if (name !== null) {
        await watch(async () => {
          const at = instant(await $.clock.now())

          await update($, seen, held => ({
            ...held,
            toolAt: at,
            running: Math.max(0, held.running - 1),
          }))
        })
      }

      // A tool call never waits on this: refresh reads the state, the config and the
      // data JSON, and the timer keeps the line current anyway.
      void refresh($)
    }
  }).catch(($, e, next) => next(e))

  on('command.run', { command: 'deadhd-open' }, async $ => {
    // The `live` atom folds a turned-off session to null; this command still opens
    // its page, so it reads the state file itself rather than the atom.
    const state = await load($)

    return { text: await openText($, state) }
  })

  on('command.run', { command: 'deadhd-band' }, async $ => {
    const state = await read($, live)
    const words = WORDS[state?.lang ?? 'ko']

    if ((await viewOf($, state)) !== 'band') {
      return { text: words.bandOnly }
    }

    const wasFolded = await read($, collapsed)

    await update($, collapsed, () => !wasFolded)

    return { text: wasFolded ? words.unfolded : words.folded }
  })

  on('command.run', { command: 'deadhd-statusline' }, async $ => {
    const state = await read($, live)
    const words = WORDS[state?.lang ?? 'ko']

    if ((await viewOf($, state)) !== 'statusline') {
      return { text: words.statusOnly }
    }

    const wasFolded = await read($, collapsed)

    await update($, collapsed, () => !wasFolded)

    return { text: wasFolded ? words.statusUnfolded : words.statusFolded }
  })

  on('ui.render', { component: 'PromptHint' }, async ($, e, next) => {
    if ((await read($, shown)) !== 'statusline') {
      return next(e)
    }

    const state = await read($, live)
    const watching = await read($, hudOn)

    // With the HUD off the config asks for no line before the checklist is there.
    if (state === null && !watching) {
      return next(e)
    }

    const hud = watching ? await read($, seen) : EMPTY_HUD
    const folded = await read($, collapsed)
    const now = await $.clock.now()
    const words = WORDS[state?.lang ?? 'ko']
    // The two buttons and the space before each are drawn beside the text, so
    // their cells come off the budget the line's own pieces are cut to. The
    // width is the surface's own, which PromptHint's props do not carry. A
    // session with no state file draws the `⏵` button where `⧉` stands,
    // and its cells come off the budget just the same.
    const cols = e.viewport?.columns ?? STATUS_COLS
    const toggle = folded ? GLYPHS.expand : GLYPHS.collapse
    const opening = 1 + buttonCols(state === null ? GLYPHS.enable : GLYPHS.open)
    const room = Math.max(0, cols - HINT_INSET - opening - (1 + buttonCols(toggle)))

    if (room > 0) {
      widths.status = room
    }

    const parts = folded ? foldedSegments(state, hud, now) : statusLine(state, now, room, hud)
    // The engine's hint keeps its own tree, drawn under the deadhd line.
    const hint = await next(e)
    const ui = $.ui.resolve(e)
    const { Box, Text } = ui
    // A rule above the line keeps it apart from another plugin's status line drawn above it.
    const rule = (await read($, dividerOn)) ? dividerText(words.progress, cols - HINT_INSET) : null
    const open = (): void => {
      void openText($, state).then(message => $.ui.toast(message))
    }
    const enable = (): void => {
      void askToEnable($, state, e.props.isWorking)
    }
    const rows = [
      ...(rule === null
        ? []
        : [
            <Box key="divider">
              <Text {...paint('subtle')}>{rule}</Text>
            </Box>,
          ]),
      <Box key="line">
        {lineElements(ui, parts, 'part')}
        {state === null
          ? control(ui, 'enable', words.enable, enable)
          : control(ui, 'open', words.open, open)}
        {folded
          ? control(ui, 'expand', words.expand, () => update($, collapsed, () => false))
          : control(ui, 'collapse', words.collapse, () => update($, collapsed, () => true))}
      </Box>,
      hint,
    ]

    return <Box flexDirection="column">{rows}</Box>
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) {
      return next(e)
    }

    if ((await read($, shown)) !== 'band') {
      return next(e)
    }

    const state = await read($, live)
    const watching = await read($, hudOn)

    // With the HUD off the config asks for no line before the checklist is there.
    if (state === null && !watching) {
      return next(e)
    }

    const hud = watching ? await read($, seen) : EMPTY_HUD
    const ui = $.ui.resolve(e)
    const { Box } = ui
    const words = WORDS[state?.lang ?? 'ko']
    const open = (): void => {
      void openText($, state).then(message => $.ui.toast(message))
    }
    const enable = (): void => {
      void askToEnable($, state, e.props.isWorking)
    }

    if (await read($, collapsed)) {
      const folded = foldedSegments(state, hud, await $.clock.now())
      const below = await next(e)
      const line = (
        <Box>
          {lineElements(ui, folded, 'folded')}
          {state === null
            ? control(ui, 'enable', words.enable, enable)
            : control(ui, 'open', words.open, open)}
          {control(ui, 'expand', words.expand, () => update($, collapsed, () => false))}
        </Box>
      )

      return isPluginTree(below) ? (
        <Box flexDirection="column">
          {line}
          {below}
        </Box>
      ) : (
        line
      )
    }

    const now = await $.clock.now()
    // A session with no state file draws the `⏵` button where `⧉` stands,
    // and its cells come off the line's budget just the same.
    const controls =
      buttonCols(GLYPHS.collapse) + 1 + (1 + buttonCols(state === null ? GLYPHS.enable : GLYPHS.open))
    const room = Math.max(0, e.props.bodyColumns - controls)

    if (room > 0) {
      widths.band = room
    }

    const line = bandLine(state, now, room, hud)

    if (line.length === 0) {
      return next(e)
    }

    const below = await next(e)
    const rows = [
      <Box key="band-line">
        {lineElements(ui, line, 'part')}
        {state === null
          ? control(ui, 'enable', words.enable, enable)
          : control(ui, 'open', words.open, open)}
        {control(ui, 'collapse', words.collapse, () => update($, collapsed, () => true))}
      </Box>,
    ]

    if (state !== null && e.props.maxRows > 1) {
      // The second row carries no button, so the whole region is its budget.
      const alerts = bandAlertLine(state, now, e.props.bodyColumns)

      if (alerts.length > 0) {
        rows.push(
          <Box key="band-alerts">{lineElements(ui, alerts, 'alert')}</Box>,
        )
      }
    }

    if (isPluginTree(below)) {
      rows.push(<Box key="below">{below}</Box>)
    }

    return <Box flexDirection="column">{rows}</Box>
  })
}
