// ---------------------------------------------------------------------------
// Datei:        docs/brand/make-ico.mjs
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Macht aus einem PNG eine .ico-Datei mit allen Größen, die
//               Windows braucht: 16, 20, 24, 32, 40, 48, 64 und 256 px. So ist
//               das Logo im Infobereich (Tray), im Startmenü, im Explorer und
//               unter „Apps & Features“ scharf statt verwaschen hochgerechnet.
//
//               Reines Node ohne Abhängigkeiten: PNG lesen (8 bit, RGB/RGBA,
//               ohne Interlacing), mit Flächenmittel verkleinern (Alpha
//               vormultipliziert, keine dunklen Ränder), bis 64 px als BMP-
//               Eintrag, 256 px als PNG-Eintrag (Vista+).
//
// Aufruf:  node docs/brand/make-ico.mjs docs/brand/rimperio-icon.png agent/internal/brand/rimperio.ico
// ---------------------------------------------------------------------------
import { readFileSync, writeFileSync } from 'node:fs'
import { inflateSync, deflateSync } from 'node:zlib'

const SIZES = [16, 20, 24, 32, 40, 48, 64, 256]

const [, , input, output = 'icon.ico'] = process.argv
if (!input) {
  console.error('Nutzung: node docs/brand/make-ico.mjs <input.png> [output.ico]')
  process.exit(1)
}

// --- PNG lesen ---------------------------------------------------------------
function decodePng(buf) {
  if (buf.readUInt32BE(0) !== 0x89504e47) throw new Error('keine PNG-Datei')
  let pos = 8, w = 0, h = 0, depth = 0, ctype = 0, interlace = 0
  const idat = []
  while (pos < buf.length) {
    const len = buf.readUInt32BE(pos)
    const type = buf.toString('latin1', pos + 4, pos + 8)
    const data = buf.subarray(pos + 8, pos + 8 + len)
    if (type === 'IHDR') {
      w = data.readUInt32BE(0); h = data.readUInt32BE(4)
      depth = data[8]; ctype = data[9]; interlace = data[12]
    } else if (type === 'IDAT') idat.push(data)
    else if (type === 'IEND') break
    pos += 12 + len
  }
  if (depth !== 8 || (ctype !== 6 && ctype !== 2) || interlace !== 0) {
    throw new Error(`PNG-Format nicht unterstützt (Tiefe ${depth}, Farbtyp ${ctype}, Interlace ${interlace}) — bitte 8-bit RGB/RGBA ohne Interlacing`)
  }
  const bpp = ctype === 6 ? 4 : 3
  const raw = inflateSync(Buffer.concat(idat))
  const stride = w * bpp
  const px = Buffer.alloc(w * h * bpp)
  for (let y = 0; y < h; y++) {
    const f = raw[y * (stride + 1)]
    const line = raw.subarray(y * (stride + 1) + 1, (y + 1) * (stride + 1))
    const out = px.subarray(y * stride, (y + 1) * stride)
    const prev = y > 0 ? px.subarray((y - 1) * stride, y * stride) : null
    for (let i = 0; i < stride; i++) {
      const a = i >= bpp ? out[i - bpp] : 0
      const b = prev ? prev[i] : 0
      const c = prev && i >= bpp ? prev[i - bpp] : 0
      let v = line[i]
      if (f === 1) v += a
      else if (f === 2) v += b
      else if (f === 3) v += (a + b) >> 1
      else if (f === 4) {
        const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c)
        v += pa <= pb && pa <= pc ? a : pb <= pc ? b : c
      }
      out[i] = v & 0xff
    }
  }
  // Immer RGBA zurückgeben.
  if (bpp === 4) return { w, h, px }
  const rgba = Buffer.alloc(w * h * 4)
  for (let i = 0, j = 0; i < px.length; i += 3, j += 4) {
    rgba[j] = px[i]; rgba[j + 1] = px[i + 1]; rgba[j + 2] = px[i + 2]; rgba[j + 3] = 255
  }
  return { w, h, px: rgba }
}

