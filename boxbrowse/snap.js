// boxbrowse page walker. Runs inside each frame.
// args: {mode:'snap'|'peek', start:int, frameKey:str, docToken:str}
(args) => {
  const {mode, start, docToken, images} = args;
  let n = start;
  const items = [];      // interactive elements
  const heads = [];      // headings / alerts, in page order
  const IROLES = new Set(['button','link','checkbox','radio','textbox','searchbox','combobox','listbox','option',
    'menuitem','menuitemcheckbox','menuitemradio','tab','switch','slider','spinbutton','treeitem']);
  const clean = (s, max=80) => {
    if (!s) return '';
    s = String(s).replace(/\s+/g, ' ').trim();
    return s.length > max ? s.slice(0, max - 1) + '…' : s;
  };
  if (mode === 'snap') { window.__bbDoc = docToken; }
  const sameDoc = window.__bbDoc === docToken;

  const roleOf = (el) => {
    const r = el.getAttribute('role');
    if (r) return r.split(' ')[0];
    const t = el.tagName;
    if (t === 'A') return el.hasAttribute('href') ? 'link' : '';
    if (t === 'BUTTON' || t === 'SUMMARY') return 'button';
    if (t === 'SELECT') return el.multiple || el.size > 1 ? 'listbox' : 'combobox';
    if (t === 'TEXTAREA') return 'textbox';
    if (t === 'INPUT') {
      const ty = (el.type || 'text').toLowerCase();
      return ({checkbox:'checkbox', radio:'radio', button:'button', submit:'button', reset:'button', image:'button',
               range:'slider', number:'spinbutton', search:'searchbox', file:'file', hidden:''})[ty] ?? 'textbox';
    }
    if (el.isContentEditable && (!el.parentElement || !el.parentElement.isContentEditable)) return 'textbox';
    return '';
  };
  const byId = (el, id) => { const root = el.getRootNode(); return (root.getElementById ? root.getElementById(id) : null) || document.getElementById(id); };
  const nearbyLabel = (el) => {
    // previous sibling text or wrapping container's first text, short
    let p = el.previousElementSibling;
    for (let i = 0; p && i < 2; i++, p = p.previousElementSibling) {
      if (p.hasAttribute('data-bb') || p.querySelector('[data-bb],input,button,select,textarea,a[href]')) break;
      const tx = clean(p.innerText, 60); if (tx) return tx;
    }
    const par = el.parentElement;
    if (par) {
      const lab = par.querySelector('label,legend,.label,[class*=label]');
      if (lab && lab !== el && !lab.contains(el)) { const tx = clean(lab.innerText, 60); if (tx) return tx; }
    }
    return '';
  };
  const iconHint = (el) => {
    const svgT = el.querySelector && el.querySelector('svg title'); if (svgT) return clean(svgT.textContent, 40);
    const use = el.querySelector && el.querySelector('use'); 
    if (use) { const h = use.getAttribute('href') || use.getAttribute('xlink:href') || ''; const m = h.split('#')[1]; if (m) return 'icon ' + m.replace(/^(icon|i)[-_]/, ''); }
    const cls = ((el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className) || '') + ' ' +
      [...(el.querySelectorAll ? el.querySelectorAll('[class]') : [])].slice(0, 3).map(c => typeof c.className === 'string' ? c.className : '').join(' ');
    const m = cls.match(/(?:icon|fa|bi|mdi|glyph|wt-icon)[-_]([a-z][a-z0-9-]{2,24})/i);
    if (m) return 'icon ' + m[1];
    return '';
  };
  const labelText = (l) => { const c = l.cloneNode(true); c.querySelectorAll('select,input,textarea,button,option').forEach(x => x.remove()); return c.textContent; };
  const ctxOf = (el, name) => {
    let a = el.parentElement;
    for (let i = 0; a && i < 4; i++, a = a.parentElement) {
      const tx = clean((a.innerText || '').replace(name, ' '), 40);
      if (tx && tx.length > 1) return tx;
    }
    return '';
  };
  const nameOf = (el, role) => {
    let s = el.getAttribute('aria-label');
    if (!s) { const lb = el.getAttribute('aria-labelledby'); if (lb) s = lb.split(/\s+/).map(id => { const e = byId(el, id); return e ? e.innerText || e.textContent : ''; }).join(' '); }
    const t = el.tagName;
    if (!s && el.labels && el.labels.length) s = [...el.labels].map(labelText).join(' ');
    if (!s && t === 'INPUT' && ['submit','button','reset'].includes(el.type)) s = el.value || (el.type === 'submit' ? 'Submit' : '');
    if (!s && t === 'INPUT' && el.type === 'image') s = el.alt;
    if (!s && ['listbox','menu','tablist','tree','grid'].includes(role)) { const k = el.querySelectorAll('[role=option],[role=menuitem],[role=tab],[role=treeitem]').length; s = role + ' with ' + k + ' items'; }
    if (!s && !['INPUT','TEXTAREA','SELECT'].includes(t)) s = el.innerText;
    if (!s) s = el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('alt');
    if (!s && el.querySelector) { const im = el.querySelector('img[alt],[title]'); if (im) s = im.getAttribute('alt') || im.getAttribute('title'); }
    if (!s && ['INPUT','TEXTAREA','SELECT'].includes(t)) s = nearbyLabel(el);
    if (!s) s = iconHint(el);
    if (!s && el.getAttribute('aria-describedby')) { const e = byId(el, el.getAttribute('aria-describedby')); if (e) s = e.innerText; }
    if (!s && (role === 'img' || role === 'canvas' || role === 'video')) { const src = el.currentSrc || el.src || ''; s = (role === 'canvas' ? 'canvas ' + (el.id || el.width + 'x' + el.height) : role + ' ' + (src.split('/').pop().split('?')[0].slice(0, 40) || 'inline')); }
    if (!s && role === 'link') { const h = el.getAttribute('href') || ''; s = 'link to ' + h.replace(/^https?:\/\/[^/]+/, '').slice(0, 50); }
    if (!s) { const nm = el.getAttribute('name') || el.id; if (nm && !/\d{4,}/.test(nm)) s = nm.replace(/[-_]+/g, ' '); }
    if (!s) s = 'unlabeled ' + (role || el.tagName.toLowerCase());
    if (/^(icon|icon wrapper|icon smaller|icon larger|svg|image)$/i.test(s) && role === 'link') { const h = (el.getAttribute('href') || '').replace(/^https?:\/\/[^/]+/, '').split(/[?#]/)[0]; if (h) s = 'link to ' + h.slice(0, 50); }
    else if (/^(icon|icon wrapper|icon smaller|icon larger)$/i.test(s)) s = 'unlabeled ' + (role || 'control') + ' (icon)';
    return clean(s);
  };
  const stateOf = (el, role) => {
    const st = [];
    const t = el.tagName;
    if (t === 'INPUT' && ['checkbox','radio'].includes(el.type)) st.push(el.checked ? 'checked' : 'unchecked');
    else if (el.getAttribute('aria-checked')) st.push(el.getAttribute('aria-checked') === 'true' ? 'checked' : 'unchecked');
    if (t === 'SELECT') { const o = el.selectedOptions && el.selectedOptions[0]; st.push('= "' + clean(o ? o.text : '', 40) + '"');
      st.push('options: ' + [...el.options].slice(0, 6).map(o => clean(o.text, 20)).join(' | ') + (el.options.length > 6 ? ' …' : '')); }
    else if ((t === 'INPUT' || t === 'TEXTAREA') && !['checkbox','radio','submit','button','reset','image','file'].includes(el.type)) {
      if (el.type === 'password') { if (el.value) st.push('= "••••"'); }
      else if (el.value) st.push('= "' + clean(el.value, 40) + '"');
    } else if (role === 'combobox' && t !== 'INPUT' && el.innerText && clean(el.innerText, 40) !== clean(el.getAttribute('aria-label') || '', 40)) st.push('= "' + clean(el.innerText, 40) + '"');
    else if (el.isContentEditable && el.innerText.trim()) st.push('= "' + clean(el.innerText, 40) + '"');
    if (t === 'INPUT' && el.type === 'file') st.push(el.files && el.files.length ? 'file: ' + clean(el.files[0].name, 30) : 'file upload');
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') st.push('disabled');
    if (el.required || el.getAttribute('aria-required') === 'true') st.push('required');
    let inv = el.getAttribute('aria-invalid') === 'true';
    try { if (el.matches(':user-invalid')) inv = true; } catch (e) {}
    if (inv) { let msg = el.validationMessage;
      if (!msg && el.getAttribute('aria-describedby')) { const e = byId(el, el.getAttribute('aria-describedby').split(' ')[0]); if (e) msg = e.innerText; }
      if (!msg && el.getAttribute('aria-errormessage')) { const e = byId(el, el.getAttribute('aria-errormessage')); if (e) msg = e.innerText; }
      st.push('invalid' + (msg ? ': ' + clean(msg, 60) : '')); }
    if (t === 'INPUT' && ['date','datetime-local','month','week','time','color','email','tel','url','number'].includes(el.type)) st.unshift('type=' + el.type);
    if (el.getAttribute('draggable') === 'true') st.push('draggable');
    if (el.getAttribute('aria-haspopup') && el.getAttribute('aria-haspopup') !== 'false') st.push('has popup');
    if (el.getAttribute('aria-pressed') === 'true') st.push('pressed');
    if (el.tagName === 'INPUT' && el.type === 'range') st.push(`range ${el.min || 0}–${el.max || 100}`);
    const ex = el.getAttribute('aria-expanded'); if (ex) st.push(ex === 'true' ? 'expanded' : 'collapsed');
    if (el.getAttribute('aria-selected') === 'true') st.push('selected');
    if (el.getAttribute('aria-current') && el.getAttribute('aria-current') !== 'false') st.push('current');
    return st.join(', ');
  };
  const keyAttrs = (el) => {
    const parts = [];
    const stable = (v) => v && v.length < 40 && !/\d{3,}|[a-f0-9]{8,}|^:r|^ember|^react/i.test(v);
    if (stable(el.id)) parts.push('#' + el.id);
    const nm = el.getAttribute('name'); if (stable(nm)) parts.push('name=' + nm);
    if (el.tagName === 'INPUT') parts.push('type=' + (el.type || 'text'));
    const tid = el.getAttribute('data-testid') || el.getAttribute('data-test-id') || el.getAttribute('data-selector');
    if (stable(tid)) parts.push('test=' + tid);
    if (el.tagName === 'A') { const h = (el.getAttribute('href') || '').replace(/^https?:\/\/[^/]+/, '').split(/[?#]/)[0].replace(/\/\d+(?=\/|$)/g, '/:n'); if (h) parts.push('href=' + h.slice(0, 40)); }
    return parts.join(' ');
  };
  const isPointerish = (el) => {
    if (!(el instanceof HTMLElement)) return false;
    if (el.hasAttribute('onclick') || (el.hasAttribute('tabindex') && el.tabIndex >= 0)) return true;
    if (!['DIV','SPAN','LI','IMG','SVG','LABEL','TD'].includes(el.tagName.toUpperCase())) return false;
    const cs = getComputedStyle(el);
    if (cs.cursor !== 'pointer') return false;
    const p = el.parentElement; if (p && getComputedStyle(p).cursor === 'pointer') return false;
    return true;
  };
  const visible = (el) => {
    if (el.checkVisibility && !el.checkVisibility({opacityProperty: true, visibilityProperty: true})) {
      // file/checkbox inputs are often visually hidden behind a styled label; keep them
      if (!(el.tagName === 'INPUT' && ['file','checkbox','radio'].includes(el.type))) return false;
    }
    const r = el.getBoundingClientRect();
    if (r.width < 1 && r.height < 1 && !(el.tagName === 'INPUT' && ['file','checkbox','radio'].includes(el.type))) return false;
    return true;
  };
  const vh = window.innerHeight;
  // topmost open modal dialog (if any): items inside it are flagged so the caller can hide the background
  let modalEl = null;
  for (const d of document.querySelectorAll('dialog[open],[aria-modal="true"]')) {
    try { if (d.checkVisibility && d.checkVisibility() && d.innerText.trim().length > 0) modalEl = d; } catch (e) {}
  }
  const inModal = (el) => !!(modalEl && modalEl.contains(el));
  const walk = (root) => {
    const kids = root.children || [];
    for (const el of kids) {
      const tag = el.tagName;
      if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT' || tag === 'TEMPLATE') continue;
      if (mode === 'snap' && el.hasAttribute && el.hasAttribute('data-bb')) el.removeAttribute('data-bb');
      let role = roleOf(el);
      if (/^H[1-6]$/.test(tag) || role === 'heading') {
        if (visible(el)) { const tx = clean(el.innerText, 100); if (tx) heads.push({modal: inModal(el), kind: 'heading', level: (/^H[1-6]$/.test(tag) ? +tag[1] : (parseInt(el.getAttribute('aria-level')) || 2)), text: tx, order: n}); }
      } else if (role === 'dialog' || role === 'alertdialog' || (tag === 'DIALOG' && el.open)) {
        if (visible(el)) { const lb = el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') && byId(el, el.getAttribute('aria-labelledby')) ? byId(el, el.getAttribute('aria-labelledby')).innerText : '') || (el.querySelector('h1,h2,h3') || {}).innerText || clean(el.innerText, 60);
          heads.push({modal: true, kind: 'dialog', text: 'dialog open: ' + clean(lb, 80) + (el.getAttribute('aria-modal') === 'true' || (tag === 'DIALOG' && el.matches(':modal')) ? ' (modal)' : ''), order: n}); }
      } else if (role === 'tooltip') {
        if (visible(el)) { const tx = clean(el.innerText, 120); if (tx) heads.push({modal: inModal(el), kind: 'tooltip', text: 'tooltip: ' + tx, order: n}); }
      } else if (role === 'alert' || role === 'status' || (el.getAttribute('aria-live') && el.getAttribute('aria-live') !== 'off')) {
        if (visible(el)) { const tx = clean(el.innerText, 140); if (tx) heads.push({modal: inModal(el), kind: 'alert', text: tx, order: n}); }
      }
      let inter = role && (IROLES.has(role) || role === 'file');
      if (!inter && !role && isPointerish(el)) { role = 'clickable'; inter = true; }
      if (!inter && el.getAttribute('draggable') === 'true') { role = 'draggable'; inter = true; }
      let peek = '';
      if (tag === 'IFRAME' || tag === 'EMBED' || tag === 'OBJECT') {
        const src = el.src || el.data || el.getAttribute('src') || '';
        if (/captcha|recaptcha|hcaptcha|turnstile|challenges\.cloudflare|arkoselabs|funcaptcha|datadome/i.test(src + ' ' + (el.title || ''))) { role = 'captcha'; peek = 'captcha / bot check (a human must solve it)'; inter = true; }
        else if (/\.pdf(\?|#|$)/i.test(src) || /pdf/i.test(el.type || '')) { role = 'pdf'; peek = 'PDF viewer (download it, or peek/ocr)'; inter = true; }
      }
      if (!inter && (tag === 'CANVAS' || (images && (tag === 'IMG' || role === 'img' || tag === 'VIDEO')))) {
        const r0 = el.getBoundingClientRect();
        if (r0.width >= 16 && r0.height >= 16) { role = tag === 'CANVAS' ? 'canvas' : (tag === 'VIDEO' ? 'video' : 'img'); inter = true;
          if (tag === 'CANVAS') peek = 'canvas-drawn content (ocr N or peek N)'; }
      }
      if (role === 'option' && el.tagName === 'OPTION') inter = false;
      if (inter && visible(el)) {
        let id;
        const had = el.getAttribute('data-bb');
        if (mode === 'peek' && had && sameDoc) id = +had;
        else { id = ++n; el.setAttribute('data-bb', String(id)); }
        const r = el.getBoundingClientRect();
        const name = nameOf(el, role);
        if (!peek && (name.startsWith('unlabeled') || name.startsWith('link to')) && el.querySelector && el.querySelector('img,svg,canvas,picture,[style*="background-image"]'))
          peek = 'image-only ' + role + ' (no text label)';
        items.push({modal: inModal(el) || (!!modalEl && role === 'option'), id, role, name, peek, state: stateOf(el, role), key: keyAttrs(el), ctx: ctxOf(el, name),
          inView: r.bottom > 0 && r.top < vh, isNew: !had || !sameDoc});
        // do not descend into native controls; do descend into containers with role (e.g. listbox)
        if (['A','BUTTON','INPUT','SELECT','TEXTAREA'].includes(tag)) { if (el.shadowRoot) walk(el.shadowRoot); continue; }
      }
      if (el.shadowRoot) walk(el.shadowRoot);
      walk(el);
    }
  };
  walk(document.documentElement);
  return {hasModal: !!modalEl, items, heads, next: n, url: location.href, title: document.title, sameDoc};
}
