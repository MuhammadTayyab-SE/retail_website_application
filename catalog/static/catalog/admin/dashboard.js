(() => {
  'use strict';

  const root = document.querySelector('[data-dashboard]');
  if (!root) return;

  const chart = root.querySelector('[data-dashboard-chart]');
  const tooltip = root.querySelector('[data-dashboard-tooltip]');
  const period = root.querySelector('[data-dashboard-period]');
  let metric = 'revenue';

  function formatMoney(value) {
    return `PKR ${Number(value || 0).toLocaleString(undefined, {
      maximumFractionDigits: 2,
      minimumFractionDigits: 2,
    })}`;
  }

  function formatChange(value) {
    if (value === null || value === undefined) return '—';
    return `${value >= 0 ? '↗' : '↘'} ${Math.abs(value).toFixed(1)}%`;
  }

  function drawChart(points) {
    if (!chart) return;
    const width = 680;
    const height = 190;
    const left = 38;
    const right = 8;
    const top = 12;
    const bottom = 25;
    const innerWidth = width - left - right;
    const innerHeight = height - top - bottom;
    const values = points.map(point => Number(point[metric] || 0));
    const maximum = Math.max(...values, 1) * 1.12;
    const coordinates = values.map((value, index) => ({
      x: left + (values.length > 1 ? index * innerWidth / (values.length - 1) : innerWidth / 2),
      y: top + innerHeight - (value / maximum * innerHeight),
      value,
      label: points[index]?.label || '',
    }));

    const line = coordinates.map((point, index) =>
      `${index ? 'L' : 'M'} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`
    ).join(' ');
    chart.querySelector('[data-dashboard-line]').setAttribute('d', line);
    chart.querySelector('[data-dashboard-area]').setAttribute(
      'd',
      `${line} L ${coordinates.at(-1)?.x || left} ${top + innerHeight} L ${coordinates[0]?.x || left} ${top + innerHeight} Z`
    );

    let grid = '';
    let labels = '';
    for (let index = 0; index < 4; index += 1) {
      const y = top + index * innerHeight / 3;
      grid += `<line class="dashboard-gridline" x1="${left}" y1="${y}" x2="${width - right}" y2="${y}"/>`;
      const labelValue = maximum * (3 - index) / 3;
      labels += metric === 'revenue'
        ? `<text class="dashboard-axis-label" x="0" y="${y + 3}">PKR ${Math.round(labelValue / 1000)}k</text>`
        : `<text class="dashboard-axis-label" x="0" y="${y + 3}">${Math.round(labelValue)}</text>`;
    }

    const labelStep = points.length > 30 ? 30 : points.length > 14 ? 6 : 2;
    points.forEach((point, index) => {
      if (index % labelStep === 0 || index === points.length - 1) {
        labels += `<text class="dashboard-axis-label" text-anchor="middle" x="${coordinates[index].x}" y="${height - 5}">${point.label}</text>`;
      }
    });

    chart.querySelector('[data-dashboard-grid]').innerHTML = grid;
    chart.querySelector('[data-dashboard-labels]').innerHTML = labels;
    chart.querySelector('[data-dashboard-points]').innerHTML = coordinates.map((point, index) =>
      `<circle class="dashboard-chart-dot" cx="${point.x}" cy="${point.y}" r="3.2" data-point="${index}"/>`
    ).join('');

    chart.querySelectorAll('[data-point]').forEach(dot => {
      dot.addEventListener('mouseenter', event => {
        const index = Number(event.target.dataset.point);
        const point = coordinates[index];
        tooltip.textContent = metric === 'revenue'
          ? formatMoney(point.value)
          : `${point.value.toLocaleString()} ${metric === 'orders' ? 'orders' : 'units'}`;
        tooltip.style.display = 'block';
        tooltip.style.left = `${point.x / width * 100}%`;
        tooltip.style.top = `${point.y / height * 100}%`;
      });
    });
  }

  function updateMetricTotal(payload) {
    const target = root.querySelector('[data-dashboard-chart-total]');
    if (!target) return;
    if (metric === 'revenue') target.textContent = formatMoney(payload.revenue);
    if (metric === 'orders') target.textContent = `${payload.orders.toLocaleString()} orders`;
    if (metric === 'units') target.textContent = `${payload.units.toLocaleString()} units`;
  }

  async function loadDashboard() {
    const url = root.dataset.dashboardDataUrl;
    const response = await fetch(`${url}?period=${encodeURIComponent(period?.value || '30')}`, {
      headers: { 'Accept': 'application/json' },
    });
    if (!response.ok) return;
    const payload = await response.json();

    for (const name of ['revenue', 'orders', 'aov', 'pending']) {
      const element = root.querySelector(`[data-dashboard-kpi="${name}"]`);
      if (!element) continue;
      if (name === 'revenue') element.textContent = formatMoney(payload.revenue);
      if (name === 'aov') element.textContent = formatMoney(payload.aov);
      if (name === 'orders' || name === 'pending') element.textContent = payload[name].toLocaleString();
    }

    updateMetricTotal(payload);
    drawChart(payload.chart || []);

    const pipeRows = [...root.querySelectorAll('.dashboard-pipe-row')];
    const counts = [
      payload.order_overview?.pending || 0,
      payload.order_overview?.processing || 0,
      payload.order_overview?.shipped || 0,
      payload.order_overview?.delivered || 0,
    ];
    const maximum = Math.max(...counts, 1);
    pipeRows.forEach((row, index) => {
      const fill = row.querySelector('i');
      if (fill) fill.style.width = `${Math.round(counts[index] / maximum * 100)}%`;
    });
  }

  root.querySelectorAll('[data-dashboard-metric]').forEach(button => {
    button.addEventListener('click', async () => {
      root.querySelectorAll('[data-dashboard-metric]').forEach(item => item.classList.remove('active'));
      button.classList.add('active');
      metric = button.dataset.dashboardMetric;
      await loadDashboard();
    });
  });

  period?.addEventListener('change', () => {
    const form = period.closest('form');
    form?.submit();
  });

  chart?.addEventListener('mouseleave', () => {
    tooltip.style.display = 'none';
  });

  loadDashboard();
})();
