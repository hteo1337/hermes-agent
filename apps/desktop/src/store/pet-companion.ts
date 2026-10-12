import { atom } from 'nanostores'

import { $clarifyRequests } from '@/store/clarify'
import { $petShowNames, $petWatching } from '@/store/pet-companion-prefs'
import {
  $petOutcomes,
  liveScopedSessions,
  needsAttention,
  petStatusScope,
  safePetText,
  type StatusSession,
  workPhase
} from '@/store/pet-status'
import { petTaskFacts } from '@/store/pet-tasks'
import { $activeGatewayProfile, normalizeProfileKey } from '@/store/profile'
import { $approvalQueues } from '@/store/prompts'
import { $providerWaitSessions } from '@/store/provider-wait'
import {
  $activeSessionId,
  $connection,
  $cronSessions,
  $gatewayState,
  $messagingSessions,
  $sessions,
  $unlistedSessionOwnerRows
} from '@/store/session'
import { $sessionStates } from '@/store/session-states'
import { $retainedTodosBySession, $todoRevisionsBySession, $todosBySession } from '@/store/todos'

/** The overlay announces `companion: 1` in its `ready` control; an older overlay does not. */
export const PET_COMPANION_PROTOCOL = 1
export const PET_HEARTBEAT_MS = 5_000
export const PET_STALE_AFTER_MS = 15_000

const CARD_LIMITS = { needs: 4, recent: 3, work: 5 } as const
const TASK_ROWS = 4
const COALESCE_MS = 120
const NOTICE_MS = 6_000
const REVIEW_DEBOUNCE_MS = 3_000

export const PET_REVIEW_PROMPT =
  'Please review the unfinished items on your task list. For each one, say whether it is still needed, blocked or already done. Do not continue any of them until I confirm.'

export interface PetCompanionTasks {
  done: number
  total: number
  unfinished: number
  /** `live` while the turn runs; `snapshot` is the last revisioned list this window holds. */
  source: 'live' | 'snapshot'
  /** Only populated when names are shown. */
  items: Array<{ label: string; active: boolean }>
  moreItems: number
}

export interface PetCompanionCard {
  id: string
  target?: string
  label: string
  phase: string
  tone: 'error' | 'info' | 'wait'
  tasks?: PetCompanionTasks
  /** Present only when an explicit review could be dispatched for exactly this revision. */
  review?: { revision: number }
}

export interface PetCompanionSection {
  cards: PetCompanionCard[]
  total: number
  hidden: number
}

export interface PetCompanionNotice {
  text: string
  tone: 'error' | 'info'
}

export interface PetCompanionBody {
  scope: string
  context: { state: 'connecting' | 'down' | 'open'; connection: string; profile: null | string }
  names: boolean
  watching: boolean
  counts: { attention: number; working: number; stopped: number }
  needs: PetCompanionSection
  work: PetCompanionSection
  recent: PetCompanionSection
  notice?: PetCompanionNotice
}

export interface PetCompanion extends PetCompanionBody {
  /** Changes whenever the renderer restarts, so an old overlay can tell a reset from a dropped push. */
  epoch: string
  seq: number
  at: number
}

/** Lightweight liveness packet. Carries no pet info: only sent to an overlay that announced the protocol. */
export interface PetCompanionHeartbeat {
  kind: 'heartbeat'
  epoch: string
  seq: number
}

