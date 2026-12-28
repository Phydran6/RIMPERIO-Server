// ==============================================================================
// Name:        Module Store
// Kontakt:     Phydran6
// Version:     2026.12.28.21.00.00
// Beschreibung: Module RMM, MDM, LogM - was auf diesem Server eingeschaltet ist
// ==============================================================================
// Der Server liefert unter /api/modules, was laeuft. Menue (navigation.js),
// Seitenwaechter (router) und Uebersicht richten sich danach. Solange nichts
// geladen ist, gilt: alles an.
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useAuthStore } from './auth'

export const ALL_MODULES = ['rmm', 'mdm', 'logs']

export const useModuleStore = defineStore('modules', () => {
  const enabled = ref([...ALL_MODULES])
  const containers = ref(null)
  const loaded = ref(false)

  function take(data) {
    if (Array.isArray(data?.enabled) && data.enabled.length) enabled.value = data.enabled
    if (data?.containers) containers.value = data.containers
  }

  async function load() {
    try {
      take(await useAuthStore().api('/api/modules'))
      loaded.value = true
    } catch { /* gerade nicht erreichbar: alles zeigen, beim naechsten Seitenwechsel erneut fragen */ }
  }

  async function save(names) {
    take(await useAuthStore().api('/api/modules', { method: 'PUT', body: { enabled: names } }))
  }

  /** Laeuft mindestens eines dieser Module? */
  const has = (...names) => names.some(n => enabled.value.includes(n))

  return { enabled, containers, loaded, load, save, has }
})
