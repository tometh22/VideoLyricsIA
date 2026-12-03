import "./entry";
import { entryAttribution, countInteraction } from "./attribution";
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)').matches;
// /labels y /gravadoras son las direcciones en inglés y portugués de la misma página.
const language = document.documentElement.lang;
const tr = (es,en,pt) => ({es,en,pt})[language];

const assetNames = {
  es: {lyric:'Lyric videos', vertical:'Cortes verticales', thumbnail:'Miniaturas', other:'Otro formato'},
  en: {lyric:'Lyric videos', vertical:'Vertical edits', thumbnail:'Thumbnails', other:'Other format'},
  pt: {lyric:'Lyric videos', vertical:'Cortes verticais', thumbnail:'Miniaturas', other:'Outro formato'}
};
const planNames = {
  es: {sample:{subject:'Muestra gratis Genly', line:'Nos gustaría pedir la muestra gratis de 30 segundos.'}, pilot:{subject:'Piloto Genly', line:'Nos interesa el piloto de 5 canciones.'}, volume:{subject:'Precio por volumen Genly', line:'Queremos ver precios por volumen.'}},
  en: {sample:{subject:'Genly free sample', line:'We’d like to request the free 30-second sample.'}, pilot:{subject:'Genly pilot', line:'We’re interested in the 5-song pilot.'}, volume:{subject:'Genly volume pricing', line:'We’d like to see volume pricing.'}},
  pt: {sample:{subject:'Amostra grátis Genly', line:'Gostaríamos de pedir a amostra grátis de 30 segundos.'}, pilot:{subject:'Piloto Genly', line:'Temos interesse no piloto de 5 músicas.'}, volume:{subject:'Preço por volume Genly', line:'Queremos ver os preços por volume.'}}
};
const scopeNames = {
  es: {catalog:'Catálogo', releases:'Próximos lanzamientos', both:'Catálogo y lanzamientos'},
  en: {catalog:'Catalog', releases:'Upcoming releases', both:'Catalog and releases'},
  pt: {catalog:'Catálogo', releases:'Próximos lançamentos', both:'Catálogo e lançamentos'}
};

