.pragma library

var RUNGS = [8192, 16384, 32768, 65536, 131072, 262144, 524288, 786432, 1048576]

// tooltips in the bar read markup, and model names come from strangers
function plain(text) {
  return String(text === undefined || text === null ? "" : text).replace(/[<>]/g, "")
}

function gigabytes(bytes) {
  var gb = (Number(bytes) || 0) / 1e9
  return gb >= 100 ? Math.round(gb) : Math.round(gb * 10) / 10
}

function gibibytes(mib) { return Math.round((Number(mib) || 0) / 102.4) / 10 }

function tokens(n) {
  n = Number(n) || 0
  if (n >= 1048576) return Math.round(n / 1048576 * 10) / 10 + "M"
  return n >= 1024 ? Math.round(n / 1024) + "K" : String(n)
}

function compact(n) {
  n = Number(n) || 0
  if (n >= 1e6) return Math.round(n / 1e5) / 10 + "M"
  return n >= 1000 ? Math.round(n / 1000) + "K" : String(n)
}

// {unit, count}, so the words can be translated
function timeLeft(bytesLeft, bps) {
  if (!(bps > 0) || !(bytesLeft > 0)) return null
  var s = bytesLeft / bps
  if (s < 60) return { unit: "seconds", count: Math.max(1, Math.round(s)) }
  if (s < 5400) return { unit: "minutes", count: Math.round(s / 60) }
  return { unit: "hours", count: Math.round(s / 3600) }
}

// sizes the slider stops at. magnitude's first stop is 0, its own pick
function rungs(model) {
  var top = model.max_context || 1048576
  var list = RUNGS.filter(function (n) { return n <= top })
  if (list.indexOf(top) < 0) list.push(top)
  var now = model.settings.context
  if (now > 0 && list.indexOf(now) < 0) list.push(now)
  list.sort(function (a, b) { return a - b })
  return model.engine === "magnitude" ? [0].concat(list) : list
}

function changes(settings, draft) {
  var out = {}
  for (var k in draft) if (draft[k] !== settings[k]) out[k] = draft[k]
  return out
}

function isEmpty(o) {
  for (var k in o) return false
  return true
}

function byId(models, id) {
  for (var i = 0; i < models.length; i++) if (models[i].id === id) return models[i]
  return null
}

// where the cursor lands when the list changes under it
function keepSelection(models, id, running) {
  if (byId(models, id)) return id
  if (running) return running.id
  return models.length ? models[0].id : ""
}

function step(models, id, by) {
  var at = models.findIndex(function (m) { return m.id === id })
  if (!models.length) return ""
  return models[Math.max(0, Math.min(models.length - 1, at + by))].id
}

function isLink(text) {
  return /^\s*(https?:\/\/)?(www\.)?(huggingface\.co|hf\.co)\/\S+\s*$/i.test(text)
}

function haveVersion(models, version) {
  return models.some(function (m) {
    return version.engine === "magnitude" ? m.id === version.file
      : m.engine === "basalt" && m.id.split("/").pop() === version.file.split("/").pop()
  })
}

function connectionText(c) {
  return ["OpenAI address: " + c.openai, "Anthropic address: " + c.anthropic, "Model: " + c.model, "API key: " + c.key,
    "Context: " + c.context, "Images: " + (c.images ? "yes" : "no")].join("\n")
}

function barLabel(running) {
  if (!running) return ""
  if (running.phase === "loading") return running.percent > 0 ? running.percent + "%" : "…"
  if (running.busy && running.speed > 0) return String(Math.round(running.speed))
  return ""
}

function bright(accent) { return Qt.lighter(accent, 1.25) }
function second(warning) { return Qt.lighter(warning, 1.15) }
