<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.15.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Richtlinien: Liste und Vorlagen.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Richtlinien</h1><p class="page-subtitle">Was auf den Geräten gilt: Code, WLAN, Mail, Einschränkungen, Kiosk. Jede Richtlinie besteht aus Bausteinen und gilt für die Geräte, denen sie zugewiesen ist.</p></div>
      <div v-if="auth.isAdmin" class="rmm-actions"><router-link class="btn btn-primary btn-sm" to="/mdm/policies/new"><AppIcon name="plus" :size="16" /> Für iPhone und iPad</router-link>
        <router-link class="btn btn-primary btn-sm" to="/mdm/policies/new?platform=android"><AppIcon name="plus" :size="16" /> Für Android</router-link></div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <MdmTemplates v-if="auth.isAdmin" kind="profile" :mode="mode" :open="loaded && !rows.length" @used="used" />
    <div class="card"><div class="rmm-table-wrap"><table class="table">
      <thead><tr><th>Richtlinie</th><th>System</th><th>Bausteine</th><th>Gilt für</th><th>Auf den Geräten</th></tr></thead>
      <tbody><tr v-for="p in rows" :key="p.id"><td><router-link :to="`/mdm/policies/${p.id}`"><strong>{{ p.name }}</strong></router-link> <span v-if="!p.enabled" class="badge badge-neutral">aus</span><div class="rmm-muted">{{ p.description }}</div></td>
        <td>{{ SYSTEM[p.platform] }}</td><td>{{ p.sections.map(s => s.title).join(', ') }}</td><td>{{ assignText(p.assignments) }}</td>
        <td><span v-for="(n, s) in p.state" :key="s" class="badge" :class="badge(STATE, s)[0]">{{ n }} {{ badge(STATE, s)[1] }}</span><span v-if="!Object.keys(p.state).length" class="rmm-muted">–</span></td></tr></tbody></table></div>
      <div v-if="loaded && !rows.length" class="empty-state"><p class="empty-state-title">Noch keine Richtlinie.</p><p class="rmm-muted">Am schnellsten geht es mit einer Vorlage von oben.</p></div></div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import MdmTemplates from '../../components/mdm/MdmTemplates.vue'
import { assignText, badge, STATE, SYSTEM } from '../../utils/mdm'

const auth = useAuthStore()
const rows = ref([])
const mode = ref('')
const loaded = ref(false)
const error = ref('')
const notice = ref('')
async function load() {
  try {
    const [list, org] = await Promise.all([auth.api('/api/mdm/profiles'), auth.api('/api/mdm/org')])
    rows.value = list; mode.value = org.settings.mode
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
function used(text) { notice.value = text; load() }
onMounted(load)
</script>
