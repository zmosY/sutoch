const editor = document.querySelector('#editor');
const reply = document.querySelector('#reply');
function feedback(form, text) {
  const box = form.querySelector('[role=status]');
  box.className = 'error';
  box.textContent = text;
  if (text) box.scrollIntoView({block:'nearest'});
}
document.querySelectorAll('[data-review]').forEach(button => {
  button.onclick = () => {
    const form = document.getElementById('review-' + button.dataset.review);
    form.hidden = !form.hidden;
    if (!form.hidden) form.scrollIntoView({block:'nearest'});
  };
});

let lastMessage = 0;
let reading = false;
async function refreshMessages() {
  if (reading || document.hidden) return;
  reading = true;
  try {
    const res = await fetch(reply.dataset.send + '?after=' + lastMessage);
    if (res.status === 401) return location.replace('/login');
    if (!res.ok) throw Error('Диалог недоступен');
    const history = document.querySelector('#history');
    const rows = await res.json();
    const follow = history.scrollHeight - history.scrollTop - history.clientHeight < 60;
    for (const row of rows) {
      const bubble = document.createElement('div');
      bubble.className = row.mine ? 'mine' : 'theirs';
      bubble.textContent = row.message_text;
      const stamp = document.createElement('small');
      stamp.textContent = new Date(row.created_at).toLocaleString('ru-RU',{dateStyle:'short',timeStyle:'short'});
      bubble.append(stamp);
      history.append(bubble);
      lastMessage = row.id;
    }
    if (rows.length && (follow || rows.at(-1).mine)) history.scrollTop = history.scrollHeight;
    if (rows.some(row => !row.mine)) {
      await post(reply.dataset.send + '/read?through=' + lastMessage,{});
      updateUnread();
    }
  } catch(error) { feedback(reply, 'Не удалось обновить переписку. Проверьте соединение.'); }
  finally { reading = false; }
}
if (reply) {
  refreshMessages();
  setInterval(refreshMessages, 3000);
  document.addEventListener('visibilitychange', refreshMessages);
}

document.querySelectorAll('[data-send]').forEach(form => {
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    feedback(form, '');
    const data = new FormData(form);
    const body = Object.fromEntries(data);
    if (form === editor) {
      body.amenities = data.getAll('amenities');
      body.is_available = data.has('is_available');
      body.photo = body.external || body.photo;
      delete body.external;
    }
    try {
      const result = await post(form.dataset.send,body);
      if (form === reply) {
        form.reset();
        await refreshMessages();
      } else if (form === editor) location.assign('/host');
      else if (form.dataset.send.startsWith('/api/contact')) location.assign('/messages?chat=' + result.id);
      else location.reload();
    } catch (error) { feedback(form,error.message); }
    finally {button.disabled = false;}
  };
});

if (editor) {
  editor.querySelectorAll('[name=photo]').forEach(radio => {
    radio.onclick = () => editor.elements.external.value = '';
  });
  const remove = document.querySelector('#delete');
  if (remove) remove.disabled = false;
  if (remove) remove.onclick = async () => {
    if (!confirm('Удалить объявление без возможности восстановления?')) return;
    try {
      await post(editor.dataset.send + '/delete', {});
      location.assign('/host');
    } catch(error) {feedback(editor,error.message);}
  };
}

function createMap(id) {
  const map = L.map(id,{scrollWheelZoom:false});
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{
    maxZoom:19, attribution:'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
  }).on('tileerror', () => {
    const note = document.querySelector('#map-note');
    if (note) note.hidden = false;
  }).addTo(map);
  return map;
}

const toggle = document.querySelector('#toggle-map');
if (toggle) {
  let map;
  toggle.onclick = () => {
    const panel = document.querySelector('#map');
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? 'Показать карту' : 'Скрыть карту';
    toggle.setAttribute('aria-expanded', String(!panel.hidden));
    if (panel.hidden) return;
    if (map) return map.invalidateSize();
    map = createMap('map');
    const points = [];
    for (const card of document.querySelectorAll('.listings .card')) {
      const point = [Number(card.dataset.lat),Number(card.dataset.lon)];
      points.push(point);
      const link = document.createElement('a');
      link.textContent = card.dataset.label + ' · ' + card.dataset.price + ' за ночь →';
      link.href = card.href;
      const marker = L.marker(point, {title:card.dataset.label}).addTo(map).bindPopup(link);
      card.onmouseenter = () => {if (!panel.hidden && map.getBounds().contains(point)) marker.setZIndexOffset(1000);};
      card.onmouseleave = () => marker.setZIndexOffset(0);
    }
    map.fitBounds(points,{padding:[34,34],maxZoom:15});
  };
}
if (editor) {
  const map = createMap('pin-map').setView([55.75,37.61],5);
  const {latitude,longitude} = editor.elements;
  let pin;
  function showPoint(center) {
    if (!latitude.value || !longitude.value || !latitude.validity.valid || !longitude.validity.valid) return;
    const point = [+latitude.value,+longitude.value];
    if (pin) pin.setLatLng(point);
    else pin = L.marker(point).addTo(map);
    if (center) map.setView(point,14);
  }
  map.on('click', event => {
    latitude.value = event.latlng.lat.toFixed(6);
    longitude.value = event.latlng.wrap().lng.toFixed(6);
    showPoint(false);
  });
  latitude.onchange = longitude.onchange = () => showPoint(true);
  showPoint(true);
}

const inboxLink = document.querySelector('#inbox-link');
async function updateUnread() {
  if (document.hidden || !inboxLink) return;
  try {
    const response = await fetch('/api/unread');
    if (!response.ok) return;
    const {count} = await response.json();
    inboxLink.textContent = count ? 'Сообщения (' + count + ')' : 'Сообщения';
    if (count && !reply && location.pathname === '/messages') location.reload();
  } catch { /* Счётчик обновится при следующем подключении. */ }
}
if (inboxLink) {
  updateUnread();
  setInterval(updateUnread, 12000);
  document.addEventListener('visibilitychange', updateUnread);
}
