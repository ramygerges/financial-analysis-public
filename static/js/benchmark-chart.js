/*
 * The portfolio-against-the-index line chart.
 *
 * The series arrives as JSON on the canvas's data-series attribute rather than
 * in an inline <script>, because the fragment carrying it is swapped repeatedly
 * as the date and the measure change. An inline script would re-run on every
 * swap and build a second Chart over the first one's canvas - Chart.js keeps a
 * registry keyed by canvas, so the old instance has to be destroyed explicitly
 * or each recompute leaks one and the tooltips start reporting the wrong line.
 *
 * BOTH LINES START AT ZERO. They are cumulative percentages from the chosen
 * date, not prices, so the y-axis is directly readable as "ahead by this much"
 * and the gap between the lines at any point is the answer the page is for.
 */

const PORTFOLIO_COLOUR = '#0064d2';
const BENCHMARK_COLOUR = '#838b94';

function isDark() {
  return document.documentElement.classList.contains('dark');
}

function gridColour() {
  return isDark() ? 'rgba(131,139,148,0.15)' : 'rgba(100,108,117,0.15)';
}

function tickColour() {
  return isDark() ? '#838b94' : '#646c75';
}

const money = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });

function formatPercent(value) {
  if (value === null || value === undefined) return 'N/A';
  const sign = value > 0 ? '+' : '';
  return `${sign}${Number(value).toFixed(2)}%`;
}

/* Sparse ticks: a five-year window is over a thousand daily labels, and drawn
   in full they collapse into a grey smear. */
function formatDay(label) {
  const parsed = new Date(`${label}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return label;
  return parsed.toLocaleDateString(undefined, { month: 'short', year: 'numeric' });
}

function draw(canvas) {
  const raw = canvas.getAttribute('data-series');
  if (!raw) return;

  let series;
  try {
    series = JSON.parse(raw);
  } catch (error) {
    return;
  }
  if (!series.labels || !series.labels.length) return;

  const existing = typeof Chart !== 'undefined' && Chart.getChart ? Chart.getChart(canvas) : null;
  if (existing) existing.destroy();

  const line = (label, data, colour, dashed) => ({
    label,
    data,
    borderColor: colour,
    backgroundColor: `${colour}1a`,
    borderWidth: 2,
    borderDash: dashed ? [5, 4] : undefined,
    pointRadius: 0,
    pointHitRadius: 12,
    tension: 0.15,
    fill: false,
    spanGaps: true,
  });

  new Chart(canvas, {
    type: 'line',
    data: {
      labels: series.labels,
      datasets: [
        // Named for what is being compared: My portfolio, or the positions picked.
        line(series.portfolio_label || 'My portfolio', series.portfolio, PORTFOLIO_COLOUR, false),
        line(series.benchmark_label || 'S&P 500', series.benchmark, BENCHMARK_COLOUR, true),
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { labels: { color: tickColour(), boxWidth: 10, font: { size: 11 } } },
        tooltip: {
          callbacks: {
            title: (items) => (items.length ? formatDay(items[0].label) : ''),
            label: (context) => `${context.dataset.label}: ${formatPercent(context.parsed.y)}`,
            /* The portfolio's dollar value, on the portfolio line only. It is
               not the return - money went in and out - but it is the number
               people look for when they hover, and leaving it off sends them
               back to the holdings table to find it. */
            afterBody: (items) => {
              const point = items.find((item) => item.datasetIndex === 0);
              if (!point || !series.value) return '';
              const value = series.value[point.dataIndex];
              const label = series.value_label || 'Portfolio value';
              return value === null || value === undefined ? '' : `${label}: $${money.format(value)}`;
            },
          },
        },
      },
      scales: {
        x: {
          grid: { color: gridColour() },
          ticks: {
            color: tickColour(),
            font: { size: 10 },
            maxRotation: 0,
            autoSkip: true,
            maxTicksLimit: 8,
            callback(index) {
              return formatDay(this.getLabelForValue(index));
            },
          },
        },
        y: {
          grid: { color: gridColour() },
          ticks: {
            color: tickColour(),
            font: { size: 10 },
            callback: (value) => `${Number(value).toFixed(0)}%`,
          },
        },
      },
    },
  });
}

function drawAll() {
  if (typeof Chart === 'undefined') return;
  document.querySelectorAll('canvas[data-series]').forEach(draw);
}

document.addEventListener('DOMContentLoaded', drawAll);
/* afterSettle and not afterSwap: the canvas has to be laid out before Chart.js
   measures it, or a responsive chart comes out zero pixels tall. */
document.body.addEventListener('htmx:afterSettle', drawAll);
