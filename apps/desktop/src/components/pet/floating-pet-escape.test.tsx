import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'

import { setPetInfo } from '@/store/pet'
import {
  $petOverlayActive,
  type PetOverlayBounds,
  type PetOverlayOpenRequest,
  popInPet,
  popOutPet
} from '@/store/pet-overlay'
import * as windows from '@/store/windows'

import { FloatingPet } from './floating-pet'

vi.mock('@/app/gateway/hooks/use-gateway-request', () => ({
  useGatewayRequest: () => ({ requestGateway: vi.fn(async () => null) })
}))
vi.mock('@/themes/context', () => ({ useTheme: () => ({ resolvedMode: 'dark' }) }))
vi.mock('@/components/pet/pet-sprite', () => ({
  PetSprite: () => <canvas aria-label="Boba pet" />,
  roamWalkRow: () => ({ mirror: false, row: undefined })
}))

function pointer(target: HTMLElement, type: string, x: number, y: number) {
  const event = new MouseEvent(type, {
    bubbles: true,
    button: 0,
    clientX: x,
    clientY: y,
    screenX: x + 100,
    screenY: y + 100
  })

  Object.defineProperty(event, 'pointerId', { value: 1 })
  fireEvent(target, event)
}

const petElement = () => screen.getByLabelText('Boba pet').closest('[style*="position: fixed"]') as HTMLElement

async function drop(x: number, y: number, release = 'pointerup') {
  const pet = petElement()
  await act(async () => {
    pointer(pet, 'pointerdown', 116, 116)
    pointer(pet, 'pointermove', x, y)
    pointer(pet, release, x, y)
  })
}

afterEach(() => {
  act(() => {
    popInPet()
    setPetInfo({ enabled: false })
  })
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  localStorage.clear()
  delete (window as { hermesDesktop?: unknown }).hermesDesktop
})

it('hands outside drops to the desktop at their screen location without breaking cancellation or fallback', async () => {
  localStorage.clear()
  vi.stubGlobal('innerWidth', 1024)
  vi.stubGlobal('innerHeight', 768)
  vi.spyOn(windows, 'isSecondaryWindow').mockReturnValue(false)
  Object.defineProperty(HTMLElement.prototype, 'setPointerCapture', { configurable: true, value: vi.fn() })
  Object.defineProperty(HTMLElement.prototype, 'releasePointerCapture', { configurable: true, value: vi.fn() })
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    bottom: 164,
    height: 64,
    left: 100,
    right: 164,
    top: 100,
    width: 64,
    x: 100,
    y: 100,
    toJSON: () => ({})
  } as DOMRect)

  const open = vi.fn(async (request: PetOverlayOpenRequest): Promise<{ ok: boolean; bounds?: PetOverlayBounds }> => ({
    ok: true,
    bounds: request.bounds
  }))

  const api = { open, close: vi.fn(async () => ({ ok: true })), pushState: vi.fn(), onControl: () => () => {} }

  const installApi = () =>
    Object.defineProperty(window, 'hermesDesktop', { configurable: true, value: { petOverlay: api } })

  installApi()
  act(() =>
    setPetInfo({ enabled: true, displayName: 'Boba', frameW: 64, frameH: 64, scale: 1, spritesheetBase64: 'stub' })
  )
  render(
    <MemoryRouter>
      <FloatingPet />
    </MemoryRouter>
  )

  // An older desktop position must not win over a fresh drag-out location.
  localStorage.setItem(
    'hermes.desktop.pet-overlay-bounds.v1',
    JSON.stringify({ x: 4000, y: 4000, width: 240, height: 300 })
  )
  await drop(1100, 400)
  expect(open).toHaveBeenLastCalledWith({ screen: true, bounds: { x: 1096, y: 272, width: 240, height: 300 } })
  expect($petOverlayActive.get()).toBe(true)
  expect(screen.queryByLabelText('Boba pet')).toBeNull()
  expect(localStorage.getItem('hermes.desktop.pet-overlay-active.v1')).toBe('true')
  act(() => popInPet())
  expect(screen.getByLabelText('Boba pet')).toBeTruthy()

  for (const [x, y] of [
    [-20, 300],
    [400, -20],
    [400, 800]
  ]) {
    await drop(x, y)
    expect(open).toHaveBeenLastCalledWith(expect.objectContaining({ screen: true }))
    expect($petOverlayActive.get()).toBe(true)
    act(() => popInPet())
  }

  expect(open).toHaveBeenCalledTimes(4)
  await drop(400, 300)
  await drop(1100, 400, 'pointercancel')
  await drop(1100, 400, 'lostpointercapture')
  expect(open).toHaveBeenCalledTimes(4)

  vi.spyOn(windows, 'isSecondaryWindow').mockReturnValue(true)
  await drop(1100, 400)
  vi.spyOn(windows, 'isSecondaryWindow').mockReturnValue(false)
  delete (window as { hermesDesktop?: unknown }).hermesDesktop
  await drop(1100, 400)
  expect(open).toHaveBeenCalledTimes(4)
  expect(screen.getByLabelText('Boba pet')).toBeTruthy()
  installApi()

  // A rejected native open must leave a usable in-window pet, not hide it.
  const warning = vi.spyOn(console, 'warn').mockImplementation(() => {})
  open.mockRejectedValueOnce(new Error('native open failed'))
  await drop(1100, 400)
  expect($petOverlayActive.get()).toBe(false)
  expect(screen.getByLabelText('Boba pet')).toBeTruthy()
  expect(warning).toHaveBeenCalled()

  // A reply arriving after pop-in cannot resurrect the desktop pet.
  let finish: ((result: { ok: boolean }) => void) | undefined
  open.mockImplementationOnce(
    () =>
      new Promise(resolve => {
        finish = resolve
      })
  )
  await drop(1100, 400)
  act(() => popInPet())
  await act(async () => {
    finish?.({ ok: true })
  })
  expect($petOverlayActive.get()).toBe(false)

  // Existing Shift-click calls still reopen the remembered desktop position.
  const saved = JSON.parse(localStorage.getItem('hermes.desktop.pet-overlay-bounds.v1')!)
  await act(async () => popOutPet({ x: 100, y: 100, width: 64, height: 64 }))
  expect(open).toHaveBeenLastCalledWith({ screen: true, bounds: saved })
})