export const PET_EPOCH = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`

export const $petCompanion = atom<PetCompanion | null>(null)
/** Overlay-side only: the mirrored snapshot has gone quiet. Never implies the agent failed. */
export const $petStale = atom(false)
/**
 * Overlay-side only: the user hid names locally. Redaction applies instantly to what is already on
 * screen, even if the publisher is frozen; revealing again needs a fresh snapshot.
 */
export const $petRedact = atom(false)

const $notice = atom<(PetCompanionNotice & { scope: string }) | null>(null)
let noticeTimer: ReturnType<typeof setTimeout> | undefined

/** A notice belongs to the scope it was raised for; one that outlives a scope change is dropped. */
function postNotice(text: string, tone: PetCompanionNotice['tone'], scope = petStatusScope()) {
  if (scope !== petStatusScope()) {
    return
  }

  clearTimeout(noticeTimer)
  $notice.set({ scope, text, tone })
  noticeTimer = setTimeout(() => $notice.set(null), NOTICE_MS)
}

function section(cards: PetCompanionCard[], limit: number): PetCompanionSection {
  return { cards: cards.slice(0, limit), hidden: Math.max(0, cards.length - limit), total: cards.length }
}

// closed / idle / error all read as "down": coalescing and the snapshot must agree on one vocabulary.
const contextState = (): PetCompanionBody['context']['state'] => {
  const gateway = $gatewayState.get()

  return gateway === 'open' ? 'open' : gateway === 'connecting' ? 'connecting' : 'down'
}

function connectionLabel(): string {
  const connection = $connection.get()

  if (connection?.mode !== 'remote') {
    return 'Local'
  }

  return connection.remoteKind === 'cloud' ? 'Cloud' : connection.remoteKind === 'ssh' ? 'SSH' : 'Remote'
}

function attentionPhase(session: StatusSession): string {
  return $approvalQueues.get()[session.runtimeId]?.length
    ? 'Approval pending'
    : $clarifyRequests.get()[session.runtimeId]
      ? 'Question pending'
      : 'Needs input'
}

function taskInfo(session: StatusSession, names: boolean): PetCompanionTasks | undefined {
  const facts = petTaskFacts(session.runtimeId, session.state.busy)

  // A finished plan on a stopped turn is not news; a running or unfinished one is.
  if (!facts || (!session.state.busy && !facts.unfinished.length)) {
    return undefined
  }

  return {
    done: facts.done,
    items: names
      ? facts.unfinished.slice(0, TASK_ROWS).map(todo => ({
          active: todo.status === 'in_progress',
          label: safePetText(todo.content, 'Task', 60)
        }))
      : [],
    moreItems: names ? Math.max(0, facts.unfinished.length - TASK_ROWS) : 0,
    source: facts.source,
    total: facts.total,
    unfinished: facts.unfinished.length
  }
}

export function buildPetCompanion(): PetCompanionBody {
  const scope = petStatusScope()
  const names = $petShowNames.get()
  const sessions = liveScopedSessions()
  const ordinal = new Map(sessions.map((session, index) => [session.runtimeId, index + 1]))

  const base = (id: string, session: StatusSession) => ({
    id: `${id}-${ordinal.get(session.runtimeId)}`,
    label: names && session.label !== 'Session' ? session.label : `Session ${ordinal.get(session.runtimeId)}`,
    target: session.target
  })

  const attention = sessions.filter(needsAttention)
  const quiet = sessions.filter(session => !needsAttention(session))
  const busy = quiet.filter(session => session.state.busy)

  const stopped = quiet.filter(
    session => !session.state.busy && (petTaskFacts(session.runtimeId, false)?.unfinished.length ?? 0) > 0
  )

  const needs = attention.map<PetCompanionCard>(session => ({
    ...base('needs', session),
    phase: attentionPhase(session),
    tasks: taskInfo(session, names),
    tone: 'wait'
  }))

  const work = [...busy, ...stopped].map<PetCompanionCard>(session => {
    const tasks = taskInfo(session, names)
    const revision = petTaskFacts(session.runtimeId, false)?.revision

    return {
      ...base('work', session),
      phase: session.state.busy
        ? $providerWaitSessions.get()[session.runtimeId]
          ? 'Awaiting provider'
          : workPhase(session)
        : 'Unfinished · turn stopped',
      review: !session.state.busy && session.target && tasks?.unfinished && revision != null ? { revision } : undefined,
      tasks,
      tone: 'info'
    }
  })

  const recent = $petOutcomes.get().flatMap<PetCompanionCard>(outcome => {
    const session = sessions.find(item => item.runtimeId === outcome.runtimeId)

    return session ? [{ ...base('recent', session), phase: outcome.text, tone: outcome.tone }] : []
  })

  const notice = $notice.get()

  return {
    context: {
      connection: connectionLabel(),
      profile: names ? safePetText(normalizeProfileKey($activeGatewayProfile.get()), 'profile', 24) : null,
      state: contextState()
    },
    counts: { attention: attention.length, stopped: stopped.length, working: busy.length },
    names,
    needs: section(needs, CARD_LIMITS.needs),
    notice: notice?.scope === scope ? { text: notice.text, tone: notice.tone } : undefined,
    recent: section(recent, CARD_LIMITS.recent),
    scope,
    watching: $petWatching.get(),
    work: section(work, CARD_LIMITS.work)
  }
}

/**
 * Publishes the bounded companion snapshot. Everything is derived from the stores the status line already
 * trusts; nothing here talks to the backend, polls, or invents state. Start it after `startPetStatus`
 * so retired states are already settled when it reads them.
 */
export function startPetCompanion(): () => void {
  let seq = 0
  let lastKey = ''
  let lastScope = ''
  let timer: ReturnType<typeof setTimeout> | undefined

  const publish = () => {
    timer = undefined
    const body = buildPetCompanion()
    const key = JSON.stringify(body)

    if (key !== lastKey) {
      lastKey = key
      lastScope = body.scope
      $petCompanion.set({ ...body, at: Date.now(), epoch: PET_EPOCH, seq: ++seq })
    }
  }

  const schedule = () => {
    // A scope change must never leave the previous scope's names on screen for a coalescing window.
    if (petStatusScope() !== lastScope || contextState() !== $petCompanion.get()?.context.state) {
      clearTimeout(timer)
      publish()
    } else if (!timer) {
      timer = setTimeout(publish, COALESCE_MS)
    }
  }

  const stores = [
    $sessionStates,
    $sessions,
    $cronSessions,
    $messagingSessions,
    $unlistedSessionOwnerRows,
    $activeSessionId,
    $connection,
    $gatewayState,
    $activeGatewayProfile,
    $approvalQueues,
    $clarifyRequests,
    $todosBySession,
    $retainedTodosBySession,
    $todoRevisionsBySession,
    $providerWaitSessions,
    $petOutcomes,
    $petShowNames,
    $petWatching,
    $notice
  ]

  publish()
  const off = stores.map(store => store.listen(schedule))

  return () => {
    off.forEach(dispose => dispose())
    clearTimeout(timer)
    clearTimeout(noticeTimer)
    $notice.set(null)
    $petCompanion.set(null)
  }
}

export type ReviewRefusal =
  'attention' | 'busy' | 'debounce' | 'gone' | 'inflight' | 'nothing' | 'offline' | 'revision' | 'scope' | 'unavailable'

// Fixed copy only: a refusal or failure never echoes a raw error, command or transcript.
const REFUSAL_COPY: Record<ReviewRefusal | 'failed' | 'mismatch' | 'rejected' | 'unverified', string> = {
  attention: 'That session is waiting on you — answer it in Hermes first. Nothing sent.',
  busy: 'That session is busy. Nothing sent.',
  debounce: 'Already sending — please wait a moment.',
  failed: 'Could not send the request.',
  gone: 'That session is no longer available. Nothing sent.',
  inflight: 'Already sending — please wait a moment.',
  mismatch: 'The request reached a different session than expected. Check Hermes.',
  nothing: 'No unfinished tasks to review. Nothing sent.',
  offline: 'Not connected. Nothing sent.',
  rejected: 'The session did not accept the request.',
  revision: 'The task list changed. Check it, then ask again. Nothing sent.',
  scope: 'The connection or profile changed. Nothing sent.',
  unavailable: 'Review is unavailable right now. Nothing sent.',
  unverified: 'Hermes could not confirm which session received the request. Check Hermes.'
}

export interface PetReviewRequest {
  runtimeId: string
  storedSessionId: string
  text: string
  onAccepted: (identity: { runtimeSessionId: string; storedSessionId: null | string }) => void
}

let reviewHandler: ((request: PetReviewRequest) => Promise<unknown> | unknown) | null = null
let reviewInFlight = false
let lastReviewAt = 0

export function setPetReviewHandler(handler: typeof reviewHandler): void {
  reviewHandler = handler
}

function reviewTarget(target: string, scope: string, revision: number): StatusSession | ReviewRefusal {
  if ($gatewayState.get() !== 'open') {
    return 'offline'
  }

  if (scope !== petStatusScope()) {
    return 'scope'
  }

  const session = liveScopedSessions().find(item => item.target === target)

  if (!session) {
    return 'gone'
  }

  const facts = petTaskFacts(session.runtimeId, false)

  if (session.state.busy) {
    return 'busy'
  }

  if (needsAttention(session)) {
    return 'attention'
  }

  if (!facts?.unfinished.length) {
    return 'nothing'
  }

  if (facts.revision == null || facts.revision !== revision) {
    return 'revision'
  }

  if (!reviewHandler) {
    return 'unavailable'
  }

  return reviewInFlight ? 'inflight' : Date.now() - lastReviewAt < REVIEW_DEBOUNCE_MS ? 'debounce' : session
}

/**
 * Explicit, user-triggered "Ask agent to review". It starts one ordinary turn in exactly the session the
 * user saw, so every existing approval gate still applies. Connection, profile, session and task revision
 * are validated synchronously immediately before the submit; the prompt is fixed text, never session content.
 */
export async function requestPetReview(request: { target: string; scope: string; revision: number }): Promise<boolean> {
  const checked = reviewTarget(request.target, request.scope, request.revision)

  if (typeof checked === 'string') {
    postNotice(REFUSAL_COPY[checked], 'error')

    return false
  }

  reviewInFlight = true
  lastReviewAt = Date.now()
  let accepted: null | { runtimeSessionId: string; storedSessionId: null | string } = null

  // Everything below is async: notices stay bound to the scope the user acted in and vanish if it changed.
  const notify = (text: string, tone: PetCompanionNotice['tone']) => postNotice(text, tone, request.scope)

  try {
    const result = await reviewHandler?.({
      onAccepted: identity => {
        accepted = identity
      },
      runtimeId: checked.runtimeId,
      storedSessionId: request.target,
      text: PET_REVIEW_PROMPT
    })

    if (result !== true) {
      notify(REFUSAL_COPY.rejected, 'error')

      return false
    }

    // Never certify delivery without the identity the backend accepted. A stored id must be the target;
    // without one, the accepted runtime must still belong to the target in the current scope.
    const identity = accepted as null | { runtimeSessionId: string; storedSessionId: null | string }

    const owned = identity
      ? identity.storedSessionId
        ? identity.storedSessionId === request.target
        : liveScopedSessions().find(item => item.runtimeId === identity.runtimeSessionId)?.target === request.target
      : null

    if (owned === null) {
      notify(REFUSAL_COPY.unverified, 'error')

      return false
    }

    if (!owned) {
      notify(REFUSAL_COPY.mismatch, 'error')

      return false
    }

    notify('Asked the agent to review its unfinished tasks.', 'info')

    return true
  } catch {
    notify(REFUSAL_COPY.failed, 'error')

    return false
  } finally {
    reviewInFlight = false
  }
}
