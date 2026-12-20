/* Saigon Food List — front-end app */
const byId = id => document.getElementById(id);
const categories = ['Street food', 'Rice plates', 'Noodles', 'Seafood', 'Sit-down', 'Coffee & sweets', 'Other'];
const titles = {all: 'Where to eat', saved: 'Trip checklist', visited: 'Places you visited', rated: 'Top rated by your group'};
const CIRC = 2 * Math.PI * 52;

let trip = {places: [], state: {}};
let view = 'all';
let activeCategory = '';
let celebrated = false;
let mapMode = false;
let map = null;
let markerLayer = null;

/* ————— helpers ————— */
function element(tag, label = '', className = '') {
  const node = document.createElement(tag);
  if (label) node.textContent = label;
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

function toast(message, kind = '') {
  const node = element('div', message, 'toast ' + kind);
  byId('toasts').append(node);
  setTimeout(() => {
    node.classList.add('out');
    setTimeout(() => node.remove(), 320);
  }, 3200);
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

function normalize(value) {
  return (value || '').toLowerCase().normalize('NFD').replace(/\p{Diacritic}/gu, '').replaceAll('đ', 'd');
}

/* ————— state changes ————— */
async function change(id, field, value, control, refresh = true) {
  if (control) control.disabled = true;
  report();
  try {
    await api('/api/state', {id, field, value});
    trip.state[id] = {...trip.state[id], [field]: value};
    if (refresh) render();
    return true;
  } catch (error) {
    report(error);
    toast(error.message, 'err');
    return false;
  } finally {
    if (control) control.disabled = false;
  }
}

async function copyAddress(text, button) {
  let ok = false;
  try {
    await navigator.clipboard.writeText(text);
    ok = true;
  } catch {
    const scratch = element('textarea');
    scratch.value = text;
    scratch.style.cssText = 'position:fixed;opacity:0';
    document.body.append(scratch);
    scratch.select();
    ok = document.execCommand('copy');
    scratch.remove();
  }
  if (ok) {
    button.textContent = '✓';
    setTimeout(() => { button.textContent = '📋'; }, 1600);
    toast('Address copied — paste it into Grab or Xanh SM', 'good');
  } else {
    toast('Could not copy — select the address manually', 'err');
  }
}

/* ————— photo gallery ————— */
function illustrationSlide() {
  const slide = element('div', '', 'photo-slide plain');
  const image = element('img');
  image.alt = '';
  image.src = '/dish.svg';
  slide.append(image);
  return slide;
}

function photoGallery(place) {
  const visual = element('div', '', 'visual');
  // Only pictures that still load stay in `photos`: a dead link is dropped from
  // the card, and the full-screen viewer is given the same list.
  const photos = [place.photo && {url: place.photo, credit: place.credit},
    ...(place.photos || [])].filter(photo => photo && photo.url);
  const track = element('div', '', 'photo-track');
  track.setAttribute('role', 'region');
  track.setAttribute('aria-label', 'Photos of ' + place.name);
  const count = element('span', '', 'photo-count');
  count.setAttribute('aria-live', 'polite');
  const dots = element('div', '', 'photo-dots');
  dots.setAttribute('aria-hidden', 'true');
  const arrows = [];
  const current = () => Math.max(0, Math.min(photos.length - 1,
    Math.round(track.scrollLeft / (track.clientWidth || 1))));

  function sync() {
    const many = photos.length > 1;
    for (const control of [count, dots, ...arrows]) control.hidden = !many;
    if (photos.length) track.tabIndex = 0; else track.removeAttribute('tabindex');
    const index = current();
    [...dots.children].forEach((dot, i) => dot.classList.toggle('on', i === index));
    const label = (index + 1) + ' / ' + photos.length;
    if (count.textContent !== label) count.textContent = label;
  }
  function move(direction) {
    const next = (current() + direction + photos.length) % photos.length;
    track.scrollTo({left: next * track.clientWidth, behavior: 'smooth'});
  }

  for (const photo of [...photos]) {
    const slide = element('div', '', 'photo-slide');
    const image = element('img');
    image.loading = 'lazy';
    image.alt = place.name + ' — photo';
    image.addEventListener('error', () => {
      const index = photos.indexOf(photo);
      if (index < 0) return;
      photos.splice(index, 1);
      slide.remove();
      dots.children[index]?.remove();
      if (!photos.length) track.append(illustrationSlide());
      sync();
    }, {once: true});
    image.addEventListener('click', () => openViewer(place.name, photos, photos.indexOf(photo)));
    image.src = photo.url;
    slide.append(image);
    if (photo.credit) {
      const credit = link('Source', photo.credit);
      credit.className = 'credit';
      slide.append(credit);
    }
    track.append(slide);
    dots.append(element('i'));
  }
  if (!photos.length) track.append(illustrationSlide());
  visual.append(track);

  track.addEventListener('scroll', sync, {passive: true});
  track.addEventListener('keydown', event => {
    if (event.target !== track || !photos.length) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      openViewer(place.name, photos, current());
    } else if (photos.length > 1 && ['ArrowLeft', 'ArrowRight'].includes(event.key)) {
      event.preventDefault();
      move(event.key === 'ArrowLeft' ? -1 : 1);
    }
  });
  for (const [cls, symbol, label] of [
    ['prev', '‹', 'Previous photo'], ['next', '›', 'Next photo']
  ]) {
    const button = element('button', symbol, 'photo-arrow ' + cls);
    button.type = 'button';
    button.setAttribute('aria-label', label);
    button.onclick = () => move(cls === 'prev' ? -1 : 1);
    arrows.push(button);
    visual.append(button);
  }
  visual.append(count, dots);
  sync();
  return visual;
}

/* ————— full-screen photo viewer ————— */
const viewer = byId('viewer');
const viewerTrack = byId('viewer-track');
let viewerPhotos = [];
const viewerIndex = () => Math.max(0, Math.min(viewerPhotos.length - 1,
  Math.round(viewerTrack.scrollLeft / (viewerTrack.clientWidth || 1))));

function syncViewer() {
  const index = viewerIndex();
  const many = viewerPhotos.length > 1;
  byId('viewer-count').textContent = many ? (index + 1) + ' / ' + viewerPhotos.length : '';
  byId('viewer-prev').hidden = byId('viewer-next').hidden = !many;
  const credit = viewerPhotos[index]?.credit;
  byId('viewer-source').hidden = !credit;
  if (credit) byId('viewer-source').href = credit;
}

function moveViewer(direction) {
  if (viewerPhotos.length < 2) return;
  const next = (viewerIndex() + direction + viewerPhotos.length) % viewerPhotos.length;
  viewerTrack.scrollTo({left: next * viewerTrack.clientWidth, behavior: 'smooth'});
}

// Swipe up or down on a picture to close the viewer, the way photo apps do:
// the picture follows the finger, the page shows through, and letting go
// either sends the picture off the screen or lets it settle back.
const viewerSwipe = {id: null, x: 0, y: 0, dy: 0, at: 0, speed: 0, vertical: false, moved: false, turn: 0};

function setViewerDrag(dy) {
  const travel = Math.min(Math.abs(dy) / (viewerTrack.clientHeight || 1), 1);
  viewer.style.setProperty('--viewer-drag', dy + 'px');
  viewer.style.setProperty('--viewer-scale', String(1 - travel * 0.18));
  viewer.style.setProperty('--viewer-dim', String(1 - Math.min(travel * 1.6, 1)));
}

function clearViewerDrag() {
  viewer.classList.remove('dragging', 'settling', 'leaving');
  ['--viewer-drag', '--viewer-scale', '--viewer-dim'].forEach(name => viewer.style.removeProperty(name));
}

function endViewerSwipe(close) {
  const swipe = viewerSwipe;
  if (swipe.id === null) return;
  if (viewerTrack.hasPointerCapture(swipe.id)) viewerTrack.releasePointerCapture(swipe.id);
  swipe.id = null;
  if (!swipe.vertical) return;
  swipe.vertical = false;
  viewer.classList.remove('dragging');
  if (close) {
    viewer.classList.add('leaving');
    viewer.style.setProperty('--viewer-drag', (swipe.dy < 0 ? -1 : 1) * viewer.clientHeight + 'px');
    viewer.style.setProperty('--viewer-dim', '0');
    setTimeout(() => { if (viewer.classList.contains('leaving')) viewer.close(); }, 200);
  } else {
    const turn = swipe.turn;
    viewer.classList.add('settling');
    setViewerDrag(0);
    setTimeout(() => { if (swipe.turn === turn && viewer.classList.contains('settling')) clearViewerDrag(); }, 280);
  }
}

viewerTrack.addEventListener('pointerdown', event => {
  if (event.pointerType === 'mouse' || viewer.classList.contains('leaving')) return;
  if (!event.isPrimary) { endViewerSwipe(false); return; }  // a second finger: that is a pinch
  Object.assign(viewerSwipe, {id: event.pointerId, x: event.clientX, y: event.clientY, dy: 0,
    at: event.timeStamp, speed: 0, vertical: false, moved: false, turn: viewerSwipe.turn + 1});
});

viewerTrack.addEventListener('pointermove', event => {
  const swipe = viewerSwipe;
  if (event.pointerId !== swipe.id) return;
  if (!swipe.vertical) {
    const dx = event.clientX - swipe.x, dy = event.clientY - swipe.y;
    if (Math.abs(dy) < 10 || Math.abs(dy) < Math.abs(dx) * 1.5) return;
    swipe.vertical = swipe.moved = true;
    swipe.y = event.clientY;  // start from here, so the picture does not jump
    swipe.at = event.timeStamp;
    viewerTrack.setPointerCapture(event.pointerId);
    viewer.classList.remove('settling');
    viewer.classList.add('dragging');
  }
  const dy = event.clientY - swipe.y;
  const elapsed = event.timeStamp - swipe.at;
  if (elapsed > 0) swipe.speed = 0.7 * (dy - swipe.dy) / elapsed + 0.3 * swipe.speed;
  swipe.dy = dy;
  swipe.at = event.timeStamp;
  setViewerDrag(dy);
});

viewerTrack.addEventListener('pointerup', event => {
  const swipe = viewerSwipe;
  if (event.pointerId !== swipe.id) return;
  if (event.timeStamp - swipe.at > 80) swipe.speed = 0;  // the finger rested before lifting
  const far = Math.abs(swipe.dy) > Math.min(140, viewerTrack.clientHeight * 0.22);
  const flick = Math.abs(swipe.speed) > 0.45 && Math.abs(swipe.dy) > 24 &&
    Math.sign(swipe.speed) === Math.sign(swipe.dy);
  endViewerSwipe(swipe.vertical && (far || flick));
});

viewerTrack.addEventListener('pointercancel', event => {
  if (event.pointerId === viewerSwipe.id) endViewerSwipe(false);
});

function openViewer(title, photos, index) {
  if (!photos.length) return;
  clearViewerDrag();
  viewerPhotos = [...photos];
  byId('viewer-title').textContent = title;
  viewerTrack.replaceChildren(...viewerPhotos.map(photo => {
    const slide = element('div', '', 'viewer-slide');
    const image = element('img');
    image.alt = title + ' — photo';
    image.draggable = false;
    image.addEventListener('error', () => {
      const at = viewerPhotos.indexOf(photo);
      if (at < 0) return;
      viewerPhotos.splice(at, 1);
      slide.remove();
      if (viewerPhotos.length) syncViewer(); else viewer.close();
    }, {once: true});
    image.src = photo.url;
    slide.append(image);
    return slide;
  }));
  viewer.showModal();
  viewerTrack.scrollTo({left: Math.max(index, 0) * viewerTrack.clientWidth, behavior: 'instant'});
  syncViewer();
  viewerTrack.focus();
}

viewerTrack.addEventListener('scroll', syncViewer, {passive: true});
byId('viewer-prev').onclick = () => moveViewer(-1);
byId('viewer-next').onclick = () => moveViewer(1);
byId('viewer-close').onclick = () => viewer.close();
viewer.addEventListener('keydown', event => {
  if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
  event.preventDefault();
  moveViewer(event.key === 'ArrowLeft' ? -1 : 1);
});
// A click on the dark area around the picture closes the viewer.
viewer.addEventListener('click', event => {
  if (viewerSwipe.moved) { viewerSwipe.moved = false; return; }  // the end of a swipe is not a tap
  if (event.target === viewer || event.target === viewerTrack ||
      event.target.classList.contains('viewer-slide')) viewer.close();
});
viewer.addEventListener('close', () => {
  viewerPhotos = [];
  viewerTrack.replaceChildren();
  clearViewerDrag();
});

/* ————— star rating ————— */
function starRating(place, state) {
  const wrap = element('div', '', 'rating-wrap');
  const group = element('div', '', 'stars');
  group.setAttribute('role', 'radiogroup');
  group.setAttribute('aria-label', 'Rate ' + place.name);
  const note = element('small');
  const set = value => note.textContent = value ? value + '/5' : 'not rated';
  const stars = [];
  for (let value = 1; value <= 5; value++) {
    const star = element('button', '★');
    star.type = 'button';
    star.setAttribute('role', 'radio');
    star.setAttribute('aria-label', value + ' star' + (value > 1 ? 's' : ''));
    star.onclick = () => {
      const next = state.rating === value ? 0 : value;
      change(place.id, 'rating', next, null, false).then(ok => {
        if (ok) {
          state.rating = next;
          paint(next);
          renderStats();
          toast(next ? place.name + ' rated ' + next + '/5' : 'Rating cleared', 'good');
        }
      });
    };
    star.onmouseenter = () => paint(value);
    star.onmouseleave = () => paint(state.rating || 0);
    stars.push(star);
    group.append(star);
  }
  function paint(value) {
    stars.forEach((star, i) => star.classList.toggle('on', i < value));
    set(value);
  }
  paint(state.rating || 0);
  wrap.append(group, note);
  return wrap;
}

/* ————— card ————— */
function card(place, index) {
  const state = trip.state[place.id] = trip.state[place.id] || {};
  const article = element('article', '', 'card' + (state.visited ? ' visited-card' : ''));
  article.style.animationDelay = Math.min(index * 0.04, 0.3) + 's';
  article.dataset.id = place.id;

  const visual = photoGallery(place);
  if (place.featured) visual.append(element('span', 'TRIP PICK', 'ribbon'));
  const body = element('div', '', 'card-body');

  const eyebrow = element('p', '', 'card-eyebrow');
  eyebrow.append(element('span', place.category), element('span', '· ' + place.area));
  if (place.cuisine) eyebrow.append(element('span', '· ' + place.cuisine));
  body.append(eyebrow, element('h3', place.name));
  if (place.address) {
    const row = element('div', '', 'address-row');
    row.append(element('p', place.address, 'address'));
    const copy = element('button', '📋', 'copy-btn');
    copy.type = 'button';
    copy.title = 'Copy address for Grab / Xanh SM';
    copy.setAttribute('aria-label', 'Copy the address of ' + place.name);
    copy.onclick = () => copyAddress(place.address, copy);
    row.append(copy);
    body.append(row);
  }
  if (place.guide) body.append(element('span', place.guide, 'guide'));
  if (place.summary) body.append(element('p', place.summary, 'summary'));
  if (place.order) {
    const order = element('p', '', 'order');
    order.append(element('strong', 'Order: '), document.createTextNode(place.order));
    body.append(order);
  }

  const links = element('div', '', 'links');
  const query = encodeURIComponent([place.name, place.address || place.area, 'Ho Chi Minh City'].join(' '));
  links.append(link('📍 Maps & reviews ↗', 'https://www.google.com/maps/search/?api=1&query=' + query));
  if (place.source) links.append(link('↗ Source', place.source));
  body.append(links);

  const actions = element('div', '', 'actions');
  const save = element('button', '', 'pill save');
  const paintSave = () => {
    save.setAttribute('aria-pressed', Boolean(state.saved));
    save.replaceChildren(element('span', state.saved ? '♥' : '♡', 'dot'),
      document.createTextNode(state.saved ? 'Saved' : 'Save'));
  };
  paintSave();
  save.onclick = () => change(place.id, 'saved', !state.saved, save, false).then(ok => {
    if (ok) { state.saved = !state.saved; paintSave(); render(); }
  });

  const visited = element('button', '', 'pill visit');
  const paintVisited = () => {
    visited.setAttribute('aria-pressed', Boolean(state.visited));
    visited.replaceChildren(element('span', state.visited ? '✓' : '○', 'dot'),
      document.createTextNode(state.visited ? 'Visited' : 'Mark visited'));
  };
  paintVisited();
  visited.onclick = async () => {
    const nextVisited = !state.visited;
    if (!await change(place.id, 'visited', nextVisited, visited, false)) return;
    state.visited = nextVisited;
    paintVisited();
    article.classList.toggle('visited-card', state.visited);
    if (nextVisited && !state.saved) {
      if (await change(place.id, 'saved', true, save, false)) {
        state.saved = true;
        paintSave();
      }
    }
    renderStats();
    renderNext();
    if (state.visited) toast('Nice — one more belly full! 🎉', 'good');
  };

  const remove = element('button', '🗑', 'pill remove');
  remove.type = 'button';
  remove.title = 'Remove this spot';
  remove.setAttribute('aria-label', 'Remove ' + place.name + ' from the list');
  remove.onclick = () => {
    if (!confirm('Remove “' + place.name + '” from your list?')) return;
    remove.disabled = true;
    api('/api/remove', {id: place.id}).then(() => {
      trip.places = trip.places.filter(p => p.id !== place.id);
      delete trip.state[place.id];
      renderChips();
      render();
      toast('Removed “' + place.name + '”', '');
    }).catch(error => {
      remove.disabled = false;
      report(error);
      toast(error.message, 'err');
    });
  };

  actions.append(save, visited, starRating(place, state), remove);
  body.append(actions);

  const details = element('details');
  const summary = element('summary');
  const paintSummary = () => summary.textContent = state.notes
    ? '📝 Notes · ' + (state.notes.length > 40 ? state.notes.slice(0, 40) + '…' : state.notes)
    : 'Rate again or add a note';
  paintSummary();
  details.append(summary);
  const notesLabel = element('label', 'Trip notes');
  const notes = element('textarea');
  notes.maxLength = 1500;
  notes.value = state.notes || '';
  notes.placeholder = 'What did you order? How was it?';
  notesLabel.append(notes);
  const noteRow = element('div', '', 'note-row');
  const saveNote = element('button', 'Save note', 'pill');
  const savedMark = element('span', '', 'note-saved');
  let debounce;
  const persistNote = () => change(place.id, 'notes', notes.value, saveNote, false).then(ok => {
    if (ok) {
      state.notes = notes.value;
      paintSummary();
      savedMark.textContent = '✓ Saved';
      setTimeout(() => { if (savedMark.textContent) savedMark.textContent = ''; }, 1800);
    }
  });
  notes.addEventListener('input', () => {
    clearTimeout(debounce);
    debounce = setTimeout(persistNote, 900);
  });
  saveNote.onclick = () => { clearTimeout(debounce); persistNote(); };
  noteRow.append(saveNote, savedMark);
  details.append(notesLabel, noteRow);
  body.append(details);

  article.append(visual, body);
  return article;
}

/* ————— stats, ring, next stop ————— */
function renderStats() {
  const rated = trip.places.map(p => trip.state[p.id]?.rating || 0).filter(Boolean);
  const saved = trip.places.filter(p => trip.state[p.id]?.saved);
  const onList = trip.places.filter(p => trip.state[p.id]?.saved || trip.state[p.id]?.visited);
  const visitedCount = onList.filter(p => trip.state[p.id]?.visited).length;
  byId('stat-total').textContent = trip.places.length;
  byId('stat-saved').textContent = saved.length;
  byId('stat-visited').textContent = visitedCount;
  byId('stat-rating').textContent = rated.length
    ? (rated.reduce((a, b) => a + b, 0) / rated.length).toFixed(1) + '★' : '–';

  byId('progress-text').textContent = visitedCount + '/' + onList.length;
  const fraction = onList.length ? visitedCount / onList.length : 0;
  byId('ring-fill').style.strokeDashoffset = CIRC * (1 - fraction);

  if (onList.length && visitedCount === onList.length && !celebrated) {
    celebrated = true;
    toast('🎉 Every saved spot visited — the trip is complete!', 'good');
  }
  if (visitedCount < onList.length) celebrated = false;
}

function renderNext() {
  const saved = trip.places.filter(p => trip.state[p.id]?.saved);
  const next = saved.find(place => !trip.state[place.id]?.visited) ||
    trip.places.find(place => place.featured && !trip.state[place.id]?.visited);
  const button = byId('next-spot');
  if (next) {
    button.hidden = false;
    button.textContent = next.name;
    button.title = next.area + ' — jump to this spot';
    button.onclick = () => {
      view = 'all';
      activeCategory = '';
      byId('search').value = '';
      document.querySelectorAll('[data-view]').forEach(tab =>
        tab.setAttribute('aria-pressed', tab.dataset.view === 'all'));
      render();
      const target = document.querySelector('[data-id="' + next.id + '"]');
      if (target) {
        target.scrollIntoView({behavior: 'smooth', block: 'center'});
        target.style.outline = '3px solid var(--gold)';
        setTimeout(() => { target.style.outline = ''; }, 2200);
      }
    };
    byId('next').textContent = (next.category || '') + ' · ' + next.area;
  } else {
    button.hidden = true;
    byId('next').textContent = saved.length ? 'All saved spots visited!' : 'Save a spot to start your checklist.';
  }
}

/* ————— category chips ————— */
function renderChips() {
  const row = byId('category-chips');
  row.replaceChildren();
  const counts = {};
  for (const place of trip.places) counts[place.category] = (counts[place.category] || 0) + 1;
  const make = (value, label) => {
    const chip = element('button', '', 'chip');
    chip.type = 'button';
    chip.setAttribute('aria-pressed', String(activeCategory === value));
    chip.replaceChildren(document.createTextNode(label));
    if (counts[value] !== undefined) chip.append(element('span', counts[value], 'n'));
    chip.onclick = () => { activeCategory = value; renderChips(); render(); };
    row.append(chip);
  };
  make('', 'All');
  for (const name of categories) if (counts[name]) make(name, name);
  for (const name of Object.keys(counts)) if (!categories.includes(name)) make(name, name);
}

/* ————— map view ————— */
function pinIcon(place) {
  const state = trip.state[place.id] || {};
  const kind = state.visited ? 'visited' : state.saved ? 'saved' : 'plain';
  return L.divIcon({
    className: 'pin-wrap',
    html: '<span class="pin ' + kind + '"></span>',
    iconSize: [18, 18], iconAnchor: [9, 9], popupAnchor: [0, -12]
  });
}

function ensureMap() {
  if (map) return;
  map = L.map('map', {scrollWheelZoom: false});
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" '
      + 'target="_blank" rel="noopener">OpenStreetMap</a> contributors'
  }).addTo(map);
  markerLayer = L.layerGroup().addTo(map);
}

