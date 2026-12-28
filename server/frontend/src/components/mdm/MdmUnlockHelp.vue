<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.21.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: Anleitung, wie ein Android-Handy mehr freigibt -
                   am Handy selbst oder einmal mit einem Computer.
     ============================================================================== -->
<template>
  <div class="mu">
    <section v-if="access.level === 'basic'">
      <h3>Alle Einstellungen freischalten</h3>
      <p>Einmal am Handy, danach nie wieder. Nichts wird gelöscht, und es ist kein Eingriff ins System. Die Person am Handy stimmt vorher zu.</p>
      <ol v-if="access.on_phone">
        <li>Am Handy die App „RIMPERIO Verwaltung“ öffnen.</li>
        <li>„Alle Einstellungen freischalten“ antippen und zustimmen.</li>
        <li>Den Schritten folgen. Das Handy muss dafür im WLAN sein, und es dauert ungefähr zwei Minuten.</li>
      </ol>
      <p v-else>Dieses Handy hat Android 11 oder älter. Dort geht es nur einmal mit einem Computer.</p>
    </section>
    <section v-if="access.level !== 'owner'">
      <h3>Volle Verwaltung</h3>
      <p>Für Kinder-Handys und Geräte, die Sie ganz verwalten: dazu Verbote, feste Regeln, WLAN und Bluetooth, Apps ohne Nachfrage und Zurücksetzen aus der Ferne. Das Handy wird dafür nicht zurückgesetzt. Ihre Konten bleiben angemeldet. Ein Arbeitsprofil oder „Sicherer Ordner“ muss aber vorher weg.</p>
      <ol v-if="access.on_phone">
        <li>Am Handy in „RIMPERIO Verwaltung“ auf „{{ access.level === 'basic' ? 'Alle Einstellungen freischalten' : 'Volle Verwaltung einrichten' }}“ tippen.</li>
        <li>„Volle Verwaltung gleich mit einrichten“ ankreuzen und zustimmen.</li>
        <li>Die App pausiert kurz die Apps, zu denen Konten gehören, und weckt sie danach wieder.</li>
      </ol>
    </section>
    <section v-if="missing.length">
      <h3>Am Handy noch erlauben</h3>
      <p>In „RIMPERIO Verwaltung“ unter „Freigaben“ einschalten:</p>
      <ul><li v-for="g in missing" :key="g.key"><strong>{{ g.title }}</strong> <span class="rmm-muted">{{ g.text }}</span></li></ul>
    </section>
    <section v-if="access.level !== 'owner'">
      <h3>Mit einem Computer</h3>
      <p>Am Handy „USB-Debugging“ einschalten, per Kabel verbinden und mit dem Programm „adb“ ausführen:</p>
      <div v-for="c in commands" :key="c.text" class="mu-cmd"><span class="rmm-muted">{{ c.label }}</span><code class="rmm-code">{{ c.text }}</code>
        <button type="button" class="btn btn-ghost btn-sm" @click="copy(c.text)">{{ copied === c.text ? 'Kopiert' : 'Kopieren' }}</button></div>
    </section>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({ access: { type: Object, required: true } })
const copied = ref('')
const missing = computed(() => props.access.grants.filter(g => !g.given))
const commands = computed(() => [
  ...(props.access.level === 'basic' ? [{ label: 'Alle Einstellungen', text: props.access.commands.secure }] : []),
  { label: 'Volle Verwaltung', text: props.access.commands.owner },
])
async function copy(text) { try { await navigator.clipboard.writeText(text); copied.value = text } catch { copied.value = '' } }
</script>

<style scoped>
.mu { display: grid; gap: 1.25rem; border-top: 1px solid var(--color-border); padding-top: 1rem; }
.mu h3 { font-weight: 600; margin-bottom: .25rem; }
.mu ol, .mu ul { margin: .4rem 0 0; padding-left: 1.25rem; }
.mu ol { list-style: decimal; }
.mu ul { list-style: disc; }
.mu li { padding: .1rem 0; }
.mu-cmd { display: flex; flex-wrap: wrap; gap: .25rem .75rem; align-items: center; margin-top: .4rem; }
.mu-cmd code { overflow-wrap: anywhere; }
</style>
