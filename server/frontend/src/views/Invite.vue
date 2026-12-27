<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Einladung als Gast annehmen: Link aus der Mail,
                   eigenes Passwort setzen, danach Zweitfaktor (MfaSetup.vue)
     ============================================================================== -->
<template>
  <div class="cp-page">
    <form class="cp-card" @submit.prevent="save">
      <div class="cp-icon"><AppIcon name="key" :size="22" /></div>
      <h1 class="cp-title">Willkommen bei {{ company }}</h1>

      <p v-if="checking" class="cp-text">Einladung wird geprüft…</p>
      <template v-else-if="!email">
        <p class="cp-error" role="alert">{{ error }}</p>
        <router-link to="/login" class="btn btn-secondary w-full">Zur Anmeldung</router-link>
      </template>
      <template v-else>
        <p class="cp-text">
          Lege hier dein Passwort fest: mindestens {{ minLength }} Zeichen, mit Großbuchstabe und Ziffer.
          Danach richtest du einen Zweitfaktor ein.
        </p>

        <label class="label" for="inv-mail">E-Mail-Adresse (zugleich dein Benutzername)</label>
        <input id="inv-mail" :value="email" class="input" type="email" autocomplete="username" readonly>

        <label class="label" for="inv-new">Neues Passwort</label>
        <input id="inv-new" v-model="next" type="password" class="input" autocomplete="new-password" :minlength="minLength" required>

        <label class="label" for="inv-repeat">Passwort wiederholen</label>
        <input id="inv-repeat" v-model="repeat" type="password" class="input" autocomplete="new-password" required>

        <p v-if="error" class="cp-error" role="alert">{{ error }}</p>
        <button class="btn btn-primary w-full" :disabled="busy">{{ busy ? 'Speichere…' : 'Passwort setzen und anmelden' }}</button>
      </template>
    </form>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useBrandingStore } from '../stores/brandingStore'
import AppIcon from '../components/AppIcon.vue'

const auth = useAuthStore()
const branding = useBrandingStore()
const router = useRouter()
const company = computed(() => branding.config?.company_name || 'RIMPERIO')

const token = window.location.hash.slice(1)
const email = ref('')
const minLength = ref(10)
const next = ref('')
const repeat = ref('')
const error = ref('')
const checking = ref(true)
const busy = ref(false)

async function post(path, body) {
  const res = await fetch(`/api/auth/invite/${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Dieser Link ist unvollständig oder ungültig.')
  }
  return data
}

onMounted(async () => {
  try {
    const data = await post('check', { token })
    minLength.value = data.min_length
    email.value = data.email
  } catch (e) {
    error.value = e.message
  } finally {
    checking.value = false
  }
})

async function save() {
  error.value = ''
  if (next.value !== repeat.value) { error.value = 'Die beiden Passwörter stimmen nicht überein.'; return }
  busy.value = true
  try {
    await post('accept', { token, password: next.value })
  } catch (e) {
    error.value = e.message
    busy.value = false
    return
  }
  // Ab hier gilt das Passwort. Ist schon ein Zweitfaktor eingerichtet (neuer
  // Link nach vergessenem Passwort), geht es über die normale Anmeldung.
  try {
    auth.logout()
    const result = await auth.login(email.value, next.value)
    router.replace(result?.mfa_required ? '/login' : '/')
  } catch {
    router.replace('/login')
  }
}
</script>

<style scoped>
.cp-page { min-height: 100%; display: flex; align-items: center; justify-content: center; padding: 1rem; background: var(--color-bg); }
.cp-card { width: 100%; max-width: 26rem; display: flex; flex-direction: column; gap: .5rem; padding: 1.75rem; border: 1px solid var(--color-border); border-radius: var(--radius-xl); background: var(--color-surface); box-shadow: var(--shadow-lg); }
.cp-icon { width: 2.75rem; height: 2.75rem; display: flex; align-items: center; justify-content: center; border-radius: var(--radius); background: var(--primary-soft); color: var(--color-primary); }
.cp-title { font-size: 1.25rem; font-weight: 700; color: var(--color-text-primary); margin-top: .25rem; }
.cp-text { font-size: .875rem; color: var(--color-text-secondary); margin-bottom: .5rem; }
.cp-error { font-size: .8125rem; color: var(--color-danger); }
.label { margin-top: .25rem; }
</style>
