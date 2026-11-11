const byId = id => document.getElementById(id);
const categories = ['Street food', 'Rice plates', 'Noodles', 'Seafood', 'Sit-down', 'Coffee & sweets', 'Other'];
const titles = {all: 'Where to eat', saved: 'Trip checklist', visited: 'Places you visited'};
let trip = {places: [], state: {}};
let view = 'all';

function element(tag, label = '', className = '') {
  const node = document.createElement(tag);
  node.textContent = label;
  node.className = className;
  return node;
}

function link(label, url) {
  const node = element('a', label);
  node.href = url;
  node.target = '_blank';
  node.rel = 'noopener';
  return node;
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed');
  return data;
}

function report(error) {
  byId('error').textContent = error?.message || '';
  byId('error').hidden = !error;
}

async function change(id, field, value, control, refresh = true) {
  control.disabled = true;
  report();
  try {
    await api('/api/state', {id, field, value});
    trip.state[id] = {...trip.state[id], [field]: value};
    if (refresh) render();
    return true;
  } catch (error) {
    report(error);
    return false;
  } finally {
    control.disabled = false;
  }
}

function photoGallery(place) {
  const visual = element('div', '', 'visual');
  const photos = [place.photo && {url: place.photo, credit: place.credit},
    ...(place.photos || [])].filter(Boolean);
  if (!photos.length) photos.push({url: '/dish.svg'});

  const track = element('div', '', 'photo-track');
  visual.append(track);
  photos.forEach((photo, index) => {
    const slide = element('div', '', 'photo-slide');
    const image = element('img');
    image.loading = 'lazy';
    image.alt = photo.url === '/dish.svg' ? '' : place.name + ' — photo ' + (index + 1);
    image.addEventListener('error', () => {
      image.alt = '';
      image.src = '/dish.svg';
      slide.querySelector('.credit')?.remove();
    }, {once: true});
    image.src = photo.url;
    slide.append(image);
    if (photo.credit) {
      const credit = link('Photo source', photo.credit);
      credit.className = 'credit';
      slide.append(credit);
    }
    track.append(slide);
  });
  if (photos.length === 1) return visual;

  track.tabIndex = 0;
  track.setAttribute('role', 'region');
  track.setAttribute('aria-label', 'Photos of ' + place.name);
  const count = element('span', '1 / ' + photos.length, 'photo-count');
  count.setAttribute('aria-live', 'polite');
  const current = () => Math.round(track.scrollLeft / (track.clientWidth || 1));
  function move(direction) {
    const next = (current() + direction + photos.length) % photos.length;
    track.scrollTo({left: next * track.clientWidth});
  }
  track.addEventListener('scroll', () => {
    const label = (current() + 1) + ' / ' + photos.length;
    if (count.textContent !== label) count.textContent = label;
  }, {passive: true});
  track.addEventListener('keydown', event => {
    if (event.target !== track || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    move(event.key === 'ArrowLeft' ? -1 : 1);
  });
  for (const [direction, symbol, label] of [
    [-1, '‹', 'Previous photo'], [1, '›', 'Next photo']
  ]) {
    const button = element('button', symbol, 'photo-arrow');
    button.type = 'button';
    button.setAttribute('aria-label', label);
    button.onclick = () => move(direction);
    visual.append(button);
  }
  visual.append(count);
  return visual;
}

function card(place) {
  const state = trip.state[place.id] || {};
  const article = element('article', '', 'card');
  const visual = photoGallery(place);
  if (place.featured) visual.append(element('span', 'TRIP PICK', 'ribbon'));
  const body = element('div', '', 'card-body');
  body.append(element('p', place.category + ' / ' + place.area, 'eyebrow'),
              element('h3', place.name));
  if (place.address) body.append(element('p', place.address, 'address'));
  if (place.cuisine) body.append(element('p', place.cuisine, 'eyebrow'));
  if (place.guide) body.append(element('span', place.guide, 'guide'));
  if (place.summary) body.append(element('p', place.summary));
  if (place.order) {
    const order = element('p', '', 'order');
    order.append(element('strong', 'Order '), document.createTextNode(place.order));
    body.append(order);
  }
  const links = element('div', '', 'links');
  const query = encodeURIComponent([place.name, place.address || place.area, 'Ho Chi Minh City'].join(' '));
  links.append(link('Maps & reviews ↗', 'https://www.google.com/maps/search/?api=1&query=' + query));
  if (place.source) links.append(link('Source ↗', place.source));
  body.append(links);
  const actions = element('div', '', 'actions');
  const save = element('button', state.saved ? '✓ Saved' : '＋ Save');
  save.setAttribute('aria-pressed', Boolean(state.saved));
  save.onclick = () => change(place.id, 'saved', !state.saved, save);
  const visitedLabel = element('label', '', 'check');
  const visited = element('input');
  visited.type = 'checkbox';
  visited.checked = Boolean(state.visited);
  visited.onchange = async () => {
    if (!await change(place.id, 'visited', visited.checked, visited)) visited.checked = Boolean(state.visited);
  };
  visitedLabel.append(visited, document.createTextNode('Visited'));
  actions.append(save, visitedLabel);
  body.append(actions);
  const details = element('details');
  details.append(element('summary', state.rating ? 'Your rating · ' + state.rating + '/5' : 'Rate or add a note'));
  const ratingLabel = element('label', 'Your rating');
  const rating = element('select');
  for (let value = 0; value <= 5; value++) rating.add(new Option(value ? value + ' / 5' : 'Unrated', value));
  rating.value = state.rating || 0;
  rating.onchange = async () => {
    if (await change(place.id, 'rating', Number(rating.value), rating, false)) {
      details.firstChild.textContent = Number(rating.value) ? 'Your rating · ' + rating.value + '/5' : 'Rate or add a note';
    } else rating.value = state.rating || 0;
  };
  ratingLabel.append(rating);
  const notesLabel = element('label', 'Trip notes');
  const notes = element('textarea');
  notes.maxLength = 1500;
  notes.value = state.notes || '';
  notesLabel.append(notes);
  const saveNote = element('button', 'Save note');
  const feedback = element('span', '', 'feedback');
  feedback.setAttribute('role', 'status');
  saveNote.onclick = async () => {
    feedback.textContent = '';
    if (await change(place.id, 'notes', notes.value, saveNote, false)) feedback.textContent = 'Saved';
  };
  details.append(ratingLabel, notesLabel, saveNote, feedback);
  body.append(details);
  article.append(visual, body);
  return article;
}

function normalize(value) {
  return value.toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '').replaceAll('đ', 'd');
}

