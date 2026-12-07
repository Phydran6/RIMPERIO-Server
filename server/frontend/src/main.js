// Changelog: docs/changelog/frontend.md
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import i18n from './i18n'
import safeUrl from './utils/safeUrl'
import './assets/css/main.css'

// Weboberflaeche einer FRITZ!Box (Backend: app/fritzweb.py). Die Seiten der Box
// laufen unter /api/fritzbox/web/<sitzung>/. Springt eine Seite der Box doch
// einmal auf eine Adresse ohne diesen Pfad (/index.lua, /?lp=…), landet sie hier
// - dann zurueck in die Sitzung dieses Fensters statt in RIMPERIO.
try {
  const boxWeb = sessionStorage.getItem('rimperioFritzWeb')
  const { pathname, search, hash } = window.location
  if (boxWeb && boxWeb.startsWith('/api/fritzbox/web/') && !pathname.startsWith('/api/') &&
      (/\.(lua|html?)$/.test(pathname) || /[?&](sid|lp)=/.test(search))) {
    window.location.replace(boxWeb + pathname.replace(/^\/+/, '') + search + hash)
  }
} catch { /* ohne sessionStorage */ }

// i18n als Plugin: damit steht `$t` auch in Vorlagen bereit, die es nicht
// eigens importieren. Siehe src/i18n/index.js.
createApp(App).use(createPinia()).use(router).use(i18n).use(safeUrl).mount('#app')