function renderMap(matches) {
  ensureMap();
  markerLayer.clearLayers();
  const located = matches.filter(place =>
    Number.isFinite(place.lat) && Number.isFinite(place.lon));
  for (const place of located) {
    const marker = L.marker([place.lat, place.lon], {icon: pinIcon(place), title: place.name});
    const popup = element('div', '', 'popup');
    const image = element('img');
    image.className = 'popup-photo';
    image.loading = 'lazy';
    image.alt = place.name;
    image.addEventListener('error', () => { image.src = '/dish.svg'; }, {once: true});
    image.src = place.photo || place.photos?.[0]?.url || '/dish.svg';
    const body = element('div', '', 'popup-body');
    body.append(element('strong', place.name),
      element('span', [place.category, place.area].filter(Boolean).join(' · ')));
    if (place.order) body.append(element('em', 'Order: ' + place.order));
    const open = element('button', 'Open card', 'popup-open');
    open.type = 'button';
    open.onclick = () => {
      map.closePopup();
      setMode('grid');
      const target = document.querySelector('[data-id="' + place.id + '"]');
      if (target) {
        target.scrollIntoView({behavior: 'smooth', block: 'center'});
        target.style.outline = '3px solid var(--gold)';
        setTimeout(() => { target.style.outline = ''; }, 2200);
      }
    };
    body.append(open);
    popup.append(image, body);
    marker.bindPopup(popup, {maxWidth: 260, minWidth: 238, autoPanPadding: [16, 16]});
    markerLayer.addLayer(marker);
  }
  if (located.length) {
    map.fitBounds(L.latLngBounds(located.map(p => [p.lat, p.lon])).pad(0.25));
  } else {
    map.setView([10.7769, 106.7009], 12);
  }
  setTimeout(() => map.invalidateSize(), 60);
}

