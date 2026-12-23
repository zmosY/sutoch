const booking = document.querySelector('#booking');
const statusBox = document.querySelector('[role=status]');
const day = 86400000;

async function post(url, data) {
  const res = await fetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-Sutoch': 'demo'},
    body: JSON.stringify(data)
  });
  const result = await res.json();
  if (!res.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Проверьте данные заявки.');
  return result;
}

function showError(error) {
  statusBox.className = 'error';
  statusBox.textContent = error.message;
  statusBox.scrollIntoView({block:'nearest'});
}

const form = document.querySelector('form');
if (form) {
  function recalculate() {
    const {check_in, check_out} = form.elements;
    if (!check_in.value) return;
    check_out.min = new Date(check_in.valueAsNumber + day).toISOString().slice(0,10);
    if (!booking) return;
    const nights = (check_out.valueAsNumber-check_in.valueAsNumber)/day;
    document.querySelector('#nights').textContent = nights > 0 ? 'Ночей · ' + nights : 'Проверьте даты';
    document.querySelector('#total').textContent = nights > 0 ?
      (nights * Number(booking.dataset.price)).toLocaleString('ru-RU') + ' ₽' : '';
  }
  form.addEventListener('input', recalculate);
  recalculate();
}
if (booking) booking.onsubmit = async event => {
  event.preventDefault();
  const button = booking.querySelector('button');
  button.disabled = true;
  try {
    const body = Object.fromEntries(new FormData(booking));
    const result = await post('/api/bookings', {...body, property_id: booking.dataset.id});
    booking.querySelectorAll('input').forEach(x => x.disabled = true);
    button.textContent = 'Заявка отправлена';
    statusBox.className = 'success';
    statusBox.textContent = 'Бронь №' + result.id + ' на ' + Number(result.total).toLocaleString('ru-RU') + ' ₽ ожидает подтверждения. ';
    const link = document.createElement('a');
    link.href = '/host?host_id=' + result.host_id + '#booking-' + result.id;
    link.textContent = 'Открыть в кабинете хозяина →';
    statusBox.append(link);
  } catch(error) {
    button.disabled = false;
    showError(error);
  }
};

document.querySelectorAll('[data-url]').forEach(button => {
  button.onclick = async () => {
    if (button.classList.contains('secondary') && !confirm('Отменить эту бронь?')) return;
    button.disabled = true;
    try {
      await post(button.dataset.url, {});
      location.reload();
    } catch(error) {
      button.disabled = false;
      showError(error);
    }
  };
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
