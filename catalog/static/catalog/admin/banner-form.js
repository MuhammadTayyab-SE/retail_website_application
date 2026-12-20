(() => {
  'use strict';
  const $ = window.django.jQuery;
  $(() => {
    const placement = document.querySelector('[data-banner-placement]');
    const mode = document.querySelector('[data-banner-target-mode]');
    if (!placement || !mode) return;

    const category = document.querySelector('#id_placement_category');
    const categoryRow = category?.closest('.form-row');
    const targetFields = [
      'category', 'subcategory', 'brand', 'product', 'sale_only', 'min_price', 'max_price',
    ].map(name => document.querySelector(`#id_${name}`)).filter(Boolean);
    const unavailable = new Set(targetFields.filter(field => field.disabled));
    const categoryUnavailable = category?.disabled;
    const syncPlacement = () => {
      const usesCategory = placement.value === 'home.category.rail';
      if (categoryRow) categoryRow.hidden = !usesCategory;
      if (category) category.disabled = !usesCategory || categoryUnavailable;
    };
    const syncTargets = () => {
      const filtered = mode.value === 'filtered';
      targetFields.forEach(field => {
        field.closest('.form-row').hidden = !filtered;
        field.disabled = !filtered || unavailable.has(field);
      });
    };
    $('[data-banner-lookup]').each(function () {
      $(this).select2({
        width: 'resolve',
        allowClear: true,
        placeholder: 'Search the catalog',
        ajax: {
          url: this.dataset.bannerLookup,
          delay: 250,
          data: ({ term, page }) => ({ q: term || '', page: page || 1 }),
        },
      });
    });
    placement.addEventListener('change', syncPlacement);
    mode.addEventListener('change', syncTargets);
    syncPlacement();
    syncTargets();

    const frames = JSON.parse(document.querySelector('#banner-placement-frames')?.textContent || '{}');
    const previous = document.querySelector('[data-original-banner-placement]')?.dataset.originalBannerPlacement;
    const review = document.querySelector('#id_review_crop');
    const dimensions = (key, device) => frames[key]?.[device] || frames[key]?.desktop;
    const syncReview = () => {
      if (!review) return;
      const changed = previous && ['desktop', 'mobile'].some(device => {
        const oldSize = dimensions(previous, device);
        const newSize = dimensions(placement.value, device);
        return oldSize && newSize && oldSize[0] * newSize[1] !== newSize[0] * oldSize[1];
      });
      review.closest('.form-row').hidden = !changed;
      review.required = Boolean(changed);
    };
    placement.addEventListener('change', () => {
      if (review) review.checked = false;
      syncReview();
    });
    syncReview();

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
      const sliders = [...editor.querySelectorAll('[data-crop-key]')];
      const defaults = { x: 50, y: 50, zoom: 100 };
      let saved = { ...defaults };
      try { Object.assign(saved, JSON.parse(cropField.value || '{}')); } catch { /* Form validates crop. */ }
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
        objectUrl = input.files[0] ? URL.createObjectURL(input.files[0]) : null;
        const source = clear?.checked ? null : objectUrl || input.dataset.previewUrl;
        image.hidden = !source;
        controls.hidden = !source;
        empty.hidden = Boolean(source);
        if (source) image.src = source;
        else image.removeAttribute('src');
        showSaved();
      };
      const resize = () => {
        const size = dimensions(placement.value, device);
        const hint = editor.querySelector('[data-banner-dimensions]');
        if (!size) return;
        frame.style.aspectRatio = `${size[0]} / ${size[1]}`;
        const mobileNote = device === 'mobile' && !frames[placement.value]?.mobile
          ? ' This placement is visible on desktop only.' : '';
        hint.textContent = `Recommended artwork ${size[0]} × ${size[1]} px.${mobileNote}`;
      };
      input.addEventListener('change', () => {
        if (input.files[0]) {
          if (clear) clear.checked = false;
          saved = { ...defaults };
          cropField.value = JSON.stringify(saved);
        }
        loadImage();
      });
      clear?.addEventListener('change', () => {
        if (clear.checked) input.value = '';
        loadImage();
      });
      for (const slider of sliders) {
        slider.addEventListener('input', () => {
          paint(readSliders());
          status.textContent = '';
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
      placement.addEventListener('change', resize);
      resize();
      loadImage();
    });
  });
})();
