(() => {
  'use strict';
  document.querySelectorAll('[data-brand-editor]').forEach(editor => {
    const input = editor.querySelector('input[type="file"]');
    if (!input) return;
    const image = editor.querySelector('[data-brand-image]');
    const empty = editor.querySelector('[data-brand-image-empty]');
    const name = editor.querySelector('[data-brand-image-name]');
    const status = editor.querySelector('[data-brand-image-status]');
    const remove = editor.querySelector('[data-brand-image-remove]');
    const clear = editor.querySelector('input[name$="-clear"]');
    const original = image.getAttribute('src') || '';
    let objectUrl;
    function release() {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }
    function update() {
      release();
      const file = input.files[0];
      const removed = clear?.checked;
      const source = removed ? '' : file ? (objectUrl = URL.createObjectURL(file)) : original;
      if (source) image.src = source;
      else image.removeAttribute('src');
      image.hidden = !source;
      empty.hidden = Boolean(source);
      remove.hidden = !source;
      name.textContent = file && !removed ? file.name : original && !removed ? 'Current logo' : 'Logo preview';
      status.textContent = removed ? 'Logo will be removed when you save.' : file ? 'Selected photo preview. Save changes to upload it.' : 'Select a photo to preview it before saving.';
    }
    input.addEventListener('change', () => {
      if (input.files.length && clear) clear.checked = false;
      update();
    });
    clear?.addEventListener('change', () => {
      if (clear.checked) input.value = '';
      update();
    });
    remove.addEventListener('click', () => {
      input.value = '';
      if (clear) clear.checked = Boolean(original);
      update();
    });
    input.closest('form')?.addEventListener('reset', () => queueMicrotask(update));
    window.addEventListener('pagehide', release);
  });
  document.querySelectorAll('.brand-switch input[type="checkbox"]').forEach(input => {
    input.setAttribute('role', 'switch');
    const sync = () => input.setAttribute('aria-checked', String(input.checked));
    sync();
    input.addEventListener('change', sync);
  });

  const closeMenus = (except) => {
    document.querySelectorAll('.brand-more[aria-expanded="true"]').forEach(btn => {
      if (except && btn === except) return;
      btn.setAttribute('aria-expanded', 'false');
      const menu = document.getElementById(btn.getAttribute('aria-controls'));
      if (menu) menu.hidden = true;
    });
  };
  const placeMenu = (btn, menu) => {
    const r = btn.getBoundingClientRect();
    menu.hidden = false;
    const h = menu.offsetHeight || 120;
    menu.style.left = Math.max(8, r.right - 180) + 'px';
    menu.style.top = (r.bottom + h + 8 > window.innerHeight ? Math.max(8, r.top - h - 6) : r.bottom + 6) + 'px';
  };
  document.querySelectorAll('.brand-more').forEach(btn => {
    const menu = document.getElementById(btn.getAttribute('aria-controls'));
    if (!menu) return;
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = btn.getAttribute('aria-expanded') === 'true';
      closeMenus(btn);
      btn.setAttribute('aria-expanded', String(!open));
      if (open) { menu.hidden = true; return; }
      placeMenu(btn, menu);
    });
  });
  document.addEventListener('click', () => closeMenus());
  window.addEventListener('resize', () => closeMenus());
  window.addEventListener('scroll', () => closeMenus(), true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenus(); });

  const filterForm = document.getElementById('brand-filter-form');
  const status = document.getElementById('brand-status');
  const search = document.getElementById('brand-search');
  if (filterForm && status) status.addEventListener('change', () => filterForm.submit());
  if (filterForm && search) {
    let last = search.value;
    let timer;
    const submitIfChanged = () => { if (search.value !== last) { last = search.value; filterForm.submit(); } };
    search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(submitIfChanged, 350); });
    search.addEventListener('change', () => { clearTimeout(timer); submitIfChanged(); });
    search.addEventListener('search', () => { clearTimeout(timer); submitIfChanged(); });
  }
})();
