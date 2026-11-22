(() => {
  'use strict';
  const editor = document.querySelector('[data-product-editor]');
  if (!editor) return;
  const form = editor.closest('form');
  const tabs = [...editor.querySelectorAll('[data-editor-tab]')];
  const panels = new Map([...editor.querySelectorAll('[data-editor-panel]')]
    .map(panel => [panel.dataset.editorPanel, panel]));
  const errors = '.errorlist, .inline-related.errors';
  const content = key => {
    const panel = panels.get(key);
    return panel.querySelector('template[data-panel-content]')?.content ?? panel;
  };

  function mount(key) {
    const panel = panels.get(key);
    const template = panel.querySelector('template[data-panel-content]');
    if (template) template.replaceWith(template.content);
    return panel;
  }

  function filterCategories() {
    const parent = editor.querySelector('#id_parent_category');
    const category = editor.querySelector('#id_category');
    if (!parent || !category) return;
    [...category.options].forEach(option => {
      option.hidden = option.value !== '' && option.dataset.parent !== parent.value;
    });
    if (category.selectedOptions[0]?.hidden) category.value = '';
  }

  function showGallery() {
    const panel = content('photos');
    const select = panel.querySelector('[data-gallery-select]');
    if (!select) return;
    if (select.selectedOptions[0]?.hidden) select.value = 'default';
    select.closest('.product-photo-selector').hidden = [...select.options].filter(option => !option.hidden).length < 2;
    panel.querySelectorAll('[data-gallery-card]').forEach(card => {
      card.hidden = card.dataset.galleryCard !== select.value;
      if (!card.hidden && card.isConnected) globalThis.initializeProductGalleries?.(card);
    });
  }

  function activate(key, focusTab = false) {
    const panel = mount(key);
    tabs.forEach(tab => {
      const active = tab.dataset.editorTab === key;
      tab.tabIndex = active ? 0 : -1;
      tab.setAttribute('aria-selected', String(active));
      if (active && focusTab) tab.focus();
    });
    panels.forEach(section => { section.hidden = section !== panel; });
    if (key === 'basic') filterCategories();
    if (key === 'photos') showGallery();
    return panel;
  }

  function addVariant() {
    const variants = content('variants');
    const total = variants.querySelector('input[name="variants-TOTAL_FORMS"]');
    const maximum = variants.querySelector('input[name="variants-MAX_NUM_FORMS"]');
    if (!total || Number(total.value) >= Number(maximum?.value || 24)) return;
    const prefix = 'variants-' + total.value;
    for (const [tab, name, target] of [
      ['variants', 'variant', 'variant-cards'],
      ['photos', 'gallery', 'gallery-cards'],
      ['availability', 'stock', 'stock-cards'],
    ]) {
      const section = content(tab);
      const template = section.querySelector('template[data-new-' + name + ']');
      const instance = document.createElement('template');
      instance.innerHTML = template.innerHTML.replaceAll('variants-__prefix__', prefix);
      section.querySelector('[data-' + target + ']').append(instance.content);
    }
    const select = content('photos').querySelector('[data-gallery-select]');
    select.add(new Option('New variant', prefix));
    total.value = String(Number(total.value) + 1);
    variants.querySelector('[data-variant-card="' + prefix + '"] input:not([type="hidden"])')?.focus();
  }

  function updateVariant(card) {
    const key = card.dataset.variantCard;
    const name = card.querySelector('input[name$="-package_content"]')?.value.trim();
    const title = card.querySelector('[data-variant-title]');
    const deleted = card.querySelector('input[name$="-DELETE"]')?.checked ?? false;
    if (name && title) title.textContent = name;
    const stock = content('availability').querySelector('[data-stock-card="' + key + '"]');
    if (stock) {
      stock.hidden = deleted;
      if (title) stock.querySelector('[data-variant-title]').textContent = title.textContent;
    }
    const option = [...content('photos').querySelector('[data-gallery-select]').options]
      .find(option => option.value === key);
    if (option) {
      option.hidden = deleted;
      if (title) option.textContent = title.textContent;
    }
    showGallery();
  }

  editor.addEventListener('click', event => {
    const tab = event.target.closest('[data-editor-tab]');
    if (tab) activate(tab.dataset.editorTab);
    if (event.target.closest('[data-add-variant]')) addVariant();
  });
  editor.addEventListener('change', event => {
    if (event.target.id === 'id_parent_category') filterCategories();
    if (event.target.matches('[data-gallery-select]')) showGallery();
    const card = event.target.closest('[data-variant-card]');
    if (card) updateVariant(card);
  });
  editor.addEventListener('input', event => {
    if (!event.target.matches('input[name$="-package_content"]')) return;
    const card = event.target.closest('[data-variant-card]');
    if (card) updateVariant(card);
  });
  editor.addEventListener('keydown', event => {
    const tab = event.target.closest('[data-editor-tab]');
    if (!tab) return;
    const index = tabs.indexOf(tab);
    const next = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    activate(tabs[next].dataset.editorTab, true);
  });
  form.addEventListener('submit', () => panels.forEach((unused, key) => mount(key)));

  const invalidTab = ['basic', 'photos', 'variants', 'availability']
    .find(key => content(key).querySelector(errors));
  const initial = activate(invalidTab ?? 'basic');
  if (invalidTab === 'photos') {
    const invalidGallery = [...initial.querySelectorAll('[data-gallery-card]')]
      .find(card => card.querySelector(errors));
    if (invalidGallery) {
      initial.querySelector('[data-gallery-select]').value = invalidGallery.dataset.galleryCard;
      showGallery();
    }
  }
  if (invalidTab) initial.focus();
})();