function setMode(mode) {
  mapMode = mode === 'map';
  byId('view-grid').setAttribute('aria-pressed', String(!mapMode));
  byId('view-map').setAttribute('aria-pressed', String(mapMode));
  history.replaceState(null, '', mapMode ? '#map' : location.pathname + location.search);
  render();
}

/* ————— list rendering ————— */
function computeMatches() {
  const search = normalize(byId('search').value.trim());
  const cuisine = byId('cuisine').value;
  const sort = byId('sort').value;
  let matches = trip.places.filter(place => {
    const state = trip.state[place.id] || {};
    return (view === 'all' || (view === 'rated' ? state.rating : state[view])) &&
      (!activeCategory || place.category === activeCategory) &&
      (!cuisine || place.cuisine === cuisine) &&
      normalize([place.name, place.area, place.category, place.order, place.address, place.cuisine, place.summary].join(' ')).includes(search);
  });
  if (sort === 'name') matches.sort((a, b) => a.name.localeCompare(b.name));
  else if (sort === 'rating') matches.sort((a, b) => (trip.state[b.id]?.rating || 0) - (trip.state[a.id]?.rating || 0) || a.name.localeCompare(b.name));
  else if (sort === 'area') matches.sort((a, b) => (a.area || '').localeCompare(b.area || '') || a.name.localeCompare(b.name));
  return matches;
}

