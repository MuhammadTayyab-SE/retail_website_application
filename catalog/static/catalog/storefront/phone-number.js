document.addEventListener('DOMContentLoaded', () => {
  const regions = new Intl.DisplayNames([document.documentElement.lang || 'en'], { type: 'region' });
  for (const option of document.querySelectorAll('[data-phone-default-country] option')) {
    if (option.value) option.textContent = option.textContent.replace(option.value, regions.of(option.value));
  }
  for (const widget of document.querySelectorAll('[data-phone-input]')) {
    const panel = widget.querySelector('details');
    const summary = panel.querySelector('summary');
    const country = widget.querySelector('select');
    const search = widget.querySelector('[data-phone-search]');
    const phone = widget.querySelector('input[type="tel"]');
    const feedback = widget.querySelector('[aria-live]');
    if (phone.id) {
      feedback.id = phone.id + '-phone-feedback';
      phone.setAttribute('aria-describedby', [phone.getAttribute('aria-describedby'), feedback.id].filter(Boolean).join(' '));
    }
    for (const option of country.options) {
      option.textContent = `${regions.of(option.value)} (${option.dataset.code})`;
    }
    const current = () => `${country.value}:${phone.value}`;
    let checked;
    function paintCountry() {
      const option = country.selectedOptions[0];
      if (!option) return;
      const flag = String.fromCodePoint(...Array.from(option.value, char => char.charCodeAt(0) + 127397));
      summary.firstElementChild.textContent = `${flag} ${option.dataset.code}`;
      summary.setAttribute('aria-label', 'Phone country, ' + option.textContent);
      phone.placeholder = option.dataset.example;
    }
    function clearError() {
      checked = undefined;
      phone.setCustomValidity('');
      feedback.hidden = true;
    }
    async function validate(internationalOnly = false) {
      const token = phone.form?.elements.csrfmiddlewaretoken?.value;
      const value = phone.value.trim();
      if (!token || !value || checked === current() || (internationalOnly && !/^(\+|00)/.test(value))) return;
      const checkedValue = current();
      try {
        const response = await fetch(widget.dataset.validateUrl, {
          method: 'POST',
          headers: { 'X-CSRFToken': token },
          body: new URLSearchParams({ phone: value, region: country.value }),
        });
        if (![200, 400].includes(response.status)) return;
        const result = await response.json();
        if (checkedValue !== current()) return;
        if (result.error) {
          if (internationalOnly) return;
          phone.setCustomValidity(result.error);
          feedback.textContent = result.error;
          feedback.hidden = false;
        } else if (/^(\+|00)/.test(value) && [...country.options].some(option => option.value === result.region)) {
          country.value = result.region;
          phone.value = result.national;
          paintCountry();
          country.dispatchEvent(new Event('change', { bubbles: true }));
          phone.dispatchEvent(new Event('input', { bubbles: true }));
        }
        checked = current();
      } catch {
        // Final form submission still validates when the preview is unavailable.
      }
    }
    paintCountry();
    search.hidden = false;
    panel.addEventListener('toggle', () => { if (panel.open) search.focus(); });
    search.addEventListener('input', () => {
      const query = search.value.trim().toLowerCase();
      for (const option of country.options) {
        option.hidden = !option.textContent.toLowerCase().includes(query) && !option.value.toLowerCase().includes(query);
      }
    });
    search.addEventListener('keydown', event => {
      if (event.key === 'Enter' || event.key === 'ArrowDown') {
        event.preventDefault();
        country.focus();
      }
    });
    country.addEventListener('change', () => {
      paintCountry();
      clearError();
      if (panel.open) {
        panel.open = false;
        phone.focus();
      }
    });
    widget.addEventListener('focusout', event => {
      if (!widget.contains(event.relatedTarget)) {
        panel.open = false;
        void validate();
      }
    });
    phone.addEventListener('input', clearError);
    phone.addEventListener('paste', () => setTimeout(() => { void validate(true); }));
  }
});
