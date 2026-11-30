<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.11.30.23.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Ein Pruefschritt: Anfrage (ausfuehrbar) oder Befehl zum Kopieren.
     ============================================================================== -->

<template>
  <li class="step">
    <span class="step-no">{{ number }}</span>
    <div class="step-main">
      <p class="step-title">{{ step.title }}</p>

      <RequestRunner v-if="step.request" :request="step.request" :ctx="ctx" class="mt-1.5" />

      <div v-if="step.shell" class="shell">
        <pre>{{ shellText }}</pre>
        <button class="btn btn-ghost btn-sm shell-copy" title="Befehl kopieren" @click="copy">
          <AppIcon :name="copied ? 'check' : 'copy'" :size="14" />
        </button>
      </div>

      <p v-if="step.expect" class="expect">
        <span class="expect-label">Erwartet:</span> {{ expectText }}
      </p>
    </div>
  </li>
</template>

<script setup>
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import RequestRunner from './RequestRunner.vue'
import { fill } from '../utils/serviceCatalog'
import { copyText } from '../utils/httpProbe'

const props = defineProps({
  step: { type: Object, required: true },
  ctx: { type: Object, required: true },
  number: { type: Number, default: 1 },
})

const copied = ref(false)
const shellText = computed(() => fill(props.step.shell, props.ctx))
const expectText = computed(() => fill(props.step.expect, props.ctx))

async function copy() {
  if (await copyText(shellText.value)) {
    copied.value = true
    setTimeout(() => { copied.value = false }, 1500)
  }
}
</script>

<style scoped>
.step {
  display: flex;
  gap: 0.75rem;
  padding: 0.75rem 0;
}

.step + .step {
  border-top: 1px dashed var(--color-border);
}

.step-no {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  border-radius: var(--radius-full);
  background-color: var(--primary-soft);
  color: var(--color-primary);
  font-size: 0.75rem;
  font-weight: 700;
}

.step-main {
  flex: 1;
  min-width: 0;
}

.step-title {
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--color-text-primary);
}

.shell {
  position: relative;
  margin-top: 0.375rem;
}

.shell pre {
  margin: 0;
  padding: 0.625rem 2.5rem 0.625rem 0.75rem;
  border-radius: var(--radius);
  background-color: var(--color-surface);
  border: 1px solid var(--color-border);
  font-family: var(--font-mono);
  font-size: 0.75rem;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--color-text-primary);
}

.shell-copy {
  position: absolute;
  top: 0.25rem;
  right: 0.25rem;
}

.expect {
  margin-top: 0.375rem;
  font-size: 0.8125rem;
  color: var(--color-text-secondary);
}

.expect-label {
  font-weight: 600;
  color: var(--color-text-muted);
}
</style>