function render() {
  const matches = computeMatches();
  byId('heading').textContent = titles[view];
  byId('count').textContent = matches.length + (matches.length === 1 ? ' spot' : ' spots');
  const container = byId('cards');
  byId('map-panel').hidden = !mapMode;
  container.hidden = mapMode;
  if (mapMode) {
    container.replaceChildren();
    renderMap(matches);
  } else if (matches.length) {
    container.replaceChildren(...matches.map(card));
  } else {
    const empty = element('div', '', 'empty');
    empty.append(element('span', view === 'saved' ? '🥢' : '🍜', 'big'),
      element('p', view === 'saved'
        ? 'Nothing saved yet. Tap ♡ Save on any spot to build your list.'
        : 'No spots here yet. Try Explore or adjust your filters.'));
    container.replaceChildren(empty);
  }
  renderStats();
  renderNext();
  container.setAttribute('aria-busy', 'false');
}

function skeletons(count = 6) {
  const nodes = [];
  for (let i = 0; i < count; i++) {
    const node = element('div', '', 'skeleton');
    node.append(element('div', '', 'ph'), element('div', '', 'ln'), element('div', '', 'ln short'));
    nodes.push(node);
  }
  byId('cards').replaceChildren(...nodes);
}

/* ————— theme ————— */
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const dark = theme === 'dark';
  const toggle = byId('theme-toggle');
  toggle.querySelector('.theme-icon').textContent = dark ? '☀️' : '🌙';
  toggle.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
  document.querySelector('meta[name=theme-color]').content = dark ? '#151912' : '#fcf7ed';
}

