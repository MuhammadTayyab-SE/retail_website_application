(() => {
  'use strict';
  const quantities = globalThis.retailQuantity;
  const form = document.querySelector('#checkout-form');
  const submit = document.querySelector('#checkout-submit');
  const feedback = document.querySelector('#checkout-feedback');
  const bankDetails = document.querySelector('#checkout-bank-details');
  const bankIdStatus = document.querySelector('#checkout-bank-id-status');
  const bankIdButton = document.querySelector('[data-open-transaction-dialog]');
  const paymentRequirement = document.querySelector('#checkout-payment-requirement');
  const transactionDialog = document.querySelector('#checkout-transaction-dialog');
  const transactionError = document.querySelector('#checkout-transaction-error');
  const transactionInput = form.elements.payment_transaction_id || document.querySelector('#id_payment_transaction_id');
  const transactionSave = document.querySelector('#checkout-transaction-save');
  const money = value => value == null || !Number.isFinite(Number(value)) ? 'Pending' : `PKR ${Number(value).toFixed(2)}`;
  let quoteVersion = 0;
  let quoting = false;
  let placing = false;
  let quoteReady = false;
  let savedTransactionId = (transactionInput?.value || '').trim();
  let lastQuotedCart = '';
  let quoteToken = '';
  const couponCode = form.elements.coupon_code;
  const couponInput = document.querySelector('#checkout-coupon-input');
  const couponApply = document.querySelector('#checkout-coupon-apply');
  const couponRemove = document.querySelector('#checkout-coupon-remove');
  const couponMessage = document.querySelector('#checkout-coupon-message');
  const knownStock = new Map();
  const fieldErrors = new Map();
  function clearFieldError(name) {
    const entry = fieldErrors.get(name);
    if (!entry) return;
    entry.field.removeAttribute('aria-invalid');
    if (entry.description) entry.field.setAttribute('aria-describedby', entry.description);
    else entry.field.removeAttribute('aria-describedby');
    entry.message.remove();
    fieldErrors.delete(name);
  }
  function showFieldErrors(fields) {
    fieldErrors.forEach((_, name) => clearFieldError(name));
    let firstField;
    const summary = [];
    for (const [name, errors] of Object.entries(fields)) {
      const text = errors.map(item => item.message).join(' ');
      if (!text) continue;
      if (name === 'idempotency_key') {
        summary.push('Reload checkout to start a new order.');
        continue;
      }
      summary.push(text);
      const field = [...form.elements].find(control =>
        control.name === name && control.type !== 'hidden' && !control.disabled);
      if (!field) continue;
      const message = document.createElement('p');
      message.id = 'checkout-field-error-' + name;
      message.className = 'checkout-field-error';
      message.textContent = text;
      const description = field.getAttribute('aria-describedby');
      field.setAttribute('aria-invalid', 'true');
      field.setAttribute('aria-describedby', [description, message.id].filter(Boolean).join(' '));
      const container = field.closest('#checkout-delivery-options, #checkout-payment-options');
      (container?.parentElement || field.parentElement).append(message);
      fieldErrors.set(name, { field, description, message });
      firstField ??= field;
    }
    return { text: summary.join(' '), firstField };
  }
  const draftFields = new Set([
    'email', 'phone', 'phone_region', 'first_name', 'last_name', 'address', 'landmark', 'city',
    'postal_code', 'notes', 'delivery_method', 'payment_method', 'save_address', 'address_label',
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
    const focusId = document.activeElement?.closest('[data-checkout-id]')?.dataset?.checkoutId;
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
    const shippingRow = document.querySelector('#checkout-delivery-fee-row');
    const shippingLabel = document.querySelector('#checkout-delivery-fee-label');
    const isPickup = (data.delivery_method || form.elements.delivery_method?.value) === 'pickup';
    const freeShipping = data.delivery_fee != null && Number(data.delivery_fee) === 0;
    if (shippingRow) shippingRow.hidden = Boolean(isPickup);
    if (shippingLabel) shippingLabel.textContent = isPickup ? 'Pickup fee' : 'Delivery fee';
    if (shipping) {
      shipping.textContent = freeShipping ? 'Free' : money(data.delivery_fee);
      shipping.dataset.free = String(freeShipping);
    }
    document.querySelector('#checkout-coupon-discount-row').hidden = !data.coupon;
    if (data.coupon) {
      document.querySelector('#checkout-coupon-discount-label').textContent = `Coupon (${data.coupon.percent}% off)`;
      document.querySelector('#checkout-coupon-discount').textContent = `-${money(data.coupon_discount)}`;
    }
    document.querySelector('#checkout-tax').textContent = money(data.tax);
    document.querySelector('#checkout-tax-row').hidden = data.tax == null || Number(data.tax) === 0;
    document.querySelector('#checkout-total').textContent = money(data.total);
    const note = document.querySelector('#checkout-total-note');
    note.textContent = data.error || (data.preview ? 'Checking current prices and availability...'
      : data.free_delivery_remaining == null ? '' : Number(data.free_delivery_remaining) > 0
        ? `Add ${money(data.free_delivery_remaining)} more to unlock free delivery.` : 'Free delivery unlocked.');
    const progress = document.querySelector('#checkout-delivery-progress');
    progress.hidden = data.free_delivery_threshold == null;
    const label = document.querySelector('#checkout-delivery-progress-label');
    const threshold = Number(data.free_delivery_threshold);
    const pct = threshold > 0 ? Math.min(100, Number(data.subtotal) / threshold * 100) : 100;
    if (label) {
      const remaining = Number(data.free_delivery_remaining);
      if (data.free_delivery_threshold != null && remaining > 0) {
        const msg = 'Add ' + money(remaining) + ' more to unlock FREE Standard Home Delivery!';
        label.textContent = msg;
        label.innerHTML = 'Add <strong style="color:#1c6f42">' + money(remaining) + '</strong> more to unlock <strong style="color:#111827">FREE Standard Home Delivery!</strong>';
      } else if (data.free_delivery_threshold != null) {
        label.textContent = 'Free delivery unlocked.';
        label.innerHTML = '<strong style="color:#1c6f42">Free delivery unlocked!</strong>';
      } else {
        label.textContent = note.textContent;
      }
    }
    document.querySelector('#checkout-delivery-progress-bar').value = pct;
    const fill = document.querySelector('#checkout-delivery-progress-fill');
    if (fill) { fill.style = fill.style || {}; fill.style.width = pct + '%'; }
    const percent = document.querySelector('#checkout-delivery-progress-percent');
    if (percent) percent.textContent = data.free_delivery_threshold == null ? '' : Math.round(pct) + '%';
  }
  function setCoupon(code) {
    if (!couponCode) return;
    couponCode.value = code;
    draft.coupon_code = code;
    if (form.dataset.draftUrl) scheduleDraft();
  }
  function openCoupon(open) {
    document.querySelector('#checkout-coupon-form').hidden = !open;
    document.querySelector('#checkout-coupon-toggle').setAttribute('aria-expanded', String(open));
  }
  function renderCoupon(data) {
    if (!couponCode) return;
    const { coupon } = data;
    document.querySelector('#checkout-coupon-entry').hidden = Boolean(coupon);
    document.querySelector('#checkout-coupon-applied').hidden = !coupon;
    if (coupon) {
      document.querySelector('#checkout-coupon-title').textContent = `${coupon.code}: ${coupon.title}`;
      document.querySelector('#checkout-coupon-description').textContent = coupon.description;
      if (couponCode.value !== coupon.code) setCoupon(coupon.code);
      couponMessage.textContent = `Coupon applied. You save ${money(data.coupon_discount)}.`;
      couponInput.value = '';
      openCoupon(true);
    } else if (data.coupon_error) {
      setCoupon('');
      couponMessage.textContent = data.coupon_error;
      openCoupon(true);
    }
    couponMessage.dataset.error = String(Boolean(data.coupon_error));
    if (data.coupon_error) couponInput.setAttribute('aria-invalid', 'true');
    else couponInput.removeAttribute('aria-invalid');
  }
  function couponNotice(message) {
    couponMessage.textContent = message;
    couponMessage.dataset.error = 'false';
    couponInput.removeAttribute('aria-invalid');
  }
  async function applyCoupon() {
    if (placing || couponApply.disabled) return;
    const code = couponInput.value.trim();
    if (!code) {
      couponMessage.textContent = 'Enter a coupon code.';
      couponMessage.dataset.error = 'true';
      couponInput.setAttribute('aria-invalid', 'true');
      couponInput.focus();
      return;
    }
    setCoupon(code);
    couponNotice('Checking coupon...');
    couponApply.disabled = true;
    try { await quote(); } finally { couponApply.disabled = false; }
    if (!document.querySelector('#checkout-coupon-applied').hidden) couponRemove.focus();
    else {
      // The order could not be priced at all, so the coupon was not checked.
      if (couponCode.value) { setCoupon(''); couponNotice(''); }
      couponInput.focus();
    }
  }
  async function removeCoupon() {
    if (placing) return;
    setCoupon('');
    document.querySelector('#checkout-coupon-entry').hidden = false;
    document.querySelector('#checkout-coupon-applied').hidden = true;
    couponNotice('Coupon removed.');
    couponInput.focus();
    await quote();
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
  function paymentMethod() {
    return form.elements.payment_method?.value || '';
  }
  function paymentReady() {
    return paymentMethod() !== 'bank_transfer' || savedTransactionId !== '';
  }
  function updateSubmit() {
    submit.disabled = placing || quoting || form.dataset.enabled !== 'true' || !quoteReady || !paymentReady();
  }
  function updatePayment() {
    const bank = paymentMethod() === 'bank_transfer';
    const hasId = savedTransactionId !== '';
    if (bankDetails) bankDetails.hidden = !bank;
    if (bank) {
      if (bankIdButton) bankIdButton.textContent = hasId ? 'Update transaction ID' : 'Enter transaction ID';
      if (bankIdStatus) {
        bankIdStatus.textContent = hasId
          ? `Transaction ID: ${savedTransactionId}`
          : 'Transaction ID required before placing your order.';
      }
      if (paymentRequirement) {
        paymentRequirement.hidden = hasId;
        paymentRequirement.textContent = hasId ? '' : 'Enter your bank transfer transaction ID to continue.';
      }
    } else {
      if (bankIdStatus) bankIdStatus.textContent = '';
      if (paymentRequirement) {
        paymentRequirement.hidden = true;
        paymentRequirement.textContent = '';
      }
    }
    updateSubmit();
  }
  function clearTransactionError() {
    if (!transactionError) return;
    transactionError.textContent = '';
    transactionError.hidden = true;
  }
  function showTransactionError(message) {
    if (!transactionError) return;
    transactionError.textContent = message;
    transactionError.hidden = !message;
  }
  function openTransactionDialog(message = '') {
    if (transactionInput) transactionInput.value = savedTransactionId;
    showTransactionError(message);
    if (!transactionDialog) {
      transactionInput?.focus?.();
      return;
    }
    if (typeof transactionDialog.showModal === 'function') {
      if (!transactionDialog.open) transactionDialog.showModal();
    } else {
      transactionDialog.open = true;
      transactionDialog.setAttribute?.('open', '');
    }
    transactionInput?.focus?.();
  }
  function closeTransactionDialog(returnFocus = false) {
    if (!transactionDialog) return;
    if (typeof transactionDialog.close === 'function') {
      if (transactionDialog.open !== false) transactionDialog.close();
    } else {
      transactionDialog.open = false;
      transactionDialog.removeAttribute?.('open');
    }
    if (returnFocus && bankIdButton && !bankDetails?.hidden) bankIdButton.focus?.();
  }
  function cancelTransactionDialog() {
    if (transactionInput) transactionInput.value = savedTransactionId;
    clearTransactionError();
    updatePayment();
    closeTransactionDialog(true);
  }
  function saveTransactionId() {
    const value = (transactionInput?.value || '').trim();
    if (!value) {
      showTransactionError('Enter your bank transfer transaction ID before continuing.');
      transactionInput?.focus?.();
      return false;
    }
    if (transactionInput) {
      transactionInput.value = value;
      transactionInput.setCustomValidity?.('');
    }
    savedTransactionId = value;
    clearTransactionError();
    updatePayment();
    closeTransactionDialog(true);
    return true;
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
      const failure = Error(payload.error || 'The request could not be completed.');
      failure.fields = payload.fields;
      throw failure;
    }
    return payload;
  }
  async function quote() {
    const version = ++quoteVersion;
    quoting = true;
    quoteReady = false;
    updateSubmit();
    const items = cartItems();
    renderPreview();
    if (!items.length) {
      quoting = false;
      updateSubmit();
      error('Your cart is empty.');
      return;
    }
    try {
      const data = await post(form.dataset.quoteUrl, { items, city: form.elements.city.value, delivery_method: form.elements.delivery_method.value, coupon_code: couponCode?.value || '', email: form.elements.email?.value || '', phone: form.elements.phone?.value || '', phone_region: form.elements.phone_region?.value || '' });
      if (version !== quoteVersion || placing) return;
      renderSummary(data);
      renderCoupon(data);
      lastQuotedCart = JSON.stringify(items);
      quoteToken = data.quote_token;
      const saved = new Map(cartRecords());
      const changed = data.items.some(item => item.components && (
        saved.get(item.id)?.components !== item.components ||
        saved.get(item.id)?.salePrice !== Math.round(Number(item.unit_price) * 100) ||
        saved.get(item.id)?.price !== Math.round(Number(item.regular_price) * 100)));
      error(data.error || (changed ? 'Bundle contents or prices changed. Review the updated order before submitting.' : ''));
      quoteReady = data.can_place_order === true;
    } catch (failure) { if (version === quoteVersion) { error(failure.message); document.querySelector('#checkout-total-note').textContent = 'Cart prices are shown for reference. Your order must be verified before submission.'; } }
    finally { if (version === quoteVersion) { quoting = false; updateSubmit(); } }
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
  const clearEditedField = event => clearFieldError(event.target.name);
  form.addEventListener('input', clearEditedField);
  form.addEventListener('change', clearEditedField);
  transactionInput?.addEventListener('input', () => {
    transactionInput.setCustomValidity?.('');
    clearTransactionError();
  });
  transactionInput?.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    saveTransactionId();
  });
  transactionSave?.addEventListener('click', saveTransactionId);
  bankIdButton?.addEventListener('click', () => openTransactionDialog());
  document.querySelectorAll('[data-close-transaction-dialog]').forEach(button => {
    button.addEventListener('click', cancelTransactionDialog);
  });
  transactionDialog?.addEventListener('cancel', event => {
    event.preventDefault();
    cancelTransactionDialog();
  });
  document.querySelectorAll('[name="payment_method"]').forEach(option => {
    option.addEventListener('change', () => {
      updatePayment();
      if (paymentMethod() !== 'bank_transfer') closeTransactionDialog();
    });
  });
  function updateFulfillment() {
    const pickup = form.elements.delivery_method.value === 'pickup';
    document.querySelectorAll('.checkout-delivery-only').forEach(section => {
      section.hidden = pickup;
      section.querySelectorAll('input, select, textarea').forEach(field => { field.disabled = pickup; });
    });
    form.elements.address.required = !pickup;
    form.elements.city.required = !pickup;
    updateAddressLabel();
    updateBilling();
  }
  function billingSame() {
    return Boolean(form.elements.billing_same_as_delivery?.checked);
  }
  function updateBilling() {
    const same = billingSame();
    const box = document.querySelector('#checkout-billing-fields');
    if (box) {
      box.hidden = same;
      box.querySelectorAll('input, select, textarea').forEach(field => { field.disabled = same; });
    }
    const required = ['billing_first_name', 'billing_last_name', 'billing_address', 'billing_city'];
    required.forEach(name => { if (form.elements[name]) form.elements[name].required = !same; });
  }
  form.elements.billing_same_as_delivery?.addEventListener('change', updateBilling);
  document.querySelectorAll('[name="delivery_method"]').forEach(option => {
    option.addEventListener('change', () => { updateFulfillment(); quote(); });
  });
  form.elements.city.addEventListener('change', quote);
  document.addEventListener('snapshot:basket-changed', quote);
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (placing || quoting || !paymentReady() || submit.disabled || !form.reportValidity()) {
      if (paymentMethod() === 'bank_transfer' && !paymentReady()) {
        openTransactionDialog('Enter your bank transfer transaction ID before continuing to review.');
      }
      return;
    }
    const items = cartItems();
    if (JSON.stringify(items) !== lastQuotedCart) { await quote(); error('Your cart changed. Review the updated total and place your order again.', true); return; }
    fieldErrors.forEach((_, name) => clearFieldError(name));
    placing = true;
    updateSubmit();
    submit.textContent = 'Checking details…';
    try {
      if (form.dataset.draftUrl) await saveDraft().catch(() => {});
      const data = await post(form.dataset.reviewUrl, { items, quote_token: quoteToken, details: Object.fromEntries(new FormData(form)) });
      window.location.assign(data.review_url);
    } catch (failure) {
      placing = false;
      submit.removeAttribute('aria-busy');
      submit.textContent = 'Continue to review';
      // Refresh prices and stock after an unsuccessful placement before another attempt.
      await quote();
      if (failure.fields) {
        const { text, firstField } = showFieldErrors(failure.fields);
        error(text || failure.message, !firstField);
        firstField?.focus();
      } else {
        error(failure.message, true);
      }
    }
  });
  document.querySelector('#checkout-coupon-toggle')?.addEventListener('click', () => {
    const open = document.querySelector('#checkout-coupon-form').hidden;
    openCoupon(open);
    if (open && !document.querySelector('#checkout-coupon-entry').hidden) couponInput.focus();
  });
  couponApply?.addEventListener('click', applyCoupon);
  couponRemove?.addEventListener('click', removeCoupon);
  couponInput?.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    applyCoupon();
  });
  document.querySelector('.homepage-cart-coupon')?.addEventListener('click', event => {
    // Already on checkout: swap the open cart drawer for the coupon box.
    event.preventDefault();
    document.querySelector('#homepage-cart-drawer').close();
    openCoupon(true);
    (couponCode.value ? couponRemove : couponInput).focus();
  });
  if (couponCode && window.location.hash === '#coupon') {
    openCoupon(true);
    couponInput.focus();
  }
  updateFulfillment();
  updateBilling();
  updatePayment();
  quote();
})();
