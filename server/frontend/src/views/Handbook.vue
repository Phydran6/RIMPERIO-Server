<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.14.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Hilfe -> Handbuch: die komplette Dokumentation
                   (docs/ aus dem Repository) in der Oberflaeche - mit Suche
                   ueber alle Seiten, Bereichen in der linken Leiste und
                   Inhaltsverzeichnis je Seite. Funktioniert ohne Internet:
                   der Inhalt ist in die Oberflaeche eingebaut
                   (src/handbook, scripts/handbook.sh sync).
     ============================================================================== -->
<template>
  <div class="page hb">
    <div class="page-header">
      <div>
        <h1 class="page-title">Handbuch</h1>
        <p class="page-subtitle">Alles zum Nachlesen – Einrichtung, Betrieb, Geräte, Backup, Integrationen. Dieselben Texte wie
          unter <span class="rmm-code">docs/</span> im Repository, passend zur installierten Version.</p>
      </div>
      <router-link to="/about" class="btn btn-secondary btn-sm">Häufige Fragen</router-link>
    </div>

    <div class="hb-layout">
      <aside class="card hb-side">
        <div class="hb-search">
          <AppIcon name="search" :size="15" />
          <input v-model="query" class="input" type="search" placeholder="Im Handbuch suchen …" aria-label="Im Handbuch suchen" />
        </div>
        <nav v-if="!query.trim()" class="hb-nav">
          <section v-for="g in groups" v-show="g.pages.length" :key="g.key">
            <p class="hb-group">{{ g.title }}</p>
            <router-link v-for="p in g.pages" :key="p.slug" :to="'/help/docs/' + p.slug" class="hb-link"
              :class="{ 'is-active': p.slug === slug }">{{ p.title }}</router-link>
          </section>
        </nav>
        <div v-else class="hb-hits">
          <p class="hb-group">{{ hits.length ? `${hits.length}${hits.length >= 40 ? '+' : ''} Treffer` : 'Nichts gefunden' }}</p>
          <router-link v-for="(h, i) in hits" :key="i" :to="'/help/docs/' + h.page.slug + (h.anchor ? '#' + h.anchor : '')"
            class="hb-hit" @click="query = ''">
            <span class="hb-hit-title">{{ h.page.title }}<template v-if="h.heading !== h.page.title"> › {{ h.heading }}</template></span>
            <span class="hb-hit-text">{{ h.snippet }}</span>
          </router-link>
        </div>
      </aside>

      <article class="card hb-doc">
        <div v-if="!page" class="card-body">
          <p>Diese Seite gibt es im Handbuch nicht (mehr).</p>
          <router-link to="/help/docs" class="link">Zur Startseite des Handbuchs</router-link>
        </div>
        <div v-else ref="docEl" class="card-body md" @click="onClick" v-html="rendered.html" />
      </article>

      <aside v-if="toc.length > 2" class="hb-toc">
        <p class="hb-group">Auf dieser Seite</p>
        <a v-for="h in toc" :key="h.id" :href="'#' + h.id" class="hb-toc-link" :class="'is-l' + h.level"
          @click.prevent="jump(h.id)">{{ h.text }}</a>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import { getPage, groups, linkResolver, search } from '../handbook'
import { renderMarkdown } from '../utils/markdown'

const route = useRoute()
const router = useRouter()
const query = ref('')
const docEl = ref(null)

const slug = computed(() => {
  const p = route.params.slug
  return (Array.isArray(p) ? p.join('/') : (p || '')).replace(/\/+$/, '')
})
const page = computed(() => getPage(slug.value))
const rendered = computed(() => (page.value ? renderMarkdown(page.value.text, { resolveLink: linkResolver(page.value.path) })
  : { html: '', headings: [] }))
const toc = computed(() => rendered.value.headings.filter(h => h.level === 2 || h.level === 3))
const hits = computed(() => search(query.value))

function jump(id) {
  const el = docEl.value?.querySelector(`[id="${CSS.escape(id)}"]`)
  if (el) {
    el.scrollIntoView({ behavior: 'smooth', block: 'start' })
    if (route.hash !== '#' + id) router.replace({ hash: '#' + id })
  }
}

function onClick(e) {
  const a = e.target.closest('a[data-internal]')
  if (!a) return
  e.preventDefault()
  const url = new URL(a.getAttribute('href'), window.location.origin)
  if (url.pathname === route.path && url.hash) jump(decodeURIComponent(url.hash.slice(1)))
  else router.push(url.pathname + url.hash)
}

watch(() => [route.path, route.hash], async () => {
  await nextTick()
  if (route.hash) jump(decodeURIComponent(route.hash.slice(1)))
  else docEl.value?.closest('main')?.scrollTo?.({ top: 0 })
  document.title = page.value ? `${page.value.title} · Handbuch` : 'Handbuch'
}, { immediate: true })
</script>

