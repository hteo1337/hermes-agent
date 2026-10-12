import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it, vi } from 'vitest'

import { usePetBridge } from '@/app/contrib/hooks/use-pet-bridge'
import { PetOverlayApp } from '@/app/pet-overlay/pet-overlay-app'
import { createClientSessionState } from '@/lib/chat-runtime'
import { setPetInfo } from '@/store/pet'
import {
  $petCompanion,
  $petRedact,
  $petStale,
  buildPetCompanion,
  PET_REVIEW_PROMPT,
  requestPetReview
} from '@/store/pet-companion'
import { setPetShowNames, setPetWatching } from '@/store/pet-companion-prefs'
import { initPetOverlayBridge, popInPet, popOutPet } from '@/store/pet-overlay'
import { mirrorPetPluginMessages, resetPetPluginMessages } from '@/store/pet-plugin-messages'
import { openPetStatusSession } from '@/store/pet-status'
import { $activeGatewayProfile } from '@/store/profile'
import { clearApprovalRequest, setApprovalRequest } from '@/store/prompts'
import { $activeSessionId, $gatewayState, $sessions } from '@/store/session'
import { clearAllSessionStates, dropSessionState, publishSessionState } from '@/store/session-states'
import { clearActiveSessionTodos, clearAllSessionTodos, setSessionTodos } from '@/store/todos'

import { FloatingPet } from './floating-pet'
import { expandedOverlayRect } from './pet-companion-geometry'

vi.mock('@/app/gateway/hooks/use-gateway-request', () => ({
  useGatewayRequest: () => ({ requestGateway: vi.fn(async () => null) })
}))
vi.mock('@/themes/context', () => ({ useTheme: () => ({ resolvedMode: 'dark' }) }))
vi.mock('@/components/pet/pet-sprite', () => ({
  PetSprite: () => <canvas aria-label="Boba pet" />,
  roamWalkRow: () => ({ mirror: false, row: undefined })
}))

type Packet = Record<string, unknown>

