import { LOCAL_CONNECTION_ID } from '@hermes/shared'
import { atom } from 'nanostores'

import type { ClientSessionState } from '@/app/types'
import { $clarifyRequests } from '@/store/clarify'
import { hasRegistryTopology } from '@/store/connection-registry-state'
import { $petActivity, clearPetUnread, setPetActivity } from '@/store/pet'
import { $petShowNames } from '@/store/pet-companion-prefs'
import { resetPetPluginMessages } from '@/store/pet-plugin-messages'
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
  $unlistedSessionOwnerRows,
  ownerLookupSessionRows,
  sessionMatchesStoredId
} from '@/store/session'
import { $sessionStates, knownOwnerForSession } from '@/store/session-states'
import { $retainedTodosBySession, $todoRevisionsBySession, $todosBySession } from '@/store/todos'

/** What the line is about. Plugin personality lines may only replace `idle`. */
export type PetStatusKind = 'attention' | 'connection' | 'idle' | 'outcome' | 'work'

export interface PetStatus {
  scope: string
  kind?: PetStatusKind
  text: string
  detail?: string
  tone: 'info' | 'wait' | 'error'
  target?: string
  action?: string
  beat?: boolean
}

export interface StatusSession {
  runtimeId: string
  state: ClientSessionState
  target?: string
  label: string
}

interface RecentBeat {
  runtimeId: string
  text: string
  tone: PetStatus['tone']
  /** A finished turn (kept in the outcomes ring); a mid-turn tool failure is not an outcome. */
  final?: boolean
}

export interface PetOutcome {
  runtimeId: string
  text: string
  tone: PetStatus['tone']
  at: number
}

const OUTCOME_LIMIT = 5

/** Finished turns seen by this window since the scope last changed. In-memory only, never durable. */
export const $petOutcomes = atom<PetOutcome[]>([])

export const $petStatus = atom<PetStatus | null>(null)

// Titles and task text are user/model-controlled. Anything that could carry a command, URL, path or
// credential falls back to a neutral word; never use previews, arguments, errors or reasoning text.
export function safePetText(value: string | null | undefined, fallback: string, max = 48): string {
  const text = (value ?? '').replace(/\s+/gu, ' ').trim()
  const secret = /(?:https?:|@|bearer|password|secret|token|api.?key|sk-|gh[pousr]_|[\p{L}\p{N}_-]{24,})/iu

  if (!text || secret.test(text) || /[^\p{L}\p{N} .,_()-]/u.test(text)) {
    return fallback
  }

  const chars = Array.from(text)

  return chars.length > max ? `${chars.slice(0, max - 1).join('')}…` : text
}

export const safePetLabel = (title: string | null | undefined): string => safePetText(title, 'Session')

let source = ''
let sourceGeneration = 0
// States that predate the current connection: shown as "waiting for status", never as live facts.
let retiredStates: Record<string, ClientSessionState> = {}

export function petStatusScope(): string {
  const connection = $connection.get()
  // A legacy remote can lack a registry id. Compare its source privately; never forward URLs/tokens.
  const identity = JSON.stringify([connection?.connectionId, connection?.mode, connection?.wsUrl])

  if (source !== identity) {
    source = identity
    sourceGeneration += 1
  }

  return JSON.stringify([sourceGeneration, normalizeProfileKey($activeGatewayProfile.get())])
}

export function scopedSessions(): StatusSession[] {
  const connection = $connection.get()
  const connectionId = connection?.connectionId ?? LOCAL_CONNECTION_ID
  const profile = normalizeProfileKey($activeGatewayProfile.get())

  // During a route apply, profile and socket must agree before any cached facts are shown.
  if (connection?.profile && normalizeProfileKey(connection.profile) !== profile) {
    return []
  }

  return Object.entries($sessionStates.get()).flatMap(([runtimeId, state]) => {
    const owner = knownOwnerForSession(runtimeId)
    const local = connectionId === LOCAL_CONNECTION_ID && connection?.mode !== 'remote'
    const legacy = !hasRegistryTopology() && !connection?.connectionId

    const matches =
      typeof owner === 'object' && owner !== null
        ? (Boolean(connection?.connectionId) || connection?.mode !== 'remote') &&
          owner.connectionId === connectionId &&
          normalizeProfileKey(owner.profile) === profile
        : (local || legacy) &&
          (typeof owner === 'string' ? normalizeProfileKey(owner) === profile : legacy && profile === 'default')

    if (!matches) {
      return []
    }

    const row = ownerLookupSessionRows().find(
      session =>
        sessionMatchesStoredId(session, state.storedSessionId ?? runtimeId) &&
        normalizeProfileKey(session.profile) === profile &&
        (session.connection_id ?? LOCAL_CONNECTION_ID) === connectionId
    )

    return [{ runtimeId, state, target: row?.id, label: safePetLabel(row?.title) }]
  })
}