const savedTheme = localStorage.getItem('saigon-theme');
const preferred = savedTheme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
applyTheme(preferred);
byId('theme-toggle').onclick = () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  localStorage.setItem('saigon-theme', next);
};

/* ————— wiring ————— */
function selectView(button) {
  view = button.dataset.view;
  document.querySelectorAll('[data-view]').forEach(tab => tab.setAttribute('aria-pressed', tab === button));
  render();
}
for (const name of categories) byId('add-category').add(new Option(name, name));
document.querySelectorAll('[data-view]').forEach(button => button.onclick = () => selectView(button));
byId('search').oninput = render;
byId('cuisine').onchange = render;
byId('sort').onchange = render;
byId('view-grid').onclick = () => setMode('grid');
byId('view-map').onclick = () => setMode('map');

const toTop = byId('to-top');
const updateToTop = () => toTop.classList.toggle('show', window.scrollY > 480);
toTop.onclick = () => window.scrollTo({top: 0});
addEventListener('scroll', updateToTop, {passive: true});
updateToTop();

let lookupEnabled = false;
api('/health').then(info => {
  byId('build').textContent = `v${info.version}` + (info.commit ? ` · ${info.commit}` : '');
  lookupEnabled = Boolean(info.lookup);
  byId('ask').hidden = !lookupEnabled;
}).catch(() => {});

