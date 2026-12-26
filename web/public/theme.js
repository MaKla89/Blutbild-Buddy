// Runs before the first paint, so that the page never flashes in the wrong theme.
;(function () {
  var saved = null
  try {
    saved = localStorage.getItem('bb-theme')
  } catch (_) {}
  var light = saved ? saved === 'light' : matchMedia('(prefers-color-scheme: light)').matches
  document.documentElement.dataset.theme = light ? 'light' : 'dark'
})()
