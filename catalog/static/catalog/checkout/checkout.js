(() => {
  'use strict';
  const quantities = globalThis.retailQuantity;
  const form = document.querySelector('#checkout-form');
  const submit = document.querySelector('#checkout-submit');
  const feedback = document.querySelector('#checkout-feedback');
  const money = value => value == null || !Number.isFinite(Number(value)) ? 'Pending' : `PKR ${Number(value).toFixed(2)}`;
  let quoteVersion = 0;
  let quoting = false;
  let placing = false;
  let lastQuotedCart = '';
  let quoteToken = '';
  const knownStock = new Map();
  const draftFields = new Set([
    'email', 'phone', 'first_name', 'last_name', 'address', 'landmark', 'city',
    'postal_code', 'notes', 'delivery_method', 'save_address', 'address_label',
  ]);
  const draft = JSON.parse(document.querySelector('#checkout-draft-values')?.textContent || '{}');
  const addressChoice = document.querySelector('#checkout-address-choice');
  const saveAddress = form.elements.save_address;
  let draftTimer;
  let draftPromise = Promise.resolve();
  function saveDraft() {
    clearTimeout(draftTimer);
    const details = {...draft};
    if (addressChoice) details.selected_address = addressChoice.value;
    draftPromise = draftPromise.catch(() => {}).then(() => post(form.dataset.draftUrl, details));
    return draftPromise;
  }
  function scheduleDraft() {
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => { void saveDraft().catch(() => {}); }, 350);
  }
  function rememberField(event) {
    const field = event.target;
    if (!draftFields.has(field.name)) return;
    draft[field.name] = field.type === 'checkbox' ? field.checked : field.value;
    scheduleDraft();
  }
  if (form.dataset.draftUrl) {
    form.addEventListener('input', rememberField);
    form.addEventListener('change', rememberField);
    document.querySelector('#checkout-sign-in')?.addEventListener('click', async event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const url = event.currentTarget.href;
      try {
        await saveDraft();
        window.location.assign(url);
      } catch (failure) {
        error(failure.message || 'Checkout details could not be saved. Try signing in again.', true);
      }
    });
  }
  if (addressChoice) {
    const addresses = JSON.parse(document.querySelector('#checkout-saved-addresses').textContent);
    addressChoice.addEventListener('change', () => {
      const selected = addresses.find(address => address.id === addressChoice.value);
      for (const field of ['address', 'landmark', 'city', 'postal_code', 'notes']) {
        form.elements[field].value = selected?.[field] ?? '';
        draft[field] = form.elements[field].value;
      }
      saveAddress.checked = false;
      draft.save_address = false;
      updateAddressLabel();
      scheduleDraft();
      quote();
    });
  }
  function updateAddressLabel() {
    if (!saveAddress) return;
    const showLabel = saveAddress.checked && form.elements.delivery_method.value !== 'pickup';
    document.querySelector('#checkout-address-label').hidden = !showLabel;
    form.elements.address_label.required = showLabel;
  }
  saveAddress?.addEventListener('change', updateAddressLabel);
  function cartRecords() {
    try {
      const records = globalThis.retailBasketRecords?.()
        ?? JSON.parse(sessionStorage.getItem('retail-preview-basket-v2') || '[]');
      if (!Array.isArray(records)) return [];
      return records.filter(record => {
        const item = Array.isArray(record) && record[1];
        const amount = item && quantities.ticks(item.quantity, item.unit);
        return amount > 0 && amount <= quantities.maximum;
      });
    } catch { return []; }
  }
  function cartItems() {
    return cartRecords().map(([id, item]) => ({ id, quantity: quantities.text(quantities.ticks(item.quantity, item.unit)) }));
  }
  function renderSummary(data) {
    const host = document.querySelector('#checkout-items');
    const focusAction = document.activeElement?.dataset?.checkoutAction;
    const focusId = document.activeElement?.closest('[data-checkout-id]')?.dataset.checkoutId;
    host.replaceChildren();
    const count = quantities.count(data.items);
    data.items.forEach(item => {
      if (!data.preview && item.stock != null) knownStock.set(item.id, item.stock);
      const row = document.createElement('div');
      row.className = 'checkout-order-item';
      row.dataset.checkoutId = item.id;
      row.dataset.stock = String(item.stock ?? Number.MAX_SAFE_INTEGER);
      const photo = document.createElement('div');
      photo.className = 'checkout-order-photo';
      if (item.image) {
        const image = document.createElement('img');
        image.src = item.image;
        image.alt = item.name;
        photo.append(image);
      } else photo.textContent = 'No photo';
      const details = document.createElement('div');
      details.className = 'checkout-order-details';
      const name = document.createElement('h3');
      name.textContent = item.name;
      const prices = document.createElement('div');
      prices.className = 'checkout-order-prices';
      if (Number(item.regular_price) > Number(item.unit_price)) {
        const regular = document.createElement('del');
        regular.textContent = money(item.regular_price);
        prices.append(regular);
      }
      const current = document.createElement('strong');
      current.textContent = money(item.unit_price);
      prices.append(current);
      const controls = document.createElement('div');
      controls.className = 'checkout-quantity-control';
      for (const action of ['decrease', 'increase']) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.checkoutAction = action;
        button.textContent = action === 'increase' ? '+' : '-';
        button.setAttribute('aria-label', `${action === 'increase' ? 'Increase' : 'Decrease'} quantity of ${item.name}`);
        const amount = quantities.ticks(item.quantity, item.unit);
        const step = quantities.step(item.unit);
        button.disabled = placing || (action === 'decrease' && amount <= step)
          || (action === 'increase' && amount + step > quantities.limit(item.stock, item.unit));
        controls.append(button);
        if (action === 'decrease') {
          const quantity = document.createElement('span');
          quantity.textContent = quantities.label(item.quantity, item.unit);
          quantity.setAttribute('aria-label', `Quantity: ${quantity.textContent}`);
          controls.append(quantity);
        }
      }
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'checkout-delete-item';
      remove.dataset.checkoutAction = 'remove';
      remove.disabled = placing;
      remove.setAttribute('aria-label', `Delete ${item.name}`);
      const icon = document.createElement('i');
      icon.className = 'far fa-trash-alt';
      icon.setAttribute('aria-hidden', 'true');
      remove.append(icon);
      details.append(name, prices, controls);
      if (item.components) {
        const contents = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = 'Included per bundle';
        contents.append(summary, document.createTextNode(item.components));
        details.append(contents);
      }
      row.append(photo, details, remove);
      host.append(row);
    });
    if (focusAction) {
      const row = [...host.children].find(item => item.dataset.checkoutId === focusId);
      const target = row?.querySelector(`[data-checkout-action="${focusAction}"]`);
      if (target && !target.disabled) target.focus();
      else if (row) row.querySelector('[data-checkout-action="remove"]').focus();
      else if (host.children.length) host.children[0].querySelector('[data-checkout-action="remove"]').focus();
      else document.querySelector('#checkout-view-cart').focus();
    }
    if (!count) host.textContent = 'Your cart is empty. Return to Shop to add groceries.';
    document.querySelector('#checkout-item-count').textContent = `Total items in cart: ${count}`;
    document.querySelector('#checkout-item-count').setAttribute('aria-label', `${count} items`);
    document.querySelector('#checkout-clear-cart').disabled = !count || placing;
    document.querySelector('#checkout-subtotal').textContent = money(data.subtotal);
    const shipping = document.querySelector('#checkout-delivery-fee');
    const freeShipping = data.delivery_fee != null && Number(data.delivery_fee) === 0;
    shipping.textContent = freeShipping ? 'Free' : money(data.delivery_fee);
    shipping.dataset.free = String(freeShipping);
    document.querySelector('#checkout-tax').textContent = money(data.tax);
    document.querySelector('#checkout-tax-row').hidden = data.tax == null || Number(data.tax) === 0;
    document.querySelector('#checkout-total').textContent = money(data.total);
    const note = document.querySelector('#checkout-total-note');
    note.textContent = data.preview ? 'Checking current prices and availability...'
      : data.free_delivery_remaining == null ? '' : Number(data.free_delivery_remaining) > 0
        ? `Add ${money(data.free_delivery_remaining)} more to unlock free delivery.` : 'Free delivery unlocked.';
    const progress = document.querySelector('#checkout-delivery-progress');
    progress.hidden = data.free_delivery_threshold == null;
    document.querySelector('#checkout-delivery-progress-label').textContent = note.textContent;
    const threshold = Number(data.free_delivery_threshold);
    document.querySelector('#checkout-delivery-progress-bar').value = threshold > 0
      ? Math.min(100, Number(data.subtotal) / threshold * 100) : 100;
  }
  function renderPreview() {
    const items = cartRecords().map(([id, item]) => {
      const cents = item.salePrice ?? item.price;
      const unit = Number.isSafeInteger(cents) ? cents / 100 : null;
      return { id, components: item.components, stock: knownStock.get(id) ?? item.stock, name: item.name, image: item.image,
        quantity: item.quantity, unit: item.unit, unit_price: unit,
        regular_price: Number.isSafeInteger(item.price) ? item.price / 100 : null,
        line_cents: quantities.lineCents(cents, item.quantity, item.unit) };
    });
    const subtotal = items.reduce((sum, item) => sum + (item.line_cents ?? 0), 0);
    renderSummary({ items, preview: true,
      subtotal: items.every(item => item.line_cents != null) && Number.isSafeInteger(subtotal)
        ? subtotal / 100 : null });
  }
  function error(message, focus = false) {
    feedback.textContent = message;
    feedback.hidden = !message;
    if (focus) feedback.focus();
  }
  async function post(url, data) {
    const response = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': form.elements.csrfmiddlewaretoken.value },
      body: JSON.stringify(data),
    });
    if (!response.headers.get('Content-Type')?.includes('application/json')) {
      throw Error('The server could not process checkout. Reload this page and try again.');
    }
    const payload = await response.json();
    if (!response.ok) {
      if (payload.fields) {
        form.querySelectorAll('[aria-invalid]').forEach(field => field.removeAttribute('aria-invalid'));
        for (const [name, messages] of Object.entries(payload.fields)) {
          const field = form.elements.namedItem(name);
          if (field instanceof HTMLElement) {
            field.setAttribute('aria-invalid', 'true');
            field.setCustomValidity(messages.map(item => item.message).join(' '));
          }
        }
        form.reportValidity();
      }
      throw Error(payload.error || 'The request could not be completed.');
    }
    return payload;
  }
  async function quote() {
    const version = ++quoteVersion;
    quoting = true;
    submit.disabled = true;
    const items = cartItems();
    renderPreview();
    if (!items.length) {
      quoting = false;
      error('Your cart is empty.');
      return;
    }
    try {
      const data = await post(form.dataset.quoteUrl, { items, city: form.elements.city.value, delivery_method: form.elements.delivery_method.value });
      if (version !== quoteVersion || placing) return;
      renderSummary(data);
      lastQuotedCart = JSON.stringify(items);
      quoteToken = data.quote_token;
      const saved = new Map(cartRecords());
      const changed = data.items.some(item => item.components && (
        saved.get(item.id)?.components !== item.components ||
        saved.get(item.id)?.salePrice !== Math.round(Number(item.unit_price) * 100) ||
        saved.get(item.id)?.price !== Math.round(Number(item.regular_price) * 100)));
      const phoneUnavailable = form.dataset.phoneUnavailable === 'true';
      error(data.error || (phoneUnavailable ? 'Checkout needs a phone verification channel. Please try again later.'
        : changed ? 'Bundle contents or prices changed. Review the updated order before submitting.' : ''));
      submit.disabled = form.dataset.enabled !== 'true' || data.can_place_order !== true || phoneUnavailable;
    } catch (failure) { if (version === quoteVersion) { error(failure.message); document.querySelector('#checkout-total-note').textContent = 'Cart prices are shown for reference. Your order must be verified before submission.'; } }
    finally { if (version === quoteVersion) quoting = false; }
  }
  document.querySelector('#checkout-items').addEventListener('click', event => {
    const button = event.target.closest('[data-checkout-action]');
    if (!button || button.disabled || placing) return;
    const row = button.closest('[data-checkout-id]');
    document.dispatchEvent(new CustomEvent('snapshot:edit-cart', { detail: {
      action: button.dataset.checkoutAction, id: row.dataset.checkoutId, limit: Number(row.dataset.stock),
    } }));
  });
  document.querySelector('#checkout-clear-cart').addEventListener('click', () => {
    if (placing) return;
    document.dispatchEvent(new CustomEvent('snapshot:edit-cart', { detail: { action: 'clear' } }));
    document.querySelector('#checkout-view-cart').focus();
  });
  document.querySelector('#checkout-view-cart').addEventListener('click', () => {
    if (!placing) document.querySelector('.rtsb-cart-float-inner')?.click();
  });
  form.addEventListener('input', event => { event.target.setCustomValidity?.(''); event.target.removeAttribute('aria-invalid'); });
  const phoneSection = document.querySelector('#checkout-phone-verification');
  const phoneCode = document.querySelector('#checkout-phone-code');
  if (phoneSection && phoneCode) {
    const phone = form.elements.namedItem('phone');
    const status = document.querySelector('#checkout-phone-status');
    const codeRow = document.querySelector('#checkout-phone-code-row');
    const buttons = [...phoneSection.querySelectorAll('button')];
    phone.addEventListener('input', () => {
      codeRow.hidden = true;
      phoneCode.value = '';
      status.textContent = '';
    });
    phoneSection.addEventListener('click', async event => {
      const button = event.target.closest('button');
      if (!button || !phone.reportValidity()) return;
      const requestedPhone = phone.value;
      const channel = button.dataset.sendCode;
      const action = channel ? 'send' : 'verify';
      for (const control of buttons) control.disabled = true;
      try {
        const data = await post(phoneSection.dataset.url, {
          action, phone: requestedPhone, channel, code: channel ? undefined : phoneCode.value,
        });
        if (phone.value !== requestedPhone) return;
        status.textContent = data.message;
        codeRow.hidden = action === 'verify';
        phoneCode.value = '';
        if (action === 'send') phoneCode.focus();
      } catch (problem) {
        if (phone.value === requestedPhone) status.textContent = problem.message;
      } finally {
        for (const control of buttons) control.disabled = false;
      }
    });
    phoneCode.addEventListener('keydown', event => {
      if (event.key === 'Enter') {
        event.preventDefault();
        document.querySelector('#checkout-verify-code').click();
      }
    });
  }
  function updateFulfillment() {
    const pickup = form.elements.delivery_method.value === 'pickup';
    document.querySelectorAll('.checkout-delivery-only').forEach(section => {
      section.hidden = pickup;
      section.querySelectorAll('input, select, textarea').forEach(field => { field.disabled = pickup; });
    });
    form.elements.address.required = !pickup;
    form.elements.city.required = !pickup;
    updateAddressLabel();
  }
  document.querySelectorAll('[name="delivery_method"]').forEach(option => {
    option.addEventListener('change', () => { updateFulfillment(); quote(); });
  });
  form.elements.city.addEventListener('change', quote);
  document.addEventListener('snapshot:basket-changed', quote);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (placing || quoting || submit.disabled || !form.reportValidity()) return;
    const items = cartItems();
    if (JSON.stringify(items) !== lastQuotedCart) { await quote(); error('Your cart changed. Review the updated total and place your order again.', true); return; }
    placing = true;
    submit.disabled = true;
    submit.textContent = 'Placing order…';
    try {
      clearTimeout(draftTimer);
      await draftPromise.catch(() => {});
      const data = await post(form.dataset.orderUrl, { items, quote_token: quoteToken, details: Object.fromEntries(new FormData(form)) });
      try {
        const purchased = new Map(items.map(item => [item.id, item.quantity]));
        const remaining = (globalThis.retailBasketRecords?.()
          ?? JSON.parse(sessionStorage.getItem('retail-preview-basket-v2') || '[]'))
          .map(([id, item]) => [id, { ...item, quantity: quantities.number(
            quantities.ticks(item.quantity, item.unit) - quantities.ticks(purchased.get(id) || 0, item.unit)) }])
          .filter(([, item]) => item.quantity > 0);
        if (!globalThis.retailOwnedBasket) {
          sessionStorage.setItem('retail-preview-basket-v2', JSON.stringify(remaining));
        }
      } catch { /* The order exists even if browser storage became unavailable. */ }
      window.location.assign(data.confirmation_url);
    } catch (failure) {
      placing = false;
      submit.textContent = 'Place order';
      // Refresh prices and stock after an unsuccessful placement before another attempt.
      await quote();
      error(failure.message, true);
    }
  });
  updateFulfillment();
  quote();
})();
