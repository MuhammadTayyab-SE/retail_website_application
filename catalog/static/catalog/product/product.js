(() => {
  'use strict';
  const quantities = globalThis.retailQuantity;
  const data = JSON.parse(document.querySelector('#product-data').textContent);
  const main = document.querySelector('#product-image');
  const thumbnails = document.querySelector('#product-thumbnails');
  const lightbox = document.querySelector('#product-lightbox');
  const enlarged = document.querySelector('#product-lightbox-image');
  let images = [];
  let index = 0;
  const money = value => `PKR ${Number(value).toLocaleString('en-PK', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const quantityControls = [...document.querySelectorAll('.product-quantity-control')].map(control => {
    const input = control.querySelector('input');
    const unit = control.dataset.unit;
    return {
      input, unit,
      step: quantities.step(unit),
      maximum: quantities.limit(input.max, unit),
      decrease: control.querySelector('[data-quantity-step="-1"]'),
      increase: control.querySelector('[data-quantity-step="1"]'),
    };
  });

  function showImage(next) {
    index = images.length ? (next + images.length) % images.length : 0;
    const image = images[index];
    main.hidden = !image;
    document.querySelector('#product-no-image').hidden = !!image;
    document.querySelector('#product-zoom').disabled = !image;
    if (image) {
      main.src = enlarged.src = image.src;
      main.alt = enlarged.alt = image.alt;
    } else {
      main.removeAttribute('src');
      enlarged.removeAttribute('src');
    }
    const count = images.length ? `${index + 1} / ${images.length}` : 'No images';
    document.querySelector('#product-image-count').textContent = count;
    document.querySelector('#product-lightbox-count').textContent = count;
    document.querySelectorAll('[data-gallery-step]').forEach(button => { button.disabled = images.length < 2; });
    thumbnails.querySelectorAll('button').forEach((button, position) => {
      button.setAttribute('aria-pressed', String(position === index));
    });
  }

  function viewOption(id) {
    const option = data.options.find(item => item.id === id) || data.options[0];
    document.querySelector('#product-price').textContent = money(option.price);
    const regular = document.querySelector('#product-regular-price');
    regular.textContent = money(option.regular_price);
    regular.hidden = !option.is_on_sale;
    const discount = document.querySelector('#product-discount');
    discount.textContent = `-${option.discount}%`;
    discount.hidden = !option.is_on_sale;
    document.querySelector('#product-description').textContent = option.description || 'No description available.';
    document.querySelector('#product-sku').textContent = option.sku || '—';
    document.querySelector('#product-unit').textContent = option.unit;
    document.querySelector('#product-stock-label').textContent = option.in_stock ? 'In stock' : 'Out of stock';
    document.querySelector('.product-availability').classList.toggle('unavailable', !option.in_stock);
    document.querySelectorAll('[data-variant]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.variant === option.id));
    });
    images = data.photos.filter(image => image.variant === option.id && image.variant);
    thumbnails.replaceChildren();
    images.forEach((image, position) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('aria-label', `View image ${position + 1}: ${image.alt}`);
      const thumbnail = document.createElement('img');
      thumbnail.src = image.src;
      thumbnail.alt = '';
      thumbnail.width = thumbnail.height = 80;
      button.append(thumbnail);
      button.addEventListener('click', () => showImage(position));
      thumbnails.append(button);
    });
    showImage(0);
    const url = new URL(window.location.href);
    if (option.id) url.searchParams.set('variant', option.id);
    else url.searchParams.delete('variant');
    history.replaceState(null, '', url);
  }

  function selection() {
    if (!data.options.some(option => option.in_stock)) return [];
    const rows = [...document.querySelectorAll('[data-variant-row]')];
    if (!rows.length) return [{ option: data.options[0], input: document.querySelector('#product-quantity') }];
    return rows.filter(row => {
      const checkbox = row.querySelector('input[type="checkbox"]');
      return checkbox.checked && !checkbox.disabled;
    }).map(row => ({
      option: data.options.find(option => option.id === row.dataset.variantRow),
      input: row.querySelector('input[type="number"]'),
    }));
  }

  function updateTotal() {
    for (const { input, unit, step, maximum, decrease, increase } of quantityControls) {
      const current = quantities.ticks(input.value, unit) ?? 0;
      decrease.disabled = input.disabled || current <= step;
      increase.disabled = input.disabled || current + step > maximum;
    }
    const items = selection();
    const anyStock = data.options.some(option => option.in_stock);
    const valid = items.length && items.every(item => (
      item.option.in_stock && item.input.checkValidity()
      && quantities.ticks(item.input.value, item.option.unit) > 0
      && quantities.ticks(item.input.value, item.option.unit) <= quantities.limit(item.option.stock, item.option.unit)
    ));
    const lines = items.map(item => quantities.lineCents(
      Math.round(Number(item.option.price) * 100), item.input.value, item.option.unit
    ));
    const total = lines.reduce((sum, line) => sum + (line ?? 0), 0);
    const output = document.querySelector('#product-selection-total');
    output.textContent = !anyStock ? '' : !items.length ? 'Select an option'
      : !valid ? 'Enter a valid quantity'
        : lines.includes(null) || !Number.isSafeInteger(total) ? 'Total available at checkout'
          : `Subtotal ${money(total / 100)}`;
    const weight = document.querySelector('#product-selection-weight');
    const weightTicks = valid ? items.reduce((sum, item) => (
      item.option.unit === 'kg' ? sum + quantities.ticks(item.input.value, 'kg') : sum
    ), 0) : 0;
    weight.hidden = weightTicks === 0;
    weight.textContent = weightTicks ? `Total weight ${quantities.weightLabel(weightTicks)}` : '';
    document.querySelector('#product-add').disabled = !valid;
  }
  document.querySelectorAll('[data-variant]').forEach(button => {
    button.addEventListener('click', () => viewOption(button.dataset.variant));
  });
  document.querySelectorAll('.product-variant-check').forEach(input => {
    input.addEventListener('change', () => { if (input.checked) viewOption(input.value); updateTotal(); });
  });
  for (const { input, unit, step, maximum, decrease, increase } of quantityControls) {
    input.addEventListener('input', updateTotal);
    input.addEventListener('change', () => {
      if (!input.value || input.valueAsNumber < Number(input.min)) {
        input.value = input.min;
        updateTotal();
      }
    });
    for (const button of [decrease, increase]) {
      button.addEventListener('click', () => {
        const current = quantities.ticks(input.value, unit) ?? 0;
        const next = current + Number(button.dataset.quantityStep) * step;
        input.value = quantities.text(Math.min(maximum, Math.max(step, next)));
        updateTotal();
      });
    }
  }
  document.querySelectorAll('[data-gallery-step]').forEach(button => {
    button.addEventListener('click', () => showImage(index + Number(button.dataset.galleryStep)));
  });
  document.querySelector('#product-zoom').addEventListener('click', () => lightbox.showModal());
  document.querySelector('#product-lightbox-close').addEventListener('click', () => lightbox.close());
  lightbox.addEventListener('click', event => { if (event.target === lightbox) lightbox.close(); });
  document.querySelector('.product-gallery').addEventListener('keydown', event => {
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault(); showImage(index + (event.key === 'ArrowRight' ? 1 : -1));
    }
  });
  lightbox.addEventListener('keydown', event => {
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault(); showImage(index + (event.key === 'ArrowRight' ? 1 : -1));
    }
  });
  document.querySelector('#product-add').addEventListener('click', () => {
    updateTotal();
    if (document.querySelector('#product-add').disabled) return;
    document.dispatchEvent(new CustomEvent('snapshot:add-items', { detail: selection().map(item => ({
      id: `live-${data.product}:${item.option.id}`,
      name: `${data.name}${item.option.id ? ` — ${item.option.label}` : ''}`,
      quantity: Number(item.input.value),
      unit: item.option.unit,
      description: item.option.description,
      image: data.photos.find(photo => photo.variant === item.option.id)?.src || '',
      price: Math.round(Number(item.option.regular_price) * 100),
      salePrice: item.option.price !== item.option.regular_price
        ? Math.round(Number(item.option.price) * 100) : null,
      stock: item.option.stock,
    })) }));
  });
  viewOption(data.selected);
  updateTotal();
})();
