import { afterEach, describe, expect, it, vi } from 'vitest'

import { clearLocalPet, localGalleryPets, refreshLocalPets, selectLocalPet } from './local-pets'
import { $petInfo, setPetInfo } from './pet'
import { rankedGalleryPets } from './pet-gallery'

const probe = {
  id: 'probe_pet',
  displayName: 'Probe Pet',
  frameW: 16,
  frameH: 16,
  columns: 1,
  stateRows: { idle: 0, wave: 1, run: 2, failed: 3, review: 4, jump: 5, waiting: 6, sleeping: 7 }
}

afterEach(() => {
  clearLocalPet()
  vi.unstubAllGlobals()
})

describe('local pet picker', () => {
  it('searches an IPC skin and keeps its selected atlas visible through backend polling', async () => {
    const atlas = vi.fn(async () => 'cG5n')
    vi.stubGlobal('hermesDesktop', { localPets: { list: async () => ({ pets: [probe], rejected: [] }), atlas } })
    await refreshLocalPets()

    const gallery = localGalleryPets({ active: '', enabled: false, pets: [] })
    expect(rankedGalleryPets(gallery, 'Probe Pet').map(pet => pet.slug)).toEqual(['probe_pet'])
    expect(await selectLocalPet('probe_pet')).toBe(true)
    expect(atlas).toHaveBeenCalledWith('probe_pet')
    expect($petInfo.get()).toMatchObject({ enabled: true, mime: 'image/png', frameW: 16, frameH: 16, scale: 3 })
    expect($petInfo.get().spritesheetBase64).toBe('cG5n')

    setPetInfo({ enabled: false })
    expect($petInfo.get().slug).toBe('probe_pet')
  })
})
