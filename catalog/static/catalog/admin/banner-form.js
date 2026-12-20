(() => {
  'use strict';
  const $ = window.django.jQuery;
  $(() => {
    const placement = document.querySelector('[data-banner-placement]');
    const mode = document.querySelector('[data-banner-target-mode]');
    if (!placement || !mode) return;

    const form = placement.form;
    const frames = JSON.parse(document.querySelector('#banner-placement-frames')?.textContent || '{}');
    const category = document.querySelector('#id_placement_category');
    const categoryRow = category?.closest('[data-banner-field]');
    const targetFields = [
      'category', 'subcategory', 'brand', 'product', 'sale_only', 'min_price', 'max_price',
    ].map(name => document.querySelector(`#id_${name}`)).filter(Boolean);
    const unavailable = new Set(targetFields.filter(field => field.disabled));
    const categoryUnavailable = category?.disabled;
    const original = document.querySelector('[data-original-banner-placement]');
    const originalPlacement = original?.dataset.originalBannerPlacement;
    const targetCategory = document.querySelector('#id_category');
    const filterSection = document.querySelector('[data-banner-filters]');
    const publication = form.elements.namedItem('publication');
    const status = document.querySelector('[data-banner-status]');
    const summary = document.querySelector('[data-banner-summary]');
    let targetingEdited = Boolean(originalPlacement);
    const show = (element, visible) => {
      if (element) element.hidden = !visible && !element.querySelector('.errorlist');
    };
    const selectedTarget = () => mode.querySelector('input:checked')?.value;
    const syncPlacement = () => {
      const usesCategory = placement.value === 'home.category.rail';
      show(categoryRow, usesCategory);
      if (category) category.disabled = !usesCategory || categoryUnavailable;
    };
    const syncTargets = () => {
      const filtered = selectedTarget() === 'filtered';
      show(filterSection, filtered);
      targetFields.forEach(field => {
        field.disabled = !filtered || unavailable.has(field);
      });
    };
    const syncPublication = () => {
      const carousel = frames[placement.value]?.carousel;
      show(document.querySelector('[data-banner-schedule]'), publication.value === 'scheduled');
      show(document.querySelector('[data-banner-field="priority"]'), !carousel);
      show(document.querySelector('[data-banner-field="display_order"]'), carousel);
      const archived = original?.hasAttribute('data-banner-archived');
      const active = form.elements.namedItem('is_active').checked && !archived;
      const state = archived ? 'Archived' : active ? 'Active' : 'Inactive';
      status.textContent = state;
      status.dataset.status = active ? 'active' : 'inactive';

      const categoryText = placement.value === 'home.category.rail' && category?.value
        ? ` · ${category.selectedOptions[0].text}` : '';
      const placementText = placement.value ? placement.selectedOptions[0].text + categoryText : 'Choose a placement';
      const count = targetFields.reduce((total, field) => {
        if (field.disabled) return total;
        if (field.multiple) return total + field.selectedOptions.length;
        return total + Number(field.type === 'checkbox' ? field.checked : field.value !== '');
      }, 0);
      const destination = selectedTarget() === 'filtered'
        ? `Selected filters${count ? ` (${count})` : ''}` : 'All products';
      summary.querySelector('[data-summary-placement]').textContent = placementText;
      summary.querySelector('[data-summary-target]').textContent = `Shop · ${destination}`;
      summary.querySelector('[data-summary-publication]').textContent =
        `${publication.selectedOptions[0].text} · ${state}${form.elements.namedItem('is_default').checked ? ' · Default' : ''}`;
      summary.hidden = false;
    };
    $('[data-banner-lookup]').each(function () {
      $(this).select2({
        width: '100%',
        theme: 'admin-autocomplete',
        allowClear: true,
        placeholder: this.dataset.bannerPlaceholder,
        ajax: {
          url: this.dataset.bannerLookup,
          delay: 250,
          data: ({ term, page }) => ({ q: term || '', page: page || 1 }),
        },
      });
    });
    placement.addEventListener('change', syncPlacement);
    mode.addEventListener('change', () => {
      targetingEdited = true;
      syncTargets();
    });
    for (const field of targetFields) {
      $(field).on('change', () => { targetingEdited = true; });
    }
    if (category && targetCategory) {
      $(category).on('select2:select', ({ params }) => {
        if (targetingEdited || unavailable.has(targetCategory)) return;
        const { id, text } = params.data;
        targetCategory.replaceChildren(new Option(text, id, true, true));
        mode.querySelector('input[value="filtered"]').checked = true;
        syncTargets();
        $(targetCategory).trigger('change.select2');
        syncPublication();
      });
    }
    syncPlacement();
    syncTargets();
    $(form).on('change', 'select, input', syncPublication);
    form.addEventListener('input', event => {
      if (event.target.matches('[data-banner-field="min_price"] input, [data-banner-field="max_price"] input')) syncPublication();
    });
    syncPublication();

    const review = document.querySelector('#id_review_crop');
    const dimensions = (key, device) => frames[key]?.[device] || frames[key]?.desktop;
    const syncReview = () => {
      if (!review) return;
      const changed = originalPlacement && ['desktop', 'mobile'].some(device => {
        const oldSize = dimensions(originalPlacement, device);
        const newSize = dimensions(placement.value, device);
        return oldSize && newSize && oldSize[0] * newSize[1] !== newSize[0] * oldSize[1];
      });
      show(review.closest('[data-banner-field]'), changed);
      review.required = Boolean(changed);
    };
    placement.addEventListener('change', () => {
      if (review) review.checked = false;
      syncReview();
    });
    syncReview();

    const tabList = document.querySelector('.banner-device-tabs');
    const tabs = Array.from(tabList.querySelectorAll('[data-device-tab]'));
    const panels = Array.from(document.querySelectorAll('[data-device-panel]'));
    const mobileErrors = document.querySelector('[data-banner-unsupported-mobile-errors]');
    let activeDevice = panels[1].querySelector('.errorlist') && !panels[0].querySelector('.errorlist')
      ? 'mobile' : 'desktop';
    const showDevice = (device, focus = false) => {
      const mobileAvailable = Boolean(frames[placement.value]?.mobile);
      activeDevice = mobileAvailable ? device : 'desktop';
      tabList.hidden = false;
      if (mobileErrors) mobileErrors.hidden = mobileAvailable;
      for (const tab of tabs) {
        const selected = tab.dataset.deviceTab === activeDevice;
        tab.hidden = tab.dataset.deviceTab === 'mobile' && !mobileAvailable;
        tab.setAttribute('aria-selected', String(selected));
        tab.tabIndex = selected ? 0 : -1;
        if (selected && focus) tab.focus();
      }
      for (const panel of panels) {
        panel.setAttribute('role', 'tabpanel');
        panel.setAttribute('aria-labelledby', `banner-${panel.dataset.devicePanel}-tab`);
        panel.hidden = panel.dataset.devicePanel !== activeDevice;
      }
    };
    for (const tab of tabs) {
      tab.addEventListener('click', () => showDevice(tab.dataset.deviceTab));
      tab.addEventListener('keydown', event => {
        const visible = tabs.filter(item => !item.hidden);
        const index = visible.indexOf(tab);
        const next = {
          ArrowLeft: visible[(index - 1 + visible.length) % visible.length],
          ArrowRight: visible[(index + 1) % visible.length],
          Home: visible[0],
          End: visible[visible.length - 1],
        }[event.key];
        if (next) {
          event.preventDefault();
          showDevice(next.dataset.deviceTab, true);
        }
      });
    }
    placement.addEventListener('change', () => showDevice(activeDevice));
    showDevice(activeDevice);

    document.querySelectorAll('[data-banner-artwork]').forEach(editor => {
      const input = editor.querySelector('input[type="file"]');
      const device = input.dataset.device;
      const clear = editor.querySelector('input[type="checkbox"]');
      const cropField = document.querySelector(`#id_${device}_crop`);
      const image = editor.querySelector('img');
      const frame = editor.querySelector('[data-banner-frame]');
      const empty = editor.querySelector('[data-banner-empty]');
      const controls = editor.querySelector('[data-banner-crop-controls]');
      const status = editor.querySelector('[data-banner-crop-status]');
      const upload = editor.querySelector('[data-banner-upload]');
      const uploadTitle = editor.querySelector('[data-banner-upload-title]');
      const uploadHint = editor.querySelector('[data-banner-upload-hint]');
      const fileStatus = editor.querySelector('[data-banner-file-status]');
      const discardUpload = editor.querySelector('[data-banner-discard-upload]');
      const sliders = [...editor.querySelectorAll('[data-crop-key]')];
      const defaults = { x: 50, y: 50, zoom: 100 };
      let saved = { ...defaults };
      try { Object.assign(saved, JSON.parse(cropField.value || '{}')); } catch { /* Form validates crop. */ }
      let cropBeforeUpload;
      let objectUrl;
      const paint = ({ x, y, zoom }) => {
        const position = `${x}% ${y}%`;
        image.style.objectPosition = position;
        image.style.transformOrigin = position;
        image.style.transform = `scale(${zoom / 100})`;
      };
      const readSliders = () => Object.fromEntries(
        sliders.map(slider => [slider.dataset.cropKey, Number(slider.value)]),
      );
      const showSaved = () => {
        for (const slider of sliders) slider.value = saved[slider.dataset.cropKey];
        paint(saved);
      };
      const loadImage = () => {
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        const file = input.files[0];
        objectUrl = file ? URL.createObjectURL(file) : null;
        const source = clear?.checked ? null : objectUrl || input.dataset.previewUrl;
        image.hidden = !source;
        controls.hidden = !source;
        empty.hidden = Boolean(source);
        if (source) image.src = source;
        else image.removeAttribute('src');
        fileStatus.textContent = clear?.checked ? 'Will be removed' : file ? 'New image' : source ? 'Saved image' : 'No image';
        uploadTitle.textContent = source ? 'Replace image' : 'Choose an image';
        uploadHint.textContent = file?.name || 'Browse files or drop an image here';
        discardUpload.hidden = !file;
        status.textContent = '';
        showSaved();
      };
      const resize = () => {
        const size = dimensions(placement.value, device);
        const hint = editor.querySelector('[data-banner-dimensions]');
        frame.style.aspectRatio = size ? `${size[0]} / ${size[1]}` : '';
        hint.textContent = size ? `${size[0]} × ${size[1]} px` : 'Choose a placement for artwork dimensions';
      };
      input.addEventListener('change', () => {
        if (input.files[0]) {
          if (clear) clear.checked = false;
          cropBeforeUpload ??= saved;
          saved = { ...defaults };
          cropField.value = JSON.stringify(saved);
        }
        loadImage();
      });
      for (const eventName of ['dragenter', 'dragover', 'dragleave']) {
        upload.addEventListener(eventName, event => {
          event.preventDefault();
          upload.toggleAttribute('data-dragging', eventName !== 'dragleave');
        });
      }
      upload.addEventListener('drop', event => {
        event.preventDefault();
        upload.removeAttribute('data-dragging');
        const file = event.dataTransfer.files[0];
        if (!file) return;
        const files = new DataTransfer();
        files.items.add(file);
        input.files = files.files;
        input.dispatchEvent(new Event('change', { bubbles: true }));
      });
      discardUpload.addEventListener('click', () => {
        input.value = '';
        saved = cropBeforeUpload || saved;
        cropBeforeUpload = null;
        cropField.value = JSON.stringify(saved);
        loadImage();
        input.focus();
      });
      clear?.addEventListener('change', () => {
        if (clear.checked) input.value = '';
        loadImage();
      });
      for (const slider of sliders) {
        slider.addEventListener('input', () => {
          paint(readSliders());
          status.textContent = 'Confirm crop to save this adjustment.';
        });
      }
      editor.querySelector('[data-confirm-crop]').addEventListener('click', () => {
        saved = readSliders();
        cropField.value = JSON.stringify(saved);
        status.textContent = 'Crop confirmed';
      });
      editor.querySelector('[data-cancel-crop]').addEventListener('click', () => {
        showSaved();
        status.textContent = 'Adjustment cancelled';
      });
      editor.querySelector('[data-reset-crop]').addEventListener('click', () => {
        saved = { ...defaults };
        cropField.value = JSON.stringify(saved);
        showSaved();
        status.textContent = 'Crop reset';
      });
      placement.addEventListener('change', resize);
      resize();
      loadImage();
    });
  });
})();