byId('add').onclick = () => {
  byId('import-status').textContent = '';
  byId('add-dialog').showModal();
};

const runImport = async () => {
  const status = byId('import-status');
  const button = byId('import');
  const url = byId('import-url').value.trim();
  if (!url) { status.textContent = 'Paste a link first.'; return; }
  button.disabled = true;
  status.className = '';
  status.textContent = 'Reading the link…';
  try {
    const found = await api('/api/import', {url});
    const form = byId('add-form');
    if (found.hint) {
      form.elements.source.value = found.source;
      status.textContent = found.hint + (lookupEnabled ? ' Or press Ask Hermes to look it up.' : '');
      status.classList.add('bad');
      return;
    }
    if (found.name) form.elements.name.value = found.name;
    if (found.area) form.elements.area.value = found.area;
    if (found.summary) form.elements.summary.value = found.summary;
    if (found.photo) form.elements.photo.value = found.photo;
    form.elements.source.value = found.source;
    status.textContent = '✓ Details imported — check them over and save.';
    status.classList.add('ok');
    toast('Link imported ✓', 'good');
  } catch (error) {
    status.textContent = error.message + ' You can still fill in the form below.';
    status.classList.add('bad');
  } finally {
    button.disabled = false;
  }
};
byId('import').onclick = runImport;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