/** Scoped sessions whose state belongs to the current connection; empty unless the gateway is open. */
export function liveScopedSessions(): StatusSession[] {
  return $gatewayState.get() === 'open'
    ? scopedSessions().filter(session => session.state !== retiredStates[session.runtimeId])
    : []
}

export function workPhase(session: StatusSession): string {
  const { state, runtimeId } = session

  if ($providerWaitSessions.get()[runtimeId]) {
    return 'Awaiting provider'
  }

  // Only the live stream's structural metadata is inspected; no transcript text or tool payloads.
  const stream = state.streamId ? state.messages.find(message => message.id === state.streamId) : undefined
  const parts = stream?.parts ?? []

  const tools = parts.filter(
    part =>
      part.type === 'tool-call' && part.completedAt === undefined && part.result === undefined && !part.interrupted
  )

  if (tools.length) {
    return tools.length === 1 ? 'Running a tool' : `Running ${tools.length} tools`
  }

  const last = parts.at(-1)

  if (last?.type === 'reasoning' && last.completedAt === undefined) {
    return 'Reviewing'
  }

  return state.awaitingResponse && !state.sawAssistantPayload ? 'Awaiting response' : 'Working'
}

export function needsAttention(session: StatusSession): boolean {
  return (
    session.state.needsInput ||
    Boolean($approvalQueues.get()[session.runtimeId]?.length) ||
    Boolean($clarifyRequests.get()[session.runtimeId])
  )
}

function attentionText(sessions: StatusSession[]): string {
  const approvals = sessions.reduce(
    (count, session) => count + ($approvalQueues.get()[session.runtimeId]?.length ?? 0),
    0
  )

  const questions = sessions.filter(session => $clarifyRequests.get()[session.runtimeId]).length

  const other = sessions.filter(
    session => !$approvalQueues.get()[session.runtimeId]?.length && !$clarifyRequests.get()[session.runtimeId]
  ).length

  return [
    approvals ? `${approvals} approval${approvals === 1 ? '' : 's'} pending` : '',
    questions ? `${questions} question${questions === 1 ? '' : 's'} pending` : '',
    other ? `${other} session${other === 1 ? '' : 's'} need${other === 1 ? 's' : ''} input` : ''
  ]
    .filter(Boolean)
    .join(' · ')
}

function sessionDetail(session: StatusSession, working: StatusSession[]): string | undefined {
  const background = working.filter(item => item.runtimeId !== session.runtimeId).length
  const facts = petTaskFacts(session.runtimeId, session.state.busy)
  // A finished plan is not news once its turn is over; an unfinished one must not read as running.
  const shown = facts && (session.state.busy || facts.unfinished.length) ? facts : null

  const progress = shown ? `${shown.done}/${shown.total} tasks done${session.state.busy ? '' : ' · turn stopped'}` : ''

  return (
    [
      $petShowNames.get() ? session.label : '',
      progress,
      background ? `${background} other session${background === 1 ? '' : 's'} working` : ''
    ]
      .filter(Boolean)
      .join(' · ') || undefined
  )
}

function summarize(scope: string, sessions: StatusSession[], recent: RecentBeat | null): PetStatus {
  if ($gatewayState.get() !== 'open') {
    return {
      scope,
      text: $gatewayState.get() === 'connecting' ? 'Connecting…' : 'Disconnected — open Hermes to reconnect',
      tone: 'info',
      kind: 'connection'
    }
  }

  const attention = sessions.filter(needsAttention)
  const working = sessions.filter(session => session.state.busy && !needsAttention(session))
  const focused = sessions.find(session => session.runtimeId === $activeSessionId.get())

  const selected =
    attention.find(session => session === focused) ??
    attention[0] ??
    sessions.find(session => session.runtimeId === recent?.runtimeId) ??
    (focused?.state.busy ? focused : working[0]) ??
    focused

  if (!selected) {
    return { scope, text: 'Ready', tone: 'info', kind: 'idle' }
  }

  const status: PetStatus = {
    scope,
    text: 'Ready',
    detail: sessionDetail(selected, working),
    kind: 'idle',
    tone: 'info',
    target: selected.target,
    action: 'Open session'
  }

  if (attention.length) {
    return {
      ...status,
      text: attentionText(attention),
      kind: 'attention',
      tone: 'wait',
      action: $approvalQueues.get()[selected.runtimeId]?.length ? 'Open session to review' : 'Open session to respond'
    }
  }

  if (recent?.runtimeId === selected.runtimeId) {
    return { ...status, text: recent.text, tone: recent.tone, kind: 'outcome', beat: true }
  }

  return selected.state.busy ? { ...status, text: workPhase(selected), kind: 'work' } : status
}

