(() => {
  'use strict';

  const root = document.querySelector('[data-dashboard]');
  if (!root) return;

  const chart = root.querySelector('[data-dashboard-chart]');
  const tooltip = root.querySelector('[data-dashboard-tooltip]');
  const period = root.querySelector('[data-dashboard-period]');
  const data = JSON.parse(document.querySelector('#dashboard-chart-data').textContent);
  const metricButtons = [...root.querySelectorAll('[data-dashboard-metric]')];
  let metric = 'revenue';

  function formatValue(value) {
    if (metric === 'revenue') {
      return `PKR ${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    return `${value.toLocaleString()} ${value === 1 ? 'order' : 'orders'}`;
  }

  function drawChart(points) {
    const width = chart?.clientWidth;
    const height = chart?.clientHeight;
    if (!width || !height) return;
    chart.setAttribute('viewBox', `0 0 ${width} ${height}`);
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
      const label = labelValue.toLocaleString(undefined, {
        notation: 'compact', maximumFractionDigits: 0,
      });
      labels += `<text class="dashboard-axis-label" x="0" y="${y + 3}">${label}</text>`;
    }

    const lastIndex = coordinates.length - 1;
    const intervals = Math.min(lastIndex, Math.max(1, Math.floor(innerWidth / 72)));
    for (let tick = 0; tick <= intervals; tick += 1) {
      const index = intervals ? Math.round(tick * lastIndex / intervals) : 0;
      const { x, label } = coordinates[index];
      const anchor = !intervals ? 'middle' : tick === 0 ? 'start' : tick === intervals ? 'end' : 'middle';
      labels += `<text class="dashboard-axis-label" text-anchor="${anchor}" x="${x}" y="${height - 5}">${label}</text>`;
    }

    chart.querySelector('[data-dashboard-grid]').innerHTML = grid;
    chart.querySelector('[data-dashboard-labels]').innerHTML = labels;
    chart.querySelector('[data-dashboard-points]').innerHTML = coordinates.map((point, index) =>
      `<circle class="dashboard-chart-dot" cx="${point.x}" cy="${point.y}" r="3.2" data-point="${index}"/>`
    ).join('');

    chart.querySelectorAll('[data-point]').forEach(dot => {
      dot.addEventListener('mouseenter', event => {
        const index = Number(event.target.dataset.point);
        const point = coordinates[index];
        tooltip.textContent = formatValue(point.value);
        tooltip.style.display = 'block';
        tooltip.style.left = `${point.x / width * 100}%`;
        tooltip.style.top = `${point.y / height * 100}%`;
      });
    });
  }

  metricButtons.forEach(button => {
    button.addEventListener('click', () => {
      metricButtons.forEach(item => {
        item.classList.toggle('active', item === button);
        item.setAttribute('aria-pressed', String(item === button));
      });
      metric = button.dataset.dashboardMetric;
      root.querySelector('[data-dashboard-chart-total]').textContent = formatValue(data[metric]);
      tooltip.style.display = 'none';
      drawChart(data.chart);
    });
  });

  period?.addEventListener('change', () => {
    const form = period.closest('form');
    form?.submit();
  });

  chart?.addEventListener('mouseleave', () => {
    tooltip.style.display = 'none';
  });

  drawChart(data.chart);
  if (chart) {
    new ResizeObserver(() => {
      tooltip.style.display = 'none';
      drawChart(data.chart);
    }).observe(chart);
  }
})();
