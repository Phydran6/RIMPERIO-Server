<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Regeln eines Kindes - Zeiten, Apps, Internet, Store
     ============================================================================== -->
<template>
  <form @submit.prevent="save">
    <section class="card fu-gap"><div class="card-header"><h2 class="card-title">Zeiten</h2><button type="button" class="btn btn-ghost btn-sm" @click="copy">Montag für Di–Fr übernehmen</button></div>
      <ul class="fu-days"><li v-for="[key, name] in DAYS" :key="key" :class="{ 'is-off': r.days[key].off }">
        <label class="fu-day"><input type="checkbox" :checked="!r.days[key].off" @change="r.days[key].off = !$event.target.checked" /> {{ name }}</label>
        <span v-if="r.days[key].off" class="rmm-muted">keine Gerätezeit</span>
        <template v-else>
          <span class="fu-span"><input v-model="r.days[key].from" type="time" class="input fu-time" :aria-label="`${name} von`" required /> bis
            <input :value="r.days[key].to === '24:00' ? '' : r.days[key].to" type="time" class="input fu-time" :aria-label="`${name} bis`" @change="r.days[key].to = $event.target.value || '24:00'" /></span>
          <label class="fu-max">höchstens <select v-model="r.days[key].limit" class="select fu-time" :aria-label="`${name}: Höchstzeit`"><option :value="null">keine Grenze</option><option v-for="m in limitsFor(r.days[key].limit)" :key="m" :value="m">{{ fmtMinutes(m) }}</option></select></label></template>
      </li></ul>
      <p class="card-body rmm-muted">Das zweite Feld leer lassen heißt: bis Mitternacht. Die Höchstzeit zählt über Android-Geräte und PCs zusammen. iPhones, iPads und Geräte an der FRITZ!Box melden keine Minuten – dort gelten nur die Uhrzeiten. In den Ferien zählt jeder Tag wie Samstag.</p></section>

    <section class="card fu-gap"><div class="card-header"><h2 class="card-title">Apps und Programme</h2></div><div class="card-body text-sm fu-cols">
      <FamilyList v-model="r.blocked" label="Nie erlaubt" :suggestions="apps" placeholder="App wählen oder Kennung, z. B. steam.exe" hint="Auf Handys die Kennung der App (com.beispiel.app), auf dem PC der Name des Programms." />
      <FamilyList v-model="r.always" label="Immer erlaubt" :suggestions="apps" hint="Gehen auch außerhalb der Gerätezeit. Telefon, Nachrichten und Uhr gehen immer." />
      <FamilyList v-model="r.learning" label="Lern-Apps" :suggestions="apps" hint="Nur diese gehen während der Lernzeit." />
      <div class="fu-limits"><span class="label">Zeit je App am Tag</span>
        <div v-for="(m, name) in r.app_limits" :key="name" class="rmm-actions"><span class="fu-name" :title="name">{{ nameOf(name) }}</span>
          <input v-model.number="r.app_limits[name]" type="number" min="1" max="1440" class="input fu-num" :aria-label="`Minuten für ${nameOf(name)}`" /> Min.
          <button type="button" class="btn-icon" :aria-label="`Grenze für ${nameOf(name)} entfernen`" @click="delete r.app_limits[name]"><AppIcon name="close" :size="15" /></button></div>
        <div class="rmm-actions"><input v-model="limitApp" class="input fu-name" list="fu-apps" aria-label="App für die Zeitgrenze" placeholder="App wählen" @keydown.enter.prevent="addLimit" /><button type="button" class="btn btn-secondary btn-sm" :disabled="!limitApp.trim()" @click="addLimit">Hinzufügen</button></div>
        <datalist id="fu-apps"><option v-for="a in apps" :key="a.id" :value="a.id">{{ a.name }}</option></datalist>
        <span class="rmm-muted">Für Android und PCs.</span></div>
    </div></section>

    <section class="card fu-gap"><div class="card-header"><h2 class="card-title">Neue Apps</h2></div><div class="card-body rmm-form">
      <label>Apps installieren<select v-model="r.store" class="select"><option value="free">erlaubt</option><option value="ask">erst nach Nachfrage</option><option value="off">gar nicht</option></select>
        <span v-if="r.store === 'ask'" class="rmm-muted">Auf Android bleibt eine neue App gesperrt, bis ihr sie erlaubt. Auf dem iPhone geht das nur mit Apples „Kaufanfrage“ in der Familienfreigabe – bitte dort einschalten.</span></label>
      <label>Altersfreigabe<select v-model.number="r.age" class="select"><option :value="0">keine Vorgabe</option><option v-for="a in [4, 9, 12, 17]" :key="a" :value="a">Apps ab {{ a }} Jahren und jünger</option></select><span class="rmm-muted">Gilt für iPhone und iPad. Bei Android stellt ihr das im Play Store des Kindes ein.</span></label>
      <label class="is-wide fu-check"><span><input v-model="r.purchases" type="checkbox" /> Käufe in Apps erlauben</span></label>
    </div></section>

    <section class="card fu-gap"><div class="card-header"><h2 class="card-title">Internet</h2></div><div class="card-body space-y-3 text-sm">
      <div class="rmm-form"><label>Webfilter<select v-model="r.web" class="select"><option value="off">aus</option><option value="adult">Seiten für Erwachsene sperren</option><option value="strict">nur erlaubte Seiten</option></select></label>
        <label>Filter-DNS<input v-model.trim="r.dns" class="input" list="fu-dns" placeholder="leer = keiner" /><datalist id="fu-dns"><option value="family.adguard-dns.com">AdGuard Familie</option><option value="family.cloudflare-dns.com">Cloudflare Familie</option></datalist></label></div>
      <p class="rmm-muted">Ein Filter-DNS sperrt Seiten für Erwachsene auch in anderen Browsern und Apps. Sein Betreiber sieht dafür, welche Seiten aufgerufen werden – ein eigener AdGuard Home oder Pi-hole mit DNS-over-TLS geht genauso. Auf PCs und an der FRITZ!Box wirkt der Webfilter nicht.</p>
      <div class="fu-cols"><FamilyList v-if="r.web === 'strict'" v-model="r.sites_allowed" label="Erlaubte Seiten" placeholder="fragfinn.de" /><FamilyList v-else-if="r.web === 'adult'" v-model="r.sites_blocked" label="Zusätzlich sperren" placeholder="beispiel.de" /></div>
    </div></section>
    <div class="fu-save"><button class="btn btn-primary" :disabled="busy || !dirty">Regeln speichern</button><span v-if="dirty" class="rmm-muted">Noch nicht gespeichert.</span>
      <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p></div>
  </form>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import FamilyList from './FamilyList.vue'