function completedBeat(session: StatusSession, before: ClientSessionState | undefined): RecentBeat | null {
  const last = session.state.messages.at(-1)

  if (!before?.busy || last?.role !== 'assistant') {
    return null
  }

  if (
    !session.state.busy &&
    !last.pending &&
    !last.interrupted &&
    last.completedAt !== undefined &&
    last.completedAt !== before.messages.at(-1)?.completedAt
  ) {
    return {
      runtimeId: session.runtimeId,
      text: last.error ? 'Turn failed' : 'Reply ready',
      tone: last.error ? 'error' : 'info',
      final: true
    }
  }

  return toolFailureBeat(session, before)
}

function toolFailureBeat(session: StatusSession, before: ClientSessionState): RecentBeat | null {
  const last = session.state.messages.at(-1)

  if (!last || !session.state.busy || last.id !== session.state.streamId) {
    return null
  }

  // A tool failure is observable even when the agent keeps working. Read metadata only.
  const parts = last.parts

  const prior = before.messages.find(message => message.id === last.id)
  const priorParts = prior?.parts ?? []

  const failed = parts.find(
    part =>
      part.type === 'tool-call' &&
      part.isError &&
      !part.interrupted &&
      part.completedAt !== undefined &&
      !priorParts.some(
        old => old.type === 'tool-call' && old.toolCallId === part.toolCallId && old.completedAt === part.completedAt
      )
  )

  return failed ? { runtimeId: session.runtimeId, text: 'Tool failed — work continues', tone: 'error' } : null
}

let openSession: ((id: string) => void) | null = null

export function setPetStatusOpenHandler(handler: ((id: string) => void) | null): void {
  openSession = handler
}

export function openPetStatusSession(target?: string, scope?: string): void {
  if ($gatewayState.get() !== 'open' || (scope && scope !== petStatusScope())) {
    return
  }

  const id = target ?? $petStatus.get()?.target

  // Revalidate at activation, after removals, scope changes and delayed IPC delivery. Any session in
  // the current scope may be opened (the companion panel lists several); the id must still exist there.
  if (id && scopedSessions().some(session => session.target === id)) {
    openSession?.(id)
  }
}

/** Main renderer owns the summary. The overlay only mirrors this atom over existing IPC. */
export function startPetStatus(): () => void {
  let previous = $sessionStates.get()
  let scope = petStatusScope()
  let active = $activeSessionId.get()
  let gateway = $gatewayState.get()
  let connectionGeneration = sourceGeneration
  let recent: RecentBeat | null = null
  let timer: ReturnType<typeof setTimeout> | undefined

  const sync = () => {
    const nextScope = petStatusScope()
    const states = $sessionStates.get()

    if (connectionGeneration !== sourceGeneration) {
      retiredStates = states
      connectionGeneration = sourceGeneration
    }

    const nextGateway = $gatewayState.get()

    if (scope !== nextScope || active !== $activeSessionId.get() || gateway !== nextGateway) {
      recent = null
      clearTimeout(timer)
      $petActivity.set({})
      clearPetUnread()
      resetPetPluginMessages()
      $petOutcomes.set([])
      previous = states
      scope = nextScope
      active = $activeSessionId.get()
      gateway = nextGateway
    }

    const candidates = nextGateway === 'open' ? scopedSessions() : []
    const sessions = candidates.filter(session => session.state !== retiredStates[session.runtimeId])

    const recentSession = sessions.find(session => session.runtimeId === recent?.runtimeId)

    if (recent && (!recentSession || (recentSession.state.busy && !previous[recent.runtimeId]?.busy))) {
      recent = null
      clearTimeout(timer)
    }

    for (const session of sessions) {
      const beat = completedBeat(session, previous[session.runtimeId])

      if (beat) {
        if (beat.final) {
          $petOutcomes.set(
            [{ runtimeId: beat.runtimeId, text: beat.text, tone: beat.tone, at: Date.now() }, ...$petOutcomes.get()]
              .filter((item, index, all) => all.findIndex(other => other.runtimeId === item.runtimeId) === index)
              .slice(0, OUTCOME_LIMIT)
          )
        }

        recent = beat
        clearTimeout(timer)
        timer = setTimeout(() => {
          recent = null
          sync()
        }, 6000)
      }
    }

    previous = states

    const status =
      candidates.length && !sessions.length
        ? { scope, text: 'Connected — waiting for session status', tone: 'info' as const }
        : summarize(scope, sessions, recent)

    const busy = sessions.some(session => session.state.busy && !needsAttention(session))
    const awaitingInput = sessions.some(needsAttention)

    if ($petActivity.get().busy !== busy || $petActivity.get().awaitingInput !== awaitingInput) {
      setPetActivity({ busy, awaitingInput })
    }

    if (JSON.stringify(status) !== JSON.stringify($petStatus.get())) {
      $petStatus.set(status)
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
    $petShowNames,
    $providerWaitSessions
  ]

  sync()
  const off = stores.map(store => store.listen(sync))

  return () => {
    off.forEach(dispose => dispose())
    retiredStates = {}
    clearTimeout(timer)
    $petOutcomes.set([])
    $petStatus.set(null)
  }
}