// --- PNG schreiben -------------------------------------------------------------
const CRC = new Int32Array(256).map((_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c
})
function crc32(buf) {
  let c = -1
  for (const b of buf) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8)
  return (c ^ -1) >>> 0
}
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length)
  const td = Buffer.concat([Buffer.from(type, 'latin1'), data])
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td))
  return Buffer.concat([len, td, crc])
}
function encodePng({ w, h, px }) {
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4)
  ihdr[8] = 8; ihdr[9] = 6 // 8 bit RGBA
  const raw = Buffer.alloc(h * (w * 4 + 1))
  for (let y = 0; y < h; y++) px.copy(raw, y * (w * 4 + 1) + 1, y * w * 4, (y + 1) * w * 4)
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr), chunk('IDAT', deflateSync(raw, { level: 9 })), chunk('IEND', Buffer.alloc(0)),
  ])
}

// --- Verkleinern (Flächenmittel, Alpha vormultipliziert) ----------------------
function resize(img, size) {
  if (img.w === size && img.h === size) return img
  const { w, h, px } = img
  const out = Buffer.alloc(size * size * 4)
  const sx = w / size, sy = h / size
  for (let oy = 0; oy < size; oy++) {
    const y0 = oy * sy, y1 = y0 + sy
    for (let ox = 0; ox < size; ox++) {
      const x0 = ox * sx, x1 = x0 + sx
      let r = 0, g = 0, b = 0, a = 0, wsum = 0
      for (let y = Math.floor(y0); y < Math.min(Math.ceil(y1), h); y++) {
        const wy = Math.min(y + 1, y1) - Math.max(y, y0)
        for (let x = Math.floor(x0); x < Math.min(Math.ceil(x1), w); x++) {
          const wgt = wy * (Math.min(x + 1, x1) - Math.max(x, x0))
          const i = (y * w + x) * 4, al = px[i + 3] / 255
          r += px[i] * al * wgt; g += px[i + 1] * al * wgt; b += px[i + 2] * al * wgt
          a += al * wgt; wsum += wgt
        }
      }
      const o = (oy * size + ox) * 4
      if (a > 0) {
        out[o] = Math.round(r / a); out[o + 1] = Math.round(g / a); out[o + 2] = Math.round(b / a)
      }
      out[o + 3] = Math.round((a / wsum) * 255)
    }
  }
  return { w: size, h: size, px: out }
}

// --- ICO-Eintrag als BMP (32 bit BGRA, von unten nach oben, leere AND-Maske) --
function encodeBmp({ w, h, px }) {
  const hdr = Buffer.alloc(40)
  hdr.writeUInt32LE(40, 0); hdr.writeInt32LE(w, 4); hdr.writeInt32LE(h * 2, 8)
  hdr.writeUInt16LE(1, 12); hdr.writeUInt16LE(32, 14)
  hdr.writeUInt32LE(w * h * 4, 20)
  const bgra = Buffer.alloc(w * h * 4)
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const s = ((h - 1 - y) * w + x) * 4, d = (y * w + x) * 4
      bgra[d] = px[s + 2]; bgra[d + 1] = px[s + 1]; bgra[d + 2] = px[s]; bgra[d + 3] = px[s + 3]
    }
  }
  const mask = Buffer.alloc((((w + 31) >> 5) << 2) * h)
  return Buffer.concat([hdr, bgra, mask])
}

// --- zusammensetzen ----------------------------------------------------------
const src = decodePng(readFileSync(input))
if (src.w !== src.h) console.warn(`Achtung: Bild ist nicht quadratisch (${src.w}x${src.h}) — wird verzerrt.`)

const images = SIZES.filter((s) => s <= Math.max(src.w, 256)).map((s) => {
  const img = resize(src, s)
  return { size: s, data: s >= 256 ? encodePng(img) : encodeBmp(img) }
})

const dir = Buffer.alloc(6)
dir.writeUInt16LE(0, 0) // reserviert
dir.writeUInt16LE(1, 2) // Typ 1 = Icon
dir.writeUInt16LE(images.length, 4)

let offset = 6 + 16 * images.length
const entries = images.map(({ size, data }) => {
  const e = Buffer.alloc(16)
  e.writeUInt8(size >= 256 ? 0 : size, 0) // 0 bedeutet 256
  e.writeUInt8(size >= 256 ? 0 : size, 1)
  e.writeUInt16LE(1, 4) // Farbebenen
  e.writeUInt16LE(32, 6) // Bits pro Pixel
  e.writeUInt32LE(data.length, 8)
  e.writeUInt32LE(offset, 12)
  offset += data.length
  return e
})

writeFileSync(output, Buffer.concat([dir, ...entries, ...images.map((i) => i.data)]))
console.log(`ICO geschrieben: ${output}  (${images.map((i) => i.size).join(', ')} px)`)
