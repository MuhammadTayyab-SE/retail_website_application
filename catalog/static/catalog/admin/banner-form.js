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
  });
})();
