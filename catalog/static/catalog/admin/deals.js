(() => {
  const root = document.querySelector('[data-deal-editor]');
  if (!root) return;
  const tabs = [...root.querySelectorAll('[data-deal-tab]')];
  const panels = [...root.querySelectorAll('[data-deal-panel]')];
  function select(tab) {
    tabs.forEach(item => item.setAttribute('aria-selected', String(item === tab)));
    tabs.forEach(item => item.tabIndex = item === tab ? 0 : -1);
    panels.forEach(panel => panel.hidden = panel.dataset.dealPanel !== tab.dataset.dealTab);
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(tab));
    tab.addEventListener('keydown', event => {
      if (!['ArrowLeft','ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      const next = tabs[(index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length];
      next.focus();
      select(next);
    });
  });

  tabs.forEach((tab, index) => {
    tab.id = 'deal-tab-' + tab.dataset.dealTab;
    panels[index].setAttribute('aria-labelledby', tab.id);
  });
  const method = root.querySelector('#id_discount_type');
  function showPriceField() {
    const fields = {fixed:'fixed_price', percent:'percentage_discount', amount:'fixed_discount_amount'};
    for (const field of Object.values(fields)) {
      const box = root.querySelector('[data-field="' + field + '"]');
      if (box) box.hidden = field !== fields[method.value] && !box.querySelector('.errorlist');
    }
  }
  if (method) {
    showPriceField();
    method.addEventListener('change', showPriceField);
  }
  function labelRows() {
    root.querySelectorAll('tr.form-row:not(.empty-form) td:not(.original)').forEach(cell => {
      const input = cell.querySelector('select, input:not([type=hidden])');
      if (!input || !input.id) return;
      let label = cell.querySelector('.deal-inline-label');
      if (!label) {
        label = document.createElement('label');
        label.className = 'deal-inline-label';
        label.textContent = cell.closest('table').tHead.rows[0].cells[cell.cellIndex].textContent.trim() || 'Remove';
        cell.prepend(label);
      }
      label.htmlFor = input.id;
    });
  }
  labelRows();
  document.addEventListener('formset:added', labelRows);
  document.addEventListener('formset:removed', labelRows);
  const invalid = panels.find(panel => panel.querySelector('.errorlist:not([data-deal-preview-error]), .errors'));
  if (invalid) select(tabs.find(tab => tab.dataset.dealTab === invalid.dataset.dealPanel));
  const itemSearch = root.querySelector('[data-deal-item-search]');
  function filterItemChoices() {
    if (!itemSearch) return;
    const term = itemSearch.value.trim().toLowerCase();
    root.querySelectorAll('select[name$="-variant"]').forEach(select => {
      [...select.options].forEach(option => {
        if (!option.value) return;
        option.hidden = term && !option.textContent.toLowerCase().includes(term);
      });
    });
  }
  itemSearch?.addEventListener('input', filterItemChoices);
  const itemPanel = root.querySelector('[data-deal-panel="items"]');
  if (itemPanel) {
    new MutationObserver(filterItemChoices).observe(itemPanel, {childList: true, subtree: true});
  }

  const preview = root.querySelector('[data-deal-pricing-preview]');
  if (preview) {
    let timer, revision = 0;
    async function updatePreview() {
      const current = ++revision;
      const form = root.closest('form');
      const rows = [...root.querySelectorAll('.tabular tr.form-row')];
      const items = rows.map(row => {
        if (row.querySelector('[name$="-DELETE"]')?.checked) return null;
        const variant = row.querySelector('[name$="-variant"]')?.value;
        const quantity = row.querySelector('[name$="-quantity"]')?.value;
        const unit = row.querySelector('[name$="-unit"]')?.value;
        return variant && quantity ? { variant, quantity, unit } : null;
      }).filter(Boolean);
      const payload = {
        items,
        discount_type: form.elements.namedItem('discount_type')?.value,
        fixed_price: form.elements.namedItem('fixed_price')?.value,
        percentage_discount: form.elements.namedItem('percentage_discount')?.value,
        fixed_discount_amount: form.elements.namedItem('fixed_discount_amount')?.value,
      };
      const csrf = form.elements.namedItem('csrfmiddlewaretoken')?.value;
      try {
        const response = await fetch(preview.dataset.url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrf || '',
          },
          body: JSON.stringify(payload),
        });
        const data = await response.json();
        if (current !== revision) return;
        const money = value => `PKR ${Number(value).toLocaleString('en-PK', {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
        preview.querySelector('[data-deal-original]').textContent = money(data.original || 0);
        preview.querySelector('[data-deal-final]').textContent = money(data.final || 0);
        preview.querySelector('[data-deal-savings]').textContent = money(data.saving || 0);
        preview.querySelector('[data-deal-preview-error]').textContent = data.error || '';
      } catch {
        if (current !== revision) return;
        preview.querySelector('[data-deal-preview-error]').textContent = 'Pricing preview is unavailable.';
      }
    }
    document.addEventListener('formset:removed', updatePreview);
    root.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(updatePreview, 250);
    });
    root.addEventListener('change', () => {
      clearTimeout(timer);
      timer = setTimeout(updatePreview, 250);
    });
    updatePreview();
  }
})();
