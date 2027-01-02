(() => {
  'use strict';
  const ticksPerUnit = 100;
  const maximum = 2147483647 * ticksPerUnit;
  function ticks(value, unit = 'each') {
    if (typeof value !== 'number' && typeof value !== 'string') return null;
    const match = /^([0-9]{1,10})(?:\.([0-9]{1,2}))?$/.exec(String(value));
    if (!match) return null;
    const fraction = Number((match[2] ?? '').padEnd(2, '0'));
    if (unit !== 'kg' && fraction) return null;
    return Number(match[1]) * ticksPerUnit + fraction;
  }
  const step = unit => unit === 'kg' ? 1 : ticksPerUnit;
  const number = ticks => ticks / ticksPerUnit;
  const text = ticks => String(number(ticks));
  const label = (value, unit) => unit === 'kg' ? `${value} kg` : `${value} each`;
  const limit = (value, unit) => Math.min(ticks(value, unit) ?? maximum, maximum);
  function weightLabel(amount) {
    const kilograms = Math.floor(amount / ticksPerUnit);
    const grams = (amount % ticksPerUnit) * (1000 / ticksPerUnit);
    return [kilograms && `${kilograms} kg`, grams && `${grams} grams`]
      .filter(Boolean).join(' and ');
  }
  function lineCents(cents, quantity, unit) {
    const amount = ticks(quantity, unit);
    if (!Number.isSafeInteger(cents) || amount === null) return null;
    const rounded = (BigInt(cents) * BigInt(amount) + 50n) / BigInt(ticksPerUnit);
    return rounded > BigInt(Number.MAX_SAFE_INTEGER) ? null : Number(rounded);
  }
  function count(items) {
    return [...items].reduce((total, item) => total + (item.unit === 'kg' ? 1 : Number(item.quantity)), 0);
  }
  globalThis.retailQuantity = { ticks, step, number, text, label, limit, weightLabel, lineCents, count, maximum };
})();