<style scoped>
.hb-layout { display: grid; gap: 1rem; grid-template-columns: 17rem minmax(0, 1fr) 14rem; align-items: start; }
@media (max-width: 1280px) { .hb-layout { grid-template-columns: 15rem minmax(0, 1fr); } .hb-toc { display: none; } }
@media (max-width: 860px) { .hb-layout { grid-template-columns: minmax(0, 1fr); } }
.hb-side { padding: .75rem; position: sticky; top: .5rem; max-height: calc(100vh - 7rem); overflow-y: auto; }
.hb-search { display: flex; align-items: center; gap: .4rem; margin-bottom: .75rem; color: var(--color-text-muted); }
.hb-search .input { flex: 1; min-width: 0; }
.hb-group { font-size: .7rem; text-transform: uppercase; letter-spacing: .04em; color: var(--color-text-muted); margin: .75rem 0 .25rem; }
.hb-nav section:first-child .hb-group { margin-top: 0; }
.hb-link { display: block; padding: .3rem .5rem; border-radius: 6px; font-size: .85rem; color: var(--color-text-secondary); text-decoration: none; }
.hb-link:hover { background: var(--color-surface-elevated); color: var(--color-text-primary); }
.hb-link.is-active { background: var(--color-surface-elevated); color: var(--color-primary); font-weight: 600; }
.hb-hit { display: block; padding: .45rem .5rem; border-radius: 6px; text-decoration: none; }
.hb-hit:hover { background: var(--color-surface-elevated); }
.hb-hit-title { display: block; font-size: .85rem; font-weight: 600; color: var(--color-primary); }
.hb-hit-text { display: block; font-size: .75rem; color: var(--color-text-muted); overflow-wrap: anywhere; }
.hb-doc { min-width: 0; }
.hb-toc { position: sticky; top: .5rem; max-height: calc(100vh - 7rem); overflow-y: auto; }
.hb-toc-link { display: block; font-size: .78rem; padding: .2rem 0; color: var(--color-text-secondary); text-decoration: none; }
.hb-toc-link:hover { color: var(--color-primary); }
.hb-toc-link.is-l3 { padding-left: .75rem; color: var(--color-text-muted); }

/* Inhalt (v-html) */
.md { line-height: 1.6; color: var(--color-text-secondary); overflow-wrap: anywhere; }
.md :deep(h1), .md :deep(h2), .md :deep(h3), .md :deep(h4) { color: var(--color-text-primary); line-height: 1.3; scroll-margin-top: 1rem; }
.md :deep(h1) { font-size: 1.6rem; font-weight: 700; margin: 0 0 1rem; }
.md :deep(h2) { font-size: 1.25rem; font-weight: 700; margin: 2rem 0 .75rem; padding-bottom: .3rem; border-bottom: 1px solid var(--color-border); }
.md :deep(h3) { font-size: 1.05rem; font-weight: 600; margin: 1.5rem 0 .5rem; }
.md :deep(h4), .md :deep(h5), .md :deep(h6) { font-size: .95rem; font-weight: 600; margin: 1.25rem 0 .4rem; }
.md :deep(p) { margin: 0 0 .85rem; }
.md :deep(ul), .md :deep(ol) { margin: 0 0 .85rem; padding-left: 1.4rem; }
.md :deep(ul) { list-style: disc; }
.md :deep(ol) { list-style: decimal; }
.md :deep(li) { margin: .2rem 0; }
.md :deep(li > p) { margin: 0; }
.md :deep(code) { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .85em; padding: .1rem .3rem; border-radius: 4px;
  background: var(--color-surface-elevated); color: var(--color-text-primary); }
.md :deep(pre.md-code) { margin: 0 0 1rem; padding: .75rem 1rem; border-radius: 8px; overflow-x: auto; background: var(--color-surface-elevated);
  border: 1px solid var(--color-border); }
.md :deep(pre.md-code code) { padding: 0; background: none; font-size: .8rem; white-space: pre; overflow-wrap: normal; }
.md :deep(blockquote.md-note) { margin: 0 0 1rem; padding: .6rem 1rem; border-left: 3px solid var(--color-primary); border-radius: 0 8px 8px 0;
  background: var(--color-surface-elevated); }
.md :deep(blockquote.md-note > :last-child) { margin-bottom: 0; }
.md :deep(.md-table) { overflow-x: auto; margin: 0 0 1rem; }
.md :deep(.md-table table) { font-size: .85rem; min-width: 100%; }
.md :deep(.md-table td), .md :deep(.md-table th) { overflow-wrap: normal; vertical-align: top; }
.md :deep(hr) { border: 0; border-top: 1px solid var(--color-border); margin: 1.5rem 0; }
.md :deep(strong) { color: var(--color-text-primary); }
</style>
