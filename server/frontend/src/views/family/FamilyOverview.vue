<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.22.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Uebersicht - ein Kind je Karte, Schnellknoepfe, Wuensche
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Kindersicherung</h1><p class="page-subtitle">Gerätezeiten, Pausen und Regeln der Kinder – für Handy, Tablet, PC, Konsole und Fernseher.</p></div>
      <button v-if="data?.can_manage && data.children.length" type="button" class="btn btn-primary btn-sm" @click="adding = true"><AppIcon name="plus" :size="16" /> Kind hinzufügen</button></div>
    <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p>
    <template v-if="data">
      <FamilyRequests ref="wishes" @done="load" />
      <div v-if="data.children.length > 1" class="fo-all"><span>Essen ist fertig?</span><FamilyActions @done="data = $event" @error="error = $event" /></div>
      <div class="fo-cards">
        <article v-for="c in data.children" :key="c.id" class="card fo-card">
          <router-link :to="`/family/${c.id}`" class="fo-head"><span class="fo-face" :style="{ background: colorOf(c) }" aria-hidden="true">{{ c.name.charAt(0).toUpperCase() }}</span>
            <span><strong>{{ c.name }}</strong><span class="rmm-muted">{{ nowText(c.now)[2] }}</span></span><span class="badge" :class="nowText(c.now)[0]">{{ nowText(c.now)[1] }}</span></router-link>
          <div v-if="c.devices.length" class="fo-time"><span>Heute {{ fmtMinutes(c.used) }}<template v-if="c.limit !== null"> von {{ fmtMinutes(c.limit) }}</template></span>
            <div v-if="c.limit" class="rmm-bar"><span :class="{ 'is-bad': c.used >= c.limit, 'is-warn': c.used < c.limit && c.used >= c.limit * .8 }" :style="{ width: Math.min(100, c.used / c.limit * 100) + '%' }" /></div></div>
          <p v-else class="rmm-muted">Noch kein Gerät verbunden – die Regeln wirken noch nirgends. <router-link :to="`/family/${c.id}/geraete`">Gerät verbinden</router-link></p>
          <p v-if="problems(c)" class="is-warn fo-problem"><router-link :to="`/family/${c.id}/geraete`">{{ problems(c) === 1 ? 'Ein Gerät braucht' : `${problems(c)} Geräte brauchen` }} Aufmerksamkeit</router-link></p>
          <FamilyActions v-if="c.devices.length" :child="c.id" :now="c.now" full @done="replace" @error="error = $event" />
        </article>
      </div>
      <div v-if="!data.children.length" class="card"><div class="empty-state"><p class="empty-state-title">Noch kein Kind.</p>
        <p class="rmm-muted fo-intro">{{ data.can_manage ? 'Legt ein Kind an und verbindet seine Geräte. Danach stellt ihr Zeiten, Apps und Internet an einer Stelle ein, und es gilt überall.' : 'Ein Admin muss euch erst als Eltern eintragen.' }}</p>
        <button v-if="data.can_manage" type="button" class="btn btn-primary" @click="adding = true">Kind hinzufügen</button></div></div>
    </template>
    <FamilyChildDialog v-if="adding" @close="adding = false" @saved="c => router.push(`/family/${c.id}/geraete`)" />
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import FamilyActions from '../../components/family/FamilyActions.vue'
import FamilyChildDialog from '../../components/family/FamilyChildDialog.vue'
import FamilyRequests from '../../components/family/FamilyRequests.vue'
import { colorOf, fmtMinutes, nowText } from '../../utils/family'
import { every } from '../../utils/poll'

const auth = useAuthStore()
const router = useRouter()
const data = ref(null)
const wishes = ref(null)
const adding = ref(false)
const error = ref('')
let timer
const problems = c => c.devices.filter(d => d.problem).length
const replace = child => { error.value = ''; data.value.children = data.value.children.map(c => c.id === child.id ? child : c) }
async function load() {
  try { data.value = await auth.api('/api/family'); error.value = '' } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = every(() => Promise.all([load(), wishes.value?.load()]), 30000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.fo-all { display: flex; flex-wrap: wrap; gap: .5rem 1rem; align-items: center; margin-bottom: 1rem; }
.fo-cards { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fill, minmax(min(100%, 23rem), 1fr)); }
.fo-card { padding: 1rem; display: flex; flex-direction: column; gap: .75rem; }
.fo-head { display: flex; align-items: center; gap: .75rem; }
.fo-head > span:nth-child(2) { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.fo-face { width: 2.75rem; height: 2.75rem; flex: none; border-radius: 9999px; color: #fff; font-weight: 600; font-size: 1.1rem; display: grid; place-items: center; }
.fo-time { font-size: .875rem; display: flex; flex-direction: column; gap: .35rem; }
.fo-problem { font-size: .8125rem; }
.fo-problem a { text-decoration: underline; }
.fo-card > :last-child { margin-top: auto; }
.fo-intro { max-width: 32rem; margin: .5rem auto 1rem; }
</style>
