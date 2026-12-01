// Web page served by the ESP32 at "/". Plain HTML; edit freely, re-upload the sketch.
const char PAGE[] PROGMEM = R"HTML(<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bottle Sorter</title>
<style>
  body { font-family: system-ui, sans-serif; background: #111; color: #eee; margin: 0; padding: 24px; text-align: center; }
  h1 { margin: 0 0 16px; font-size: 1.4em; }
  #status { font-size: 1.6em; padding: 16px; border-radius: 8px; background: #222; margin-bottom: 16px; }
  .counts { display: flex; gap: 12px; justify-content: center; margin-bottom: 16px; }
  .box { flex: 1; max-width: 160px; padding: 16px; border-radius: 8px; background: #222; }
  .box b { display: block; font-size: 2.4em; }
  #good b { color: #4caf50; } #bad b { color: #f44336; }
  button { font-size: 1.1em; padding: 14px 20px; margin: 6px; border: 0; border-radius: 8px; background: #2962ff; color: #fff; min-width: 140px; }
  #offline { color: #f44336; min-height: 1.2em; }
</style>
</head>
<body>
<h1>Bottle Sorter</h1>
<div id="status">...</div>
<div class="counts">
  <div class="box" id="good">Good<b>0</b></div>
  <div class="box" id="bad">Bad<b>0</b></div>
</div>
<button id="pause" onclick="send('/pause')">Pause belt</button>
<button onclick="if (confirm('Reset counters?')) send('/reset')">Reset counts</button>
<p id="offline"></p>
<script>
function show(s) {
  document.getElementById('status').textContent = s.status;
  document.querySelector('#good b').textContent = s.good;
  document.querySelector('#bad b').textContent = s.bad;
  document.getElementById('pause').textContent = s.paused ? 'Resume belt' : 'Pause belt';
  document.getElementById('offline').textContent = '';
}
function send(url) {
  fetch(url).then(r => r.json()).then(show)
    .catch(() => document.getElementById('offline').textContent = 'ESP32 not reachable');
}
send('/status');
setInterval(() => send('/status'), 1000);
</script>
</body>
</html>
)HTML";
