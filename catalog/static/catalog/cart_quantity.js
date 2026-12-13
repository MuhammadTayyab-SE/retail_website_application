(() => {
  'use strict';
  const maximum = 21474836470;
  function ticks(value, unit = 'each') {
    if (typeof value !== 'number' && typeof value !== 'string') return null;
    const match = /^([0-9]{1,10})(?:\.([0-9]))?$/.exec(String(value));
    if (!match || (unit !== 'kg' && Number(match[2] || 0))) return null;
    return Number(match[1]) * 10 + Number(match[2] || 0);
  }
  const step = unit => unit === 'kg' ? 1 : 10;
  const number = ticks => ticks / 10;
  const text = ticks => String(number(ticks));
  const label = (value, unit) => unit === 'kg' ? `${value} kg` : String(value);
  const limit = (value, unit) => Math.min(ticks(value, unit) ?? maximum, maximum);
  function lineCents(cents, quantity, unit) {
    const amount = ticks(quantity, unit);
    if (!Number.isSafeInteger(cents) || amount === null) return null;
    const rounded = (BigInt(cents) * BigInt(amount) + 5n) / 10n;
    return rounded > BigInt(Number.MAX_SAFE_INTEGER) ? null : Number(rounded);
  }
  function count(items) {
    return [...items].reduce((total, item) => total + (item.unit === 'kg' ? 1 : Number(item.quantity)), 0);
  }
  globalThis.retailQuantity = { ticks, step, number, text, label, limit, lineCents, count, maximum };
})();