// Everything below is a SYNTHETIC fixture: invented sessions, titles and task text driven through the real
// stores, bridge, overlay and panel. No real session, transcript, credential or backend is read.
it('shows scoped work in an expandable panel, keeps unfinished tasks honest, and refuses unsafe review dispatch', async () => {
  vi.useFakeTimers()
  localStorage.clear()
  Object.defineProperty(HTMLElement.prototype, 'setPointerCapture', { configurable: true, value: vi.fn() })
  Object.defineProperty(HTMLElement.prototype, 'releasePointerCapture', { configurable: true, value: vi.fn() })

  for (const [key, value] of [
    ['outerWidth', 240],
    ['outerHeight', 300],
    ['screenX', 500],
    ['screenY', 400]
  ] as const) {
    Object.defineProperty(window, key, { configurable: true, value })
  }

  const resume = vi.fn()
  const submit = vi.fn()
  let onState: ((packet: Packet) => void) | undefined
  let onControl: ((payload: Packet) => void) | undefined

  const api = {
    close: vi.fn(async () => ({ ok: true })),
    control: vi.fn(),
    onControl: (cb: (payload: Packet) => void) => {
      onControl = cb

      return () => {}
    },
    onState: (cb: (packet: Packet) => void) => {
      onState = cb

      return () => {}
    },
    open: vi.fn(async (request: { bounds: unknown }) => ({ bounds: request.bounds, ok: true })),
    pushState: vi.fn(),
    setBounds: vi.fn(),
    setFocusable: vi.fn(),
    setIgnoreMouse: vi.fn()
  }

  Object.defineProperty(window, 'hermesDesktop', { configurable: true, value: { petOverlay: api } })

  const sent = () => api.pushState.mock.calls.map(call => call[0] as Packet)

  const lastFull = () =>
    sent()
      .filter(packet => 'info' in packet)
      .at(-1) as Packet

  const tick = (ms = 200) => act(() => void vi.advanceTimersByTime(ms))
  const companion = () => $petCompanion.get()!
  const control = (payload: Packet) => act(() => onControl?.(payload))

  function Surface() {
    usePetBridge({ requestGateway: vi.fn(), resumeSession: resume, submitText: submit })

    return null
  }

  clearAllSessionStates()
  setPetShowNames(false)
  setPetWatching(false)
  $gatewayState.set('open')
  $sessions.set([
    { id: 'work', title: 'Fix billing', profile: 'default' } as never,
    { id: 'run', title: 'api_key unsafe-label', profile: 'default' } as never,
    { id: 'wait', title: 'Review changes', profile: 'default' } as never
  ])
  $activeSessionId.set('run-runtime')
  setPetInfo({ enabled: true, displayName: 'Boba', frameW: 64, frameH: 64, scale: 1, spritesheetBase64: 'stub' })

  const unfinished = [
    { id: 'a', content: 'Draft plan', status: 'completed' },
    { id: 'b', content: 'Write tests', status: 'in_progress' },
    { id: 'c', content: 'Run rm -rf /tmp/x', status: 'pending' }
  ] as const

  publishSessionState('work-runtime', createClientSessionState('work'))
  publishSessionState('run-runtime', {
    ...createClientSessionState('run'),
    busy: true,
    messages: [
      {
        id: 'live',
        parts: [{ type: 'tool-call', toolName: 'terminal', toolCallId: 't', args: {}, argsText: '{}' }],
        role: 'assistant'
      } as never
    ],
    streamId: 'live'
  })
  publishSessionState('wait-runtime', { ...createClientSessionState('wait'), needsInput: true })
  setApprovalRequest({ sessionId: 'wait-runtime', requestId: 'approve', command: 'private', description: 'private' })
  // The turn stopped with work left: the live list is dropped, only the revisioned snapshot remains.
  setSessionTodos('work-runtime', [...unfinished], 3)
  clearActiveSessionTodos('work-runtime')

  const surface = render(<Surface />)
  const offBridge = initPetOverlayBridge()
  let overlay: ReturnType<typeof render> | undefined

  try {
    tick()

    // --- Privacy default, retained unfinished work, bounded cards -------------------------------------
    const first = companion()
    expect(first.names).toBe(false)
    expect(first.counts).toEqual({ attention: 1, stopped: 1, working: 1 })
    expect(first.needs.cards.map(card => [card.label, card.phase])).toEqual([['Session 3', 'Approval pending']])
    expect(first.work.cards.map(card => [card.label, card.phase])).toEqual([
      ['Session 2', 'Running a tool'],
      ['Session 1', 'Unfinished · turn stopped']
    ])
    expect(first.work.cards[1].tasks).toMatchObject({ done: 1, total: 3, unfinished: 2, source: 'snapshot', items: [] })
    expect(first.work.cards[1].review).toEqual({ revision: 3 })
    expect(JSON.stringify(first)).not.toMatch(/Fix billing|Draft plan|Write tests|rm -rf|Review changes|private/)

    for (const n of [1, 2, 3, 4, 5]) {
      publishSessionState(`n${n}-runtime`, { ...createClientSessionState(`n${n}`), needsInput: true })
    }

    tick()
    expect(companion().needs).toMatchObject({ hidden: 2, total: 6 })
    expect(companion().needs.cards).toHaveLength(4)

    for (const n of [1, 2, 3, 4, 5]) {
      dropSessionState(`n${n}-runtime`)
    }

    // --- Older-shell compatibility: no partial packet before the version-ready handshake ---------------
    await act(async () => popOutPet({ height: 64, width: 64, x: 100, y: 100 }))
    tick(5000)
    expect(sent().every(packet => 'info' in packet)).toBe(true)
    control({ type: 'ready' }) // a shipped overlay announces no protocol
    tick(5000)
    expect(sent().every(packet => 'info' in packet)).toBe(true)
    control({ companion: 1, type: 'ready' })
    tick(5000)
    expect(sent().filter(packet => !('info' in packet))).toEqual([
      { epoch: companion().epoch, kind: 'heartbeat', seq: companion().seq }
    ])

    // --- Names on: labels and task text are sanitized and bounded ---------------------------------------
    control({ show: true, type: 'set-names' })
    tick()
    expect(companion().work.cards[1]).toMatchObject({ label: 'Fix billing' })
    expect(companion().work.cards[0].label).toBe('Session 2') // unsafe title never leaves the renderer
    expect(companion().work.cards[1].tasks?.items).toEqual([
      { active: true, label: 'Write tests' },
      { active: false, label: 'Task' }
    ])
    expect(JSON.stringify(companion())).not.toMatch(/rm -rf|private|api_key/)

    // --- Native overlay: expand, focus, click-through, stale, local redaction, Escape -------------------
    overlay = render(<PetOverlayApp />)
    expect(api.control).toHaveBeenCalledWith({ companion: 1, type: 'ready' })
    act(() => onState?.(lastFull()))
    mirrorPetPluginMessages([
      { pluginId: 'p', pluginName: 'P', text: 'chatter', tone: 'info', expiresAt: Date.now() + 60000 } as never
    ])

    expect(screen.getByText('1 approval pending')).toBeTruthy() // attention outranks work in the bubble
    expect(screen.queryByText('chatter')).toBeNull() // personality never displaces real status

    fireEvent.click(screen.getByRole('button', { name: 'Work panel, 1 needs you' }))
    expect(api.setBounds).toHaveBeenLastCalledWith(expandedOverlayRect({ height: 300, width: 240, x: 500, y: 400 }))
    expect(api.setFocusable).toHaveBeenLastCalledWith(true)
    tick(20)

    const panel = screen.getByRole('region', { name: 'Work panel' })
    expect(panel.ownerDocument.activeElement).toBe(panel)

    const stopped = panel.querySelectorAll<HTMLElement>('[data-slot="pet-companion-card"]')[2]
    expect(within(stopped).getByText('Unfinished · turn stopped')).toBeTruthy()
    expect(within(stopped).getByText('1/3 tasks done · 2 unfinished · last known list')).toBeTruthy()
    expect(within(stopped).queryByText(/running/i)).toBeNull() // never described as currently running
    expect(within(panel).getByText('Fix billing')).toBeTruthy()
    expect(
      within(panel).getByText('Answer these in the session itself. Approvals are never available here.')
    ).toBeTruthy()
    expect(within(panel).queryByRole('button', { name: /approve/i })).toBeNull()

    fireEvent.click(within(stopped).getByRole('button', { name: 'Open session' }))
    expect(api.control).toHaveBeenLastCalledWith({ scope: companion().scope, sessionId: 'work', type: 'open-app' })

    // The publisher goes quiet: details can still be hidden and the panel closed; actions pause.
    tick(16000)
    expect($petStale.get()).toBe(true)
    expect(within(panel).getByText(/Status may be out of date/)).toBeTruthy()

    for (const name of ['Open session', 'Ask agent to review', 'Show names']) {
      for (const el of within(panel).queryAllByRole('button', { name })) {
        expect((el as HTMLButtonElement).disabled).toBe(name === 'Show names' ? false : true)
      }
    }

    expect((within(panel).getByRole('button', { name: 'Close work panel' }) as HTMLButtonElement).disabled).toBe(false)
    fireEvent.click(within(panel).getByRole('button', { name: 'Hide names' }))
    expect($petRedact.get()).toBe(true)
    expect(api.control).toHaveBeenLastCalledWith({ show: false, type: 'set-names' })
    expect(within(panel).queryByText('Fix billing')).toBeNull()
    expect(within(panel).getByText('Session 1')).toBeTruthy()
    expect((within(panel).getByRole('button', { name: 'Show names' }) as HTMLButtonElement).disabled).toBe(true)

    // A heartbeat naming a snapshot we never applied asks for a resync; a matching one clears stale.
    api.control.mockClear()
    act(() => onState?.({ epoch: companion().epoch, kind: 'heartbeat', seq: companion().seq + 1 }))
    expect(api.control).toHaveBeenCalledWith({ companion: 1, type: 'ready' })
    act(() => onState?.({ epoch: companion().epoch, kind: 'heartbeat', seq: companion().seq }))
    expect($petStale.get()).toBe(false)

    // Escape closes exactly the panel and restores the exact collapsed geometry.
    fireEvent.keyDown(panel, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Work panel' })).toBeNull()
    expect(api.setBounds).toHaveBeenLastCalledWith({ height: 300, width: 240, x: 500, y: 400 })
    expect(api.setFocusable).toHaveBeenLastCalledWith(false)
    overlay.unmount()
    overlay = undefined

    // --- Explicit navigation: any scoped session, never a removed or out-of-scope one ----------------------
    const scope = companion().scope
    openPetStatusSession('ghost', scope)
    openPetStatusSession('wait', 'other-scope')
    expect(resume).not.toHaveBeenCalled()
    openPetStatusSession('wait', scope)
    expect(resume).toHaveBeenCalledWith('wait')

    // --- Ask agent: exact routing, no staged attachments, revalidated right before submit ----------------
    const accept = (identity: { runtimeSessionId: string; storedSessionId: null | string } | null, result = true) =>
      submit.mockImplementationOnce(async (_text: string, options: { onAccepted: (i: unknown) => void }) => {
        if (identity) {
          options.onAccepted(identity)
        }

        return result
      })

    const review = (target = 'work', revision = 3, at = scope) => requestPetReview({ revision, scope: at, target })
    const notice = () => (tick(), companion().notice?.text)

    expect(await review('work', 2)).toBe(false) // task list changed since it was shown
    expect(notice()).toMatch(/task list changed/)
    expect(await review('work', 3, 'other-scope')).toBe(false)
    expect(await review('wait')).toBe(false) // waiting on the user
    expect(await review('run')).toBe(false) // turn running
    expect(await review('ghost')).toBe(false) // removed
    expect(submit).not.toHaveBeenCalled()

    accept({ runtimeSessionId: 'work-runtime', storedSessionId: 'work' })
    const ok = review()
    expect(await review()).toBe(false) // single-flight / debounce
    expect(await ok).toBe(true)
    expect(submit).toHaveBeenCalledTimes(1)
    expect(submit).toHaveBeenCalledWith(
      PET_REVIEW_PROMPT,
      expect.objectContaining({ attachments: [], sessionId: 'work-runtime', storedSessionId: 'work' })
    )
    expect(notice()).toMatch(/Asked the agent/)

    tick(3100)
    accept(null) // accepted, but no identity: not certified
    expect(await review()).toBe(false)
    expect(notice()).toMatch(/could not confirm which session/)

    tick(3100)
    accept({ runtimeSessionId: 'work-runtime', storedSessionId: null }) // ownership proven via runtime
    expect(await review()).toBe(true)
    tick(3100)
    accept({ runtimeSessionId: 'wait-runtime', storedSessionId: null }) // a different session's runtime
    expect(await review()).toBe(false)
    expect(notice()).toMatch(/different session/)

    // A reply that lands after a scope change posts nothing for the new scope.
    tick(7000)
    let finish: ((value: boolean) => void) | undefined
    submit.mockImplementationOnce(
      (_text: string, options: { onAccepted: (i: unknown) => void }) =>
        new Promise<boolean>(resolve => {
          finish = value => {
            options.onAccepted({ runtimeSessionId: 'work-runtime', storedSessionId: 'work' })
            resolve(value)
          }
        })
    )
    tick(3100)
    const late = review()
    act(() => $activeGatewayProfile.set('other'))
    finish?.(true)
    await late
    act(() => $activeGatewayProfile.set('default'))
    expect(buildPetCompanion().notice).toBeUndefined()

    // --- Gateway states that all mean "down" coalesce into one snapshot ------------------------------------
    act(() => $gatewayState.set('idle'))
    tick()
    const down = companion()
    expect(down.context.state).toBe('down')
    act(() => $gatewayState.set('closed'))
    tick()
    expect(companion().seq).toBe(down.seq)
    act(() => $gatewayState.set('open'))
    tick()

    // --- In-window pet shares the same panel and the same Escape rule -------------------------------------
    act(() => popInPet())

    const inWindow = render(
      <MemoryRouter>
        <FloatingPet />
      </MemoryRouter>
    )

    fireEvent.click(screen.getByRole('button', { name: /Work panel/ }))
    const inPanel = screen.getByRole('region', { name: 'Work panel' })
    fireEvent.keyDown(inPanel, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'Work panel' })).toBeNull()
    inWindow.unmount()
  } finally {
    overlay?.unmount()
    surface.unmount()
    offBridge()
    cleanup()
    popInPet()
    clearApprovalRequest()
    clearAllSessionTodos()
    clearAllSessionStates()
    resetPetPluginMessages()
    setPetShowNames(false)
    setPetWatching(false)
    setPetInfo({ enabled: false })
    $petRedact.set(false)
    $petStale.set(false)
    $sessions.set([])
    $activeSessionId.set(null)
    $gatewayState.set('idle')
    $activeGatewayProfile.set('default')
    delete (window as { hermesDesktop?: unknown }).hermesDesktop
    localStorage.clear()
    vi.useRealTimers()
  }
})