const runLookup = async () => {
  const status = byId('import-status');
  const button = byId('ask');
  const form = byId('add-form');
  const url = byId('import-url').value.trim() || form.elements.source.value.trim();
  status.className = '';
  if (!url) { status.textContent = 'Paste a link first.'; return; }
  button.disabled = true;
  status.textContent = 'Hermes is looking it up — usually under a minute…';
  try {
    const hint = [form.elements.name.value, form.elements.summary.value]
      .filter(Boolean).join('\n').slice(0, 1500);
    const {id} = await api('/api/lookup', {url, hint});
    let job = {status: 'pending'};
    for (let tries = 0; job.status === 'pending' && tries < 90; tries++) {
      await sleep(2000);
      job = await api('/api/lookup/' + id);
    }
    if (job.status === 'pending') throw new Error('Hermes is taking too long.');
    if (job.status !== 'done') throw new Error(job.error || 'The lookup failed.');
    const found = job.result;
    if (!found.name) throw new Error('Hermes could not pin this link to one place.');
    form.elements.name.value = found.name;
    if (found.area) form.elements.area.value = found.area;
    if (found.category) form.elements.category.value = found.category;
    if (found.order) form.elements.order.value = found.order;
    if (found.summary) form.elements.summary.value = found.summary;
    if (!form.elements.source.value) form.elements.source.value = url;
    status.textContent = `✓ Hermes filled in the details (confidence: ${found.confidence}) — check them over and save.`;
    status.classList.add('ok');
    toast('Hermes found it ✓', 'good');
  } catch (error) {
    status.textContent = error.message + ' You can still fill in the form below.';
    status.classList.add('bad');
  } finally {
    button.disabled = false;
  }
};
byId('ask').onclick = runLookup;
byId('import-url').addEventListener('keydown', event => {
  if (event.key === 'Enter') { event.preventDefault(); runImport(); }
});
byId('close').onclick = () => byId('add-dialog').close();
byId('add-dialog').addEventListener('click', event => {
  if (event.target === byId('add-dialog')) byId('add-dialog').close();
});
/* ————— photos that arrive after a spot is saved ————— */
let photoWatch = null;
function watchPhotos() {
  if (photoWatch || !trip.finding_photos?.length) return;
  let tries = 0;
  const stop = () => { clearInterval(photoWatch); photoWatch = null; };
  photoWatch = setInterval(async () => {
    if (++tries > 60) return stop();
    // Redrawing the cards would drop what someone is typing, so wait for them.
    if (document.activeElement?.matches('input, textarea')) return;
    try {
      const fresh = await api('/api/trip');
      if (fresh.finding_photos.join() !== trip.finding_photos.join()) {
        trip = fresh;
        render();
      }
      if (!fresh.finding_photos.length) stop();
    } catch { /* offline for a moment: the next tick tries again */ }
  }, 5000);
}

