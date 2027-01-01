(async () => {
const C = /*CFG*/, box = document.getElementById('arh');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const count = (n, f) => n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? f[0] : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? f[1] : f[2]);
const parts = iso => { const p = {}; new Intl.DateTimeFormat('en-US', {timeZone: 'Europe/Belgrade', year: 'numeric', month: '2-digit',
  day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', weekday: 'short'}).formatToParts(new Date(iso)).forEach(x => p[x.type] = x.value); return p; };
const wd = {Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6};
const dayName = p => { const d = C.days[wd[p.weekday]], m = C.months[+p.month - 1]; return d[0].toUpperCase() + d.slice(1) + ', ' + (+p.day) + (C.lang === 'sr' ? '. ' : ' ') + m; };
const short = iso => { const p = parts(iso); return p.day + '.' + p.month + '.'; };
document.querySelectorAll('#lang a').forEach(a => a.href = a.getAttribute('href').split('#')[0] + location.hash);
async function resolve(k) {
  for (let i = 0; i < 8 && /^[a-z0-9-]+$/.test(k); i++) {
    let r; try { r = await fetch('/arhiv/t/' + k + '.json'); } catch (e) { return null; }
    if (!r.ok) return null;
    const d = await r.json();
    if (d.to || d.see) { k = d.to || d.see; continue; }
    return d;
  }
  return null;
}
const d = await resolve(decodeURIComponent(location.hash.slice(1)));
if (d && d.page) { location.replace('/' + C.lang + '/plot/' + d.page + '/'); return; }
if (!d) { box.innerHTML = '<h1>' + esc(C.notfound) + '</h1><p class="lead">' + esc(C.notfound_lead) + '</p><p class="to-arhiv"><a href="/' + C.lang + '/arhiv/">' + esc(C.to_arhiv) + ' →</a></p>'; return; }
const title = C.lang === 'sr' ? (d.sr || d.ru) : d.ru;
document.title = title + ' — Vestomat';
const news = d.news.slice().reverse();
const outlets = new Set(news.map(n => n[1])).size, wrote = new Set(news.map(n => n[2]));
const dot = s => '<span class="dot" style="background:var(--c-' + esc(s) + ')"></span>';
const side = c => wrote.has(c) ? '<span>' + dot(c) + esc(C.camps[c] || c) + '</span>' : '<span class="none">' + dot(c) + esc(C.camps[c] || c) + ': ' + esc(C.silent) + '</span>';
const sides = C.core.map(side); let pairs = '';
for (let i = 0; i < sides.length; i += 2) pairs += '<span class="pair">' + sides.slice(i, i + 2).join('') + '</span>';
const others = [...wrote].filter(c => !C.core.includes(c)).map(c => esc(C.camps[c] || c));
const first = short(d.news[0][0]), last = short(d.news[d.news.length - 1][0]);
let html = '<a class="back" href="/' + C.lang + '/arhiv/">← ' + esc(C.arhiv) + '</a><h1>' + esc(title) + '</h1>'
  + '<p class="meta">' + count(news.length, C.news) + ' · ' + count(outlets, C.outlets) + ' · ' + (first === last ? first : first + '–' + last) + '</p>';
if (d.summary && d.summary[C.lang]) html += '<p class="sum">' + esc(d.summary[C.lang]) + '</p>';
else if (d.live) html += '<p class="lead">' + esc(C.live) + '</p>';
if (d.days && d.days.length) html += '<p class="meta indays">' + esc(C.in_days) + ' ' + d.days.map(x => '<a href="/' + C.lang + '/arhiv/' + x + '/">' + x.slice(8) + '.' + x.slice(5, 7) + '.</a>').join(', ') + '</p>';
html += '<p class="cov"><span class="what">' + esc(C.wrote) + '</span><span class="sides">' + pairs + '</span>'
  + (others.length ? '<span class="rest">' + esc(C.others) + ' ' + others.join(' · ') + '</span>' : '') + '</p><div class="narrow">';
let cur = null;
for (const [when, source, section, ru, orig, url] of news) {
  const p = parts(when), day = dayName(p);
  if (day !== cur) { html += (cur ? '</ul>' : '') + '<h3 class="group">' + esc(day) + '</h3><ul class="items">'; cur = day; }
  html += '<li class="item" data-s="' + esc(section) + '"><div class="row"><time class="time" datetime="' + esc(when) + '">' + p.hour + ':' + p.minute
    + '</time><a class="head" href="' + esc(url) + '" target="_blank" rel="noopener"><span class="src">' + dot(section) + esc(source) + '</span>'
    + esc(C.lang === 'sr' ? (orig || ru) : ru) + '</a></div></li>';
}
box.innerHTML = html + (cur ? '</ul>' : '') + '</div>';
})();
