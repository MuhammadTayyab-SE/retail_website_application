(() => {
  'use strict';
  const editor = document.querySelector('[data-product-editor]');
  if (!editor) return;
  const form = editor.closest('form');
  const tabs = [...editor.querySelectorAll('[data-editor-tab]')];
  const panels = new Map([...editor.querySelectorAll('[data-editor-panel]')]
    .map(panel => [panel.dataset.editorPanel, panel]));
  const actions = editor.querySelector('[data-create-actions]');
  const previous = actions?.querySelector('[data-editor-previous]');
  const next = actions?.querySelector('[data-editor-next]');
  const save = actions?.querySelector('[data-editor-save]');
  const progress = actions?.querySelector('[data-editor-progress]');
  const preview = editor.querySelector('[data-product-preview]');
  let activeIndex = 0;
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

  function enhanceBooleanSwitches(root = editor) {
    root.querySelectorAll('input[type="checkbox"]').forEach(input => {
      const name = input.name || '';
      if (
        input.closest('.visually-hidden')
        || name.endsWith('-DELETE')
        || name.endsWith('-clear')
        || name.endsWith('_clear')
      ) {
        return;
      }
      input.classList.add('product-boolean-switch');
      input.setAttribute('role', 'switch');
      input.setAttribute('aria-checked', input.checked ? 'true' : 'false');
      if (input.id === 'id_is_active') input.setAttribute('aria-label', 'Product is active');
      if (input.id === 'id_variant_is_active') input.setAttribute('aria-label', 'Default variant is active');
      if (input.id === 'id_is_featured') input.setAttribute('aria-label', 'Featured product');
      if (name.endsWith('-is_active')) input.setAttribute('aria-label', 'Variant is active');
    });
  }

  editor.addEventListener('change', event => {
    if (event.target.matches('input[type="checkbox"].product-boolean-switch')) {
      event.target.setAttribute('aria-checked', event.target.checked ? 'true' : 'false');
    }
  });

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
    if (isWeightProduct()) select.value = 'default';
    if (select.selectedOptions[0]?.hidden) select.value = 'default';
    select.closest('.product-photo-selector').hidden = isWeightProduct()
      || [...select.options].filter(option => !option.hidden).length < 2;
    panel.querySelectorAll('[data-gallery-card]').forEach(card => {
      card.hidden = card.dataset.galleryCard !== select.value;
      if (!card.hidden && card.isConnected) globalThis.initializeProductGalleries?.(card);
    });
  }

  function updatePreview() {
    if (!preview) return;
    const basic = content('basic');
    const category = basic.querySelector('#id_category');
    const parent = basic.querySelector('#id_parent_category');
    const categoryLabel = category?.value ? category.selectedOptions[0]?.textContent : '';
    const parentLabel = parent?.value ? parent.selectedOptions[0]?.textContent : '';
    preview.querySelector('[data-preview-name]').textContent =
      basic.querySelector('#id_name')?.value.trim() || 'Not entered';
    preview.querySelector('[data-preview-category]').textContent =
      categoryLabel || parentLabel || 'Not selected';
    const active = !isWeightProduct() && content('availability').querySelector('#id_is_active')?.checked;
    preview.querySelector('[data-preview-status]').textContent = active ? 'Active' : 'Inactive';

    const source = content('photos').querySelector('[data-gallery-card="default"] .is-showcase img[src]');
    const image = preview.querySelector('[data-preview-image]');
    if (source && image.getAttribute('src') !== source.getAttribute('src')) image.src = source.src;
    if (!source) image.removeAttribute('src');
    image.hidden = !source;
    preview.querySelector('[data-preview-no-image]').hidden = Boolean(source);
  }

  function inventoryType() {
    return content('basic').querySelector('#id_inventory_type')?.value
      || (editor.hasAttribute('data-weight-product') ? 'weight' : '');
  }

  function isWeightProduct() {
    return inventoryType() === 'weight';
  }

  function syncInventoryType() {
    const weight = isWeightProduct();
    for (const key of ['variants', 'availability']) {
      const panel = content(key);
      panel.querySelectorAll('[data-weight-only]').forEach(node => { node.hidden = !weight; });
      panel.querySelectorAll('[data-each-variants], [data-stock-cards]').forEach(node => { node.hidden = weight; });
    }
    const unit = content('variants').querySelector('#id_unit');
    if (unit && inventoryType()) unit.value = weight ? 'kg' : 'each';
    const availability = content('availability');
    for (const id of ['opening_stock', 'low_stock_threshold', 'is_active']) {
      const input = availability.querySelector('#id_' + id);
      if (input) {
        const frame = input.closest('[data-each-availability]');
        if (frame) frame.hidden = weight;
      }
    }
    showGallery();
  }

  function activate(key, focusTab = false) {
    const panel = mount(key);
    enhanceBooleanSwitches(panel);
    tabs.forEach(tab => {
      const active = tab.dataset.editorTab === key;
      tab.tabIndex = active ? 0 : -1;
      tab.setAttribute('aria-selected', String(active));
      if (active && focusTab) tab.focus();
    });
    panels.forEach(section => { section.hidden = section !== panel; });
    if (key === 'basic') filterCategories();
    if (key === 'variants') {
      panel.querySelectorAll('[data-variant-card]').forEach(updateVariant);
      panel.querySelectorAll('.variant-extra').forEach(details => {
        if (details.querySelector(errors)) details.open = true;
      });
      refreshVariantList();
    }
    if (key === 'photos') showGallery();
    if (actions) {
      activeIndex = tabs.findIndex(tab => tab.dataset.editorTab === key);
      const finalStep = activeIndex === tabs.length - 1;
      previous.disabled = activeIndex === 0;
      next.hidden = finalStep;
      save.hidden = !finalStep;
      progress.textContent = `Step ${activeIndex + 1} of ${tabs.length}`;
      updatePreview();
    }
    return panel;
  }

  function addVariant() {
    if (isWeightProduct()) return;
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
    enhanceBooleanSwitches(editor);
    refreshVariantList();
    variants.querySelector('[data-variant-card="' + prefix + '"] input:not([type="hidden"])')?.focus();
  }

  function refreshVariantList() {
    const variants = content('variants');
    const count = variants.querySelector('[data-variant-count]');
    if (!count) return;
    const visibleCount = variants.querySelectorAll('[data-variant-card]:not([hidden])').length;
    count.textContent = '(' + visibleCount + ')';
    variants.querySelector('[data-variant-empty]').hidden = visibleCount > 0;
    const total = variants.querySelector('[name="variants-TOTAL_FORMS"]');
    const limit = variants.querySelector('[name="variants-MAX_NUM_FORMS"]');
    variants.querySelectorAll('[data-add-variant]').forEach(button => {
      button.disabled = Number(total?.value || 0) >= Number(limit?.value || 24);
    });
  }

  function updateVariant(card) {
    const key = card.dataset.variantCard;
    const name = card.querySelector('input[name$="-package_content"]')?.value.trim();
    const title = card.querySelector('[data-variant-title]');
    const deleted = card.querySelector('input[name$="-DELETE"]')?.checked ?? false;
    card.hidden = deleted;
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
    const remove = event.target.closest('[data-remove-variant]');
    if (remove) {
      const card = remove.closest('[data-variant-card]');
      card.querySelector('input[name$="-DELETE"]').checked = true;
      updateVariant(card);
      refreshVariantList();
      content('variants').querySelector('[data-add-variant]')?.focus();
    }
    const step = event.target.closest('[data-editor-previous], [data-editor-next]');
    if (step) {
      const offset = step === previous ? -1 : 1;
      const target = tabs[activeIndex + offset];
      if (target) activate(target.dataset.editorTab, true);
    }
    if (event.target.closest('[data-make-showcase], [data-photo-delete]')) updatePreview();
  });
  editor.addEventListener('change', event => {
    if (event.target.id === 'id_parent_category') filterCategories();
    if (event.target.id === 'id_inventory_type') syncInventoryType();
    if (event.target.matches('[data-gallery-select]')) showGallery();
    if (event.target.matches('input[type="checkbox"]')) {
      event.target.setAttribute('aria-checked', event.target.checked ? 'true' : 'false');
    }
    const card = event.target.closest('[data-variant-card]');
    if (card) updateVariant(card);
    updatePreview();
  });
  editor.addEventListener('input', event => {
    if (event.target.id === 'id_name') updatePreview();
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
  form.addEventListener('submit', () => {
    panels.forEach((unused, key) => mount(key));
    if (!isWeightProduct()) return;
    editor.querySelectorAll('[name^="variants-"], #id_opening_stock, #id_low_stock_threshold, #id_is_active')
      .forEach(field => { field.disabled = true; });
  });

  const invalidTab = ['basic', 'photos', 'variants', 'availability']
    .find(key => content(key).querySelector(errors));
  const initial = activate(invalidTab ?? 'basic');
  syncInventoryType();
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
