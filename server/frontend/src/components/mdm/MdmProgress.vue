<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.10.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: wie weit ein eingeladenes Geraet bei der Anmeldung ist.
     ============================================================================== -->
<template>
  <div v-if="p">
    <span class="badge" :class="PROGRESS[p.level]">{{ p.label }}</span>
    <div v-if="p.step === 'waiting' && p.mailed" class="rmm-muted">E-Mail verschickt {{ fmtAgo(p.mailed) }}</div>
    <div v-if="p.device || p.at" class="rmm-muted">{{ [p.device, p.at && fmtAgo(p.at)].filter(Boolean).join(' · ') }}</div>
    <div v-if="p.text">{{ p.text }}</div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { PROGRESS } from '../../utils/mdm'
import { fmtAgo } from '../../utils/rmm'

const props = defineProps({ row: { type: Object, required: true } })
const p = computed(() => props.row.progress)
</script>