function render() {
  const saved = trip.places.filter(place => trip.state[place.id]?.saved);
  const completed = saved.filter(place => trip.state[place.id]?.visited).length;
  byId('progress-text').textContent = completed + ' / ' + saved.length;
  byId('progress').max = saved.length || 1;
  byId('progress').value = completed;
  const next = saved.find(place => !trip.state[place.id]?.visited) ||
    trip.places.find(place => place.featured && !trip.state[place.id]?.visited);
  byId('next').textContent = next ? 'Try next · ' + next.name : 'Add another spot to keep exploring.';
  const search = normalize(byId('search').value.trim());
  const cuisine = byId('cuisine').value;
  const category = byId('category').value;
  const matches = trip.places.filter(place => {
    const state = trip.state[place.id] || {};
    return (view === 'all' || state[view]) && (!category || place.category === category) &&
      (!cuisine || place.cuisine === cuisine) &&
      normalize([place.name, place.area, place.category, place.order, place.address, place.cuisine].join(' ')).includes(search);
  });
  byId('heading').textContent = titles[view];
  byId('count').textContent = matches.length + (matches.length === 1 ? ' spot' : ' spots');
  byId('cards').replaceChildren(...(matches.length ? matches.map(card) : [
    element('p', 'No spots here yet. Try Explore or adjust your filters.', 'empty')
  ]));
}

function selectView(button) {
  view = button.dataset.view;
  document.querySelectorAll('[data-view]').forEach(tab => tab.setAttribute('aria-pressed', tab === button));
  render();
}

for (const name of categories) {
  byId('category').add(new Option(name, name));
  byId('add-category').add(new Option(name, name));
}
document.querySelectorAll('[data-view]').forEach(button => button.onclick = () => selectView(button));
byId('search').oninput = render;
byId('category').onchange = render;
byId('cuisine').onchange = render;
byId('add').onclick = () => byId('add-dialog').showModal();
byId('close').onclick = () => byId('add-dialog').close();
byId('add-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  byId('form-error').textContent = '';
  try {
    await api('/api/places', Object.fromEntries(new FormData(form)));
    form.reset();
    byId('add-dialog').close();
    trip = await api('/api/trip');
    byId('search').value = '';
    byId('category').value = '';
    byId('cuisine').value = '';
    selectView(document.querySelector('[data-view=saved]'));
  } catch (error) {
    if (byId('add-dialog').open) byId('form-error').textContent = error.message;
    else report(error);
  } finally {
    submit.disabled = false;
  }
};
api('/api/trip').then(data => {trip = data; render();}).catch(report);
