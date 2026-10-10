import { atom } from 'nanostores'

import { persistString, storedString } from '@/lib/storage'
import { setLocalPetInfo } from '@/store/pet'
import type { PetGallery } from '@/store/pet-gallery'

// Local pet skins read from <userData>/pets/<id>/{pet.json,atlas.png} — a
// client-only alternative to the gateway petdex gallery (PLAN-ENVOY-B).

export interface LocalPetManifest {
  id: string
  displayName?: string
  frameW: number
  frameH: number
  columns: number
  stateRows: Record<string, number>
}

export interface LocalPetRejected {
  id: string
  reason: string
}

// $localPets: the last successful scan. $localPetsRejected: folders that
// failed validation, for a diagnostics view.
export const $localPets = atom<LocalPetManifest[]>([])
export const $localPetsRejected = atom<LocalPetRejected[]>([])
const LOCAL_PET_KEY = 'hermes.desktop.local-pet.v1'
export const $localPetId = atom<string | null>(storedString(LOCAL_PET_KEY))

/** Re-scan <userData>/pets/ via the main process. No-ops outside Electron. */
export async function refreshLocalPets(): Promise<void> {
  const api = window.hermesDesktop?.localPets

  if (!api) {
    return
  }

  const { pets, rejected } = await api.list()

  $localPets.set(pets)
  $localPetsRejected.set(rejected)

  if ($localPetId.get() && !pets.some(pet => pet.id === $localPetId.get())) {
    clearLocalPet()
  }
}

/** Add verified device skins to the same searchable picker as the petdex. */
export function localGalleryPets(gallery: PetGallery | null): PetGallery {
  const remote = gallery ?? { active: '', enabled: false, pets: [] }
  const selected = $localPetId.get()

  const local = $localPets.get().map(pet => ({
    slug: pet.id,
    displayName: pet.displayName || pet.id,
    installed: true,
    generated: false,
    local: true as const
  }))

  return {
    ...remote,
    active: selected ?? remote.active,
    enabled: selected ? true : remote.enabled,
    pets: [...local, ...remote.pets.filter(pet => !local.some(item => item.slug === pet.slug))]
  }
}

/** Atlas IPC revalidates the file before selection; a removed skin cannot win. */
export async function selectLocalPet(id: string): Promise<boolean> {
  const pet = $localPets.get().find(item => item.id === id)

  if (!pet) {
    return false
  }

  const spritesheetBase64 = await window.hermesDesktop?.localPets?.atlas(id)

  if (!spritesheetBase64) {
    return false
  }

  const rows = Object.entries(pet.stateRows)
    .sort((a, b) => a[1] - b[1])
    .map(([state]) => state)

  setLocalPetInfo({
    enabled: true,
    slug: id,
    displayName: pet.displayName || id,
    mime: 'image/png',
    spritesheetBase64,
    frameW: pet.frameW,
    frameH: pet.frameH,
    framesPerState: pet.columns,
    stateRows: rows,
    // Tiny hand-drawn atlases stay large enough to see and click at launch.
    scale: Math.min(3, Math.max(0.33, 48 / Math.min(pet.frameW, pet.frameH)))
  })
  $localPetId.set(id)
  persistString(LOCAL_PET_KEY, id)

  return true
}

export function clearLocalPet(): void {
  $localPetId.set(null)
  persistString(LOCAL_PET_KEY, null)
  setLocalPetInfo(null)
}

export async function restoreLocalPet(): Promise<void> {
  const id = $localPetId.get()

  if (!id) {
    return
  }

  await refreshLocalPets()

  if (!(await selectLocalPet(id))) {
    clearLocalPet()
  }
}

/** Fetch one local pet's atlas as a data URL, or null if it's gone/invalid. */
export async function localPetAtlasDataUrl(id: string): Promise<string | null> {
  const base64 = await window.hermesDesktop?.localPets?.atlas(id)

  return base64 ? `data:image/png;base64,${base64}` : null
}

/** Preview only the idle cell, never the entire tall animation atlas. */
export async function localPetThumbDataUrl(id: string): Promise<string | null> {
  const pet = $localPets.get().find(item => item.id === id)
  const atlas = pet && (await localPetAtlasDataUrl(id))

  if (!pet || !atlas) {
    return null
  }

  const image = new Image()
  image.src = atlas

  try {
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = pet.frameW
    canvas.height = pet.frameH
    const ctx = canvas.getContext('2d')

    if (!ctx) {
      return null
    }

    ctx.drawImage(
      image,
      0,
      (pet.stateRows.idle ?? 0) * pet.frameH,
      pet.frameW,
      pet.frameH,
      0,
      0,
      pet.frameW,
      pet.frameH
    )

    return canvas.toDataURL('image/png')
  } catch {
    return null
  }
}