byId('add-form').onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  byId('form-error').textContent = '';
  try {
    const created = await api('/api/places', Object.fromEntries(new FormData(form)));
    form.reset();
    byId('import-url').value = '';
    byId('import-status').textContent = '';
    byId('add-dialog').close();
    trip = await api('/api/trip');
    byId('search').value = '';
    byId('cuisine').value = '';
    activeCategory = '';
    renderChips();
    selectView(document.querySelector('[data-view=saved]'));
    toast(trip.finding_photos?.includes(created.id) ? 'Saved ✓ — looking for photos…' : 'Saved to your checklist ✓', 'good');
    watchPhotos();
    document.querySelector('[data-id="' + created.id + '"]')?.scrollIntoView({behavior: 'smooth', block: 'center'});
  } catch (error) {
    if (byId('add-dialog').open) byId('form-error').textContent = error.message;
    else { report(error); toast(error.message, 'err'); }
  } finally {
    submit.disabled = false;
  }
};

skeletons();
api('/api/trip')
  .then(data => {
    trip = data;
    renderChips();
    render();
    watchPhotos();
    if (location.hash === '#map') setMode('map');
  })
  .catch(error => {
    report(error);
    byId('cards').replaceChildren();
    byId('cards').setAttribute('aria-busy', 'false');
  });