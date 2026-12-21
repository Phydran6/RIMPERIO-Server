<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.21.10.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Claude-Abo: Nutzungslimit wie in der Claude-App
                   (erreicht -> Hinweis mit Zeitpunkt; fast erreicht -> Warnung;
                   sonst optional die Auslastung als Balken; springt eine andere KI ein,
                   nur ein Hinweis, wer bis dahin antwortet).
     ============================================================================== -->

<template>
  <div v-if="usage && (usage.limited || usage.claude_limited || usage.warning || showBar)" class="claude-limit">
    <p v-if="usage.claude_limited && !usage.limited" class="alert alert-info">
      <strong>Claude-Limit erreicht.</strong> {{ usage.message }}
    </p>
    <p v-else-if="usage.limited" class="alert alert-warning">
      <strong>Limit erreicht.</strong>
      {{ usage.message || 'Dein Claude-Nutzungslimit ist erreicht.' }}
    </p>
    <p v-else-if="usage.warning" class="alert alert-info">
      Dein Claude-Nutzungslimit ist bald erreicht<span v-if="usage.utilization != null"> ({{ Math.round(usage.utilization) }} %)</span><span v-if="usage.resets_text"> – es setzt sich {{ usage.resets_text }} zurück</span>.
    </p>
    <div v-if="showBar && usage.utilization != null" class="usage">
      <div class="usage-head">
        <span>Abo-Auslastung{{ kindLabel ? ` (${kindLabel})` : '' }}</span>
        <span>{{ Math.round(usage.utilization) }} %<span v-if="usage.resets_text"> · zurück {{ usage.resets_text }}</span></span>
      </div>
      <div class="usage-bar">
        <div class="usage-fill" :class="{ warn: usage.warning, full: usage.limited }"
             :style="{ width: Math.min(100, Math.max(2, usage.utilization)) + '%' }" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  usage: { type: Object, default: null },
  // In den Einstellungen auch ohne Warnung den Balken zeigen.
  showBar: { type: Boolean, default: false },
})

const kindLabel = computed(() => ({
  five_hour: '5-Stunden-Fenster',
  seven_day: 'Woche',
  weekly: 'Woche',
  seven_day_opus: 'Woche, Opus',
  seven_day_sonnet: 'Woche, Sonnet',
}[props.usage?.kind] || ''))
</script>

<style scoped>
.claude-limit {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}

.usage-head {
  display: flex;
  justify-content: space-between;
  font-size: 0.75rem;
  color: var(--color-text-secondary);
  margin-bottom: 0.25rem;
}

.usage-bar {
  height: 0.5rem;
  border-radius: 999px;
  background-color: var(--color-border);
  overflow: hidden;
}

.usage-fill {
  height: 100%;
  background-color: var(--color-success);
}

.usage-fill.warn {
  background-color: var(--color-warning);
}

.usage-fill.full {
  background-color: var(--color-danger);
}
</style>