// Hero: the headline lights up word by word, like a synced lyric line.
const heroTitle = document.querySelector('[data-sync]');
const timecode = document.querySelector('#timecode');
const timecodeBar = document.querySelector('.timecode-bar');
function formatTime(seconds) {
  const whole = Math.floor(seconds);
  return String(Math.floor(whole / 60)).padStart(2,'0')+':'+String(whole % 60).padStart(2,'0')+'.'+String(Math.floor((seconds - whole) * 100)).padStart(2,'0');
}
function syncHeadline() {
  const words = heroTitle.textContent.trim().split(/\s+/);
  heroTitle.innerHTML = words.map((word,index) => '<span class="w'+(index >= words.length - 2 ? ' accent' : '')+'" style="--i:'+index+'">'+word+'</span>').join(' ');
  const total = (words.length - 1) * .34 + .8;
  if (reducedMotion) {
    timecode.textContent = formatTime(total);
    return;
  }
  document.body.classList.remove('is-syncing');
  void heroTitle.offsetWidth;
  document.body.classList.add('is-syncing');
  const start = performance.now();
  const tick = now => {
    const elapsed = Math.min((now - start) / 1000, total);
    timecode.textContent = formatTime(elapsed);
    timecodeBar.style.setProperty('--progress', String(elapsed / total));
    if (elapsed < total) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

// Hero clip: with reduced motion it stays on its poster frame.
const featureVideo = document.querySelector('#feature-video');
if (reducedMotion || matchMedia("(max-width: 768px)").matches) {
  featureVideo.removeAttribute('autoplay');
  featureVideo.preload = 'none';
  featureVideo.pause();
} else {
  featureVideo.poster = "/sellos/assets/hero/estilos-genly.jpg";
  featureVideo.autoplay = true;
  featureVideo.play().catch(() => {});
}

// Published work reel: duplicated rows loop unless motion is reduced.
const reel = document.querySelector('[data-reel]');
const reelToggle = document.querySelector('#reel-toggle');
function setupReel() {
  if (reducedMotion) return;
  reel.querySelectorAll('.reel-track').forEach(track => {
    [...track.children].forEach(item => {
      const clone = item.cloneNode(true);
      clone.setAttribute('aria-hidden','true');
      track.appendChild(clone);
    });
  });
  reel.classList.add('is-moving');
  reelToggle.hidden = false;
}
function updateReelToggle() {
  const paused = reel.classList.contains('is-paused');
  reelToggle.setAttribute('aria-pressed',String(paused));
  reelToggle.textContent = paused ? tr('Reanudar','Resume','Retomar') : tr('Pausar','Pause','Pausar');
}
reelToggle.addEventListener('click',() => {
  reel.classList.toggle('is-paused');
  updateReelToggle();
});

// Lyric looks: same scene, switchable lyric styles.
const looks = {
  arco: {es:'Arco', en:'Arc', pt:'Arco'},
  recorte: {es:'Recorte', en:'Cut-out', pt:'Recorte'},
  perspectiva: {es:'Perspectiva 3D', en:'3D Perspective', pt:'Perspectiva 3D'},
  bloque: {es:'Bloque', en:'Block', pt:'Bloco'},
  romantico: {es:'Romántico', en:'Romantic', pt:'Romântico'},
  diptico: {es:'Díptico', en:'Diptych', pt:'Díptico'},
  duotono: {es:'Duotono', en:'Duotone', pt:'Duotom'},
  golpe: {es:'Golpe', en:'Punch', pt:'Golpe'},
  cosmico: {es:'Cósmico', en:'Cosmic', pt:'Cósmico'},
  cine: {es:'Cine', en:'Cinema', pt:'Cinema'}
};
const lookImage = document.querySelector('#look-image');
let selectedLook = 'arco';
function lookAlt(key) {
  return tr('Estilo de letra '+looks[key].es, looks[key].en+' lyric style', 'Estilo de letra '+looks[key].pt);
}
function setLook(key) {
  selectedLook = key;
  document.querySelectorAll('[data-look]').forEach(button => {
    button.setAttribute('aria-pressed',String(button.dataset.look === key));
    button.querySelector('span').textContent = looks[button.dataset.look][language];
  });
  document.querySelector('#look-name').textContent = looks[key][language];
  const src = document.querySelector('[data-look="'+key+'"]').dataset.src;
  if (lookImage.getAttribute('src') !== src) {
    lookImage.classList.add('is-swapping');
    const next = new Image();
    next.onload = next.onerror = () => {lookImage.src = src; lookImage.classList.remove('is-swapping');};
    next.src = src;
  }
  lookImage.alt = lookAlt(key);
}
document.querySelectorAll('[data-look]').forEach(button => button.addEventListener('click',() => setLook(button.dataset.look)));

// Pricing and hero CTAs preselect what the visitor wants to ask for.
document.querySelectorAll('a[data-plan]').forEach(link => link.addEventListener('click',() => {
  const option = document.querySelector('#brief input[name="plan"][value="'+link.dataset.plan+'"]');
  if (option) option.checked = true;
}));

// Sticky mobile CTA: visible between the hero and the inquiry.
const mobileCta = document.querySelector('.mobile-cta');
const ctaZones = new Map();
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(entries => {
    entries.forEach(entry => ctaZones.set(entry.target.id || 'hero', entry.isIntersecting));
    const visible = ctaZones.get('hero') === false && !ctaZones.get('consulta') && !ctaZones.get('piloto');
    mobileCta.classList.toggle('is-visible',visible);
    mobileCta.setAttribute('aria-hidden',String(!visible));
    mobileCta.tabIndex = visible ? 0 : -1;
  });
  observer.observe(document.querySelector('.hero'));
  observer.observe(document.querySelector('#consulta'));
  observer.observe(document.querySelector('#piloto'));
}

// Inquiry brief: prepared locally, sent by the visitor from their own email.
const briefForm = document.querySelector('#brief');
const briefPreview = document.querySelector('#brief-preview');
const companyInput = document.querySelector('#company');
const formStatus = document.querySelector('#form-status');
function selectedAssets() {
  return [...briefForm.querySelectorAll('input[name="assets"]:checked')].map(input => assetNames[language][input.value]);
}
function buildInquiry() {
  const company = companyInput.value.trim();
  const name = document.querySelector('#name').value.trim();
  const detail = document.querySelector('#detail').value.trim();
  const scope = briefForm.querySelector('input[name="scope"]:checked');
  const volume = document.querySelector('#volume').value;
  const date = document.querySelector('#deadline').value;
  const assets = selectedAssets().join(', ');
  const plan = briefForm.querySelector('input[name="plan"]:checked').value;
  const song = document.querySelector('#song').value.trim();
  if (language === 'pt') {
    return {subject:planNames.pt[plan].subject+' — '+company, body:'Oi Tomi, tudo bem?\n\n'+planNames.pt[plan].line+'\n\nGravadora/empresa: '+company+(name ? '\nContato: '+name : '')+'\nPrecisamos de: '+assets+(scope ? '\nPara: '+scopeNames.pt[scope.value] : '')+'\nMúsicas por mês: '+volume+'\nData desejada: '+(date || 'A combinar')+(song ? '\nMúsica: '+song : '')+(detail ? '\n\nDetalhes:\n'+detail : '')+(plan === 'sample' ? '\n\nDo que vocês precisam da nossa parte para a amostra?' : '\n\nPode nos mandar o que incluiria, prazo e preço?')+'\n\nObrigado'+(name ? ',\n'+name : '')+'\n'};
  }
  if (language === 'en') {
    return {subject:planNames.en[plan].subject+' — '+company, body:'Hi Tomi,\n\n'+planNames.en[plan].line+'\n\nLabel/company: '+company+(name ? '\nContact: '+name : '')+'\nWe need: '+assets+(scope ? '\nFor: '+scopeNames.en[scope.value] : '')+'\nSongs per month: '+volume+'\nTarget date: '+(date || 'To be agreed')+(song ? '\nSong: '+song : '')+(detail ? '\n\nDetails:\n'+detail : '')+(plan === 'sample' ? '\n\nWhat do you need from us for the sample?' : '\n\nCould you send us what it would include, timing and price?')+'\n\nThanks'+(name ? ',\n'+name : '')+'\n'};
  }
  return {subject:planNames.es[plan].subject+' — '+company, body:'Hola Tomi, ¿cómo va?\n\n'+planNames.es[plan].line+'\n\nSello/empresa: '+company+(name ? '\nContacto: '+name : '')+'\nNecesitamos: '+assets+(scope ? '\nPara: '+scopeNames.es[scope.value] : '')+'\nCanciones por mes: '+volume+'\nFecha objetivo: '+(date || 'A acordar')+(song ? '\nCanción: '+song : '')+(detail ? '\n\nDetalle:\n'+detail : '')+(plan === 'sample' ? '\n\n¿Qué necesitan de nuestro lado para la muestra?' : '\n\n¿Nos pasás qué incluiría, para cuándo y el precio?')+'\n\nGracias'+(name ? ',\n'+name : '')+'\n'};
}
function updatePreparedInquiry() {
  const inquiry = buildInquiry();
  document.querySelector('#prepared-message').value = inquiry.body;
  updateEmailLink();
}
function updateEmailLink() {
  const inquiry = {subject: buildInquiry().subject, body: document.querySelector('#prepared-message').value};
  document.querySelector('#open-email').href = 'mailto:tomas@genly.pro?subject='+encodeURIComponent(inquiry.subject)+'&body='+encodeURIComponent(inquiry.body);
}
briefForm.addEventListener('submit',event => {
  event.preventDefault();
  const firstAsset = briefForm.querySelector('input[name="assets"]');
  companyInput.setCustomValidity(companyInput.value.trim() ? '' : tr('Ingresá tu sello o empresa.','Enter your label or company.','Informe a gravadora ou empresa.'));
  firstAsset.setCustomValidity(selectedAssets().length ? '' : tr('Elegí al menos un formato.','Choose at least one format.','Escolha pelo menos um formato.'));
  if (!briefForm.reportValidity()) return;
  updatePreparedInquiry();
  countInteraction("draft_prepared");
  briefForm.hidden = true;
  briefPreview.hidden = false;
  const prepared = document.querySelector('#prepared-message');
  prepared.focus();
  prepared.scrollTop = 0;
  formStatus.textContent = tr('Listo el borrador. Todavía no se mandó nada.','Here’s your draft. Nothing has been sent.','Rascunho pronto. Nada foi enviado ainda.');
});
briefForm.addEventListener('input',event => event.target.setCustomValidity?.(''));
briefForm.addEventListener('change',() => briefForm.querySelector('input[name="assets"]').setCustomValidity(''));
document.querySelector('#edit-brief').addEventListener('click',() => {
  briefPreview.hidden = true;
  briefForm.hidden = false;
  companyInput.focus();
  formStatus.textContent = '';
});
document.querySelector('#copy-brief').addEventListener('click',async () => {
  const message = document.querySelector('#prepared-message');
  try {
    if (!navigator.clipboard?.writeText) throw new Error('Clipboard unavailable');
    await navigator.clipboard.writeText(message.value);
    countInteraction("copy_brief");
    formStatus.textContent = tr('Mensaje copiado. Pegalo en un correo a tomas@genly.pro.','Message copied. Paste it into an email to tomas@genly.pro.','Mensagem copiada. Cole num e-mail para tomas@genly.pro.');
  } catch {
    message.focus();
    message.select();
    formStatus.textContent = tr('Seleccioná y copiá el mensaje preparado, y envialo a tomas@genly.pro.','Select and copy the prepared message, then email tomas@genly.pro.','Selecione e copie a mensagem pronta e envie para tomas@genly.pro.');
  }
});

// Navigation and language.
function closeMenu() {
  document.querySelector('#menu-toggle').setAttribute('aria-expanded','false');
  document.querySelector('#navigation').classList.remove('is-open');
}
document.querySelector('#menu-toggle').addEventListener('click',() => {
  const toggle = document.querySelector('#menu-toggle');
  const open = toggle.getAttribute('aria-expanded') === 'true';
  toggle.setAttribute('aria-expanded',String(!open));
  document.querySelector('#navigation').classList.toggle('is-open',!open);
});
document.querySelectorAll('#navigation a').forEach(link => link.addEventListener('click',closeMenu));
document.addEventListener('keydown',event => {
  if (event.key === 'Escape' && document.querySelector('#menu-toggle').getAttribute('aria-expanded') === 'true') {
    closeMenu();
    document.querySelector('#menu-toggle').focus();
  }
});
syncHeadline();
setupReel();
setLook(selectedLook);
updateReelToggle();

briefForm.querySelector('button[type="submit"]').disabled = false;
const prepared = document.querySelector('#prepared-message');
const send = document.querySelector('#send-lead');
let attempt;
let lastPayload;
prepared.addEventListener('input', updateEmailLink);
document.querySelector('#open-email').addEventListener('click', () => countInteraction("open_email"));
send.addEventListener('click', async () => {
  if (send.disabled) return;
  const payload = {
    ...entryAttribution(), modality: 'studio',
    name: briefForm.elements.name.value.trim(),
    company: companyInput.value.trim(),
    email: briefForm.elements.email.value.trim(),
    volume: briefForm.elements.volume.value,
    message: prepared.value.trim(),
  };
  const snapshot = JSON.stringify(payload);
  if (snapshot !== lastPayload) {
    attempt = crypto.randomUUID();
    lastPayload = snapshot;
  }
  send.disabled = true;
  document.querySelector('#edit-brief').disabled = true;
  prepared.readOnly = true;
  try {
    const response = await fetch((import.meta.env.VITE_API_URL || '') + '/api/leads', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...payload, idempotency_key: attempt}),
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok || (await response.json()).ok !== true) throw new Error('lead');
    formStatus.textContent = tr('Recibimos tu consulta. Te responderemos por email.', 'Inquiry received. We will reply by email.', 'Consulta recebida. Responderemos por e-mail.');
    briefPreview.hidden = true;
    formStatus.tabIndex = -1;
    formStatus.focus();
  } catch {
    formStatus.textContent = tr('No pudimos confirmar la recepción. Reintentá o usá tu correo.', 'Delivery unconfirmed. Retry or use your email.', 'Recebimento não confirmado. Tente novamente ou use seu e-mail.');
    send.disabled = false;
    document.querySelector('#edit-brief').disabled = false;
    prepared.readOnly = false;
  }
});