import { DAYS, fmtMinutes } from '../../utils/family'

const props = defineProps({ child: { type: Object, required: true } })
const emit = defineEmits(['saved'])
const auth = useAuthStore()
const clone = v => JSON.parse(JSON.stringify(v))
const r = ref(clone(props.child.rules))
const before = ref(JSON.stringify(props.child.rules))
const apps = ref([])
const limitApp = ref('')
const busy = ref(false)
const error = ref('')
const dirty = computed(() => JSON.stringify(r.value) !== before.value)
defineExpose({ dirty })

const nameOf = id => apps.value.find(a => a.id === id)?.name || id
const limitsFor = now => [...new Set([15, 30, 45, 60, 75, 90, 120, 150, 180, 240, 300, 360, ...(now === null ? [] : [now])])].sort((a, b) => a - b)
function copy() { for (const d of ['tue', 'wed', 'thu', 'fri']) r.value.days[d] = clone(r.value.days.mon) }
function addLimit() {
  const typed = limitApp.value.trim()
  if (!typed) return
  const id = apps.value.find(a => a.name.toLowerCase() === typed.toLowerCase())?.id || typed
  r.value.app_limits[id] ||= 30
  limitApp.value = ''
}
async function save() {
  busy.value = true; error.value = ''
  try {
    const child = await auth.api(`/api/family/children/${props.child.id}/rules`, { method: 'PUT', body: { rules: r.value } })
    r.value = clone(child.rules); before.value = JSON.stringify(child.rules)
    emit('saved', child)
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(async () => { try { apps.value = await auth.api(`/api/family/children/${props.child.id}/apps`) } catch { /* nur Vorschläge */ } })
</script>

<style scoped>
.fu-gap { margin-bottom: 1rem; }
.fu-days li { display: grid; grid-template-columns: 9rem auto 1fr; align-items: center; gap: .5rem 1.5rem; padding: .5rem 1rem; border-top: 1px solid var(--color-border); font-size: .875rem; min-height: 3.5rem; }
.fu-days li:first-child { border-top: 0; }
.fu-day { font-weight: 500; }
.fu-max { color: var(--color-text-secondary); }
@media (max-width: 40rem) { .fu-days li { grid-template-columns: 1fr; } }
.fu-time { width: auto; min-width: 7rem; }
.fu-num { width: 5.5rem; }
.fu-name { flex: 1 1 9rem; width: auto; overflow: hidden; text-overflow: ellipsis; }
.fu-cols { display: grid; gap: 1.25rem; grid-template-columns: repeat(auto-fit, minmax(17rem, 1fr)); }
.fu-limits { display: flex; flex-direction: column; gap: .35rem; }
.fu-check input { width: auto; }
.fu-save { position: sticky; bottom: 0; display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1rem; padding: .75rem 0; background: var(--color-bg); }
.fu-save .rmm-note { margin: 0; }
</style>
