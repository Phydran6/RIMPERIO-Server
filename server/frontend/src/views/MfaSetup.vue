<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Zweitfaktor einrichten, bevor ein Gast irgendetwas
                   sieht (der Server verlangt ihn, app/guests.py)
     ============================================================================== -->
<template>
  <div class="cp-page">
    <div class="cp-card">
      <div class="cp-icon"><AppIcon name="shield" :size="22" /></div>
      <h1 class="cp-title">Zweitfaktor einrichten</h1>
      <p class="cp-text">
        Gastzugänge brauchen einen Zweitfaktor. Du brauchst dafür eine Authenticator-App auf dem Handy.
        Sichere danach die Backup-Codes und gehe auf „Weiter“.
      </p>
      <MfaSettings @enabled="active = true" />
      <p v-if="error" class="cp-error" role="alert">{{ error }}</p>
      <button v-if="active" class="btn btn-primary w-full" :disabled="busy" @click="proceed">Weiter</button>
      <button type="button" class="btn btn-ghost w-full" @click="logout">Abmelden</button>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import MfaSettings from '../components/MfaSettings.vue'

const auth = useAuthStore()
const router = useRouter()
const error = ref('')
const busy = ref(false)
const active = ref(false)

async function proceed() {
  error.value = ''
  busy.value = true
  try {
    await auth.fetchUser()
    if (auth.needsMfaSetup) error.value = 'Der Zweitfaktor ist noch nicht aktiv.'
    else router.replace('/')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

function logout() {
  auth.logout()
  router.replace('/login')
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
