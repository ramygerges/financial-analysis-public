/*
 * Compare Fundamentals: the metric picker, and the charts it drives.
 *
 * THE PICKER IS CLIENT STATE, as on Compare Stocks. The chosen metrics live in
 * one Alpine component on the form and reach the server through its hidden
 * input. Every change - a metric added or removed, a ticker, a fiscal date,
 * the period - resubmits the form, and htmx swaps the result in underneath,
 * each company's date selects with it (templates/compare_fundamentals.html).
 */
function fundamentalsComparison(options) {
  return {
    metrics: options.metrics,
    names: options.names,
    form: null,

    /* The form, kept from here because this is the one place `$el` is surely
       it: a method can be called from a ticker box, which sits in a component
       of its own, or from a chip's remove button, which is gone with its chip
       by the next tick. */
    init() {
      this.form = this.$el;
    },

    full() {
      return this.metrics.length >= options.limit;
    },

    add(key) {
      if (!key || this.metrics.includes(key) || this.full()) return;
      this.metrics.push(key);
      this.recompute();
    },

    remove(key) {
      this.metrics = this.metrics.filter((each) => each !== key);
      this.recompute();
    },

    /* A new company opens on its whole history: the dates chosen were the
       last one's, and the result brings this one's in their place. */
    tickerChanged(side) {
      this.form.querySelectorAll(`[name="${side}_from"], [name="${side}_to"]`).forEach((select) => {
        select.value = '';
      });
      this.recompute();
    },

    /* On the next tick, so htmx reads the hidden input after Alpine has written
       the new list into it. */
    recompute() {
      this.$nextTick(() => this.form.requestSubmit());
    },
  };
}

/*
 * The charts, one per metric. Each one's series arrives as JSON on its
 * canvas's data-fundamentals attribute, and every chart is drawn again after a
 * swap - the previous one destroyed first, since Chart.js keeps a registry
 * keyed by canvas.
 *
 * THE X-AXIS IS TIME SINCE EACH WINDOW OPENED, not a date: the two companies
 * can be compared over years that never overlap. Each step holds what the
 * tooltip shows - where the point sits, the figure behind it and its fiscal
 * date - or null where a company has no figure, which the line steps over.
 *
 * THE Y-AXIS IS THE CHART'S KIND: an amount's growth since the start of its
 * window, or a ratio as itself - a percentage, or a multiple.
 */
(() => {
  const FALLBACK_COLOUR = '#646c75';
  // Past this many steps the points crowd the line, and only the hovered one is drawn.
  const MARKED_STEPS = 24;

  function isDark() {
    return document.documentElement.classList.contains('dark');
  }

  function chrome() {
    return isDark()
      ? { tick: '#838b94', grid: 'rgba(131,139,148,0.15)', rule: 'rgba(131,139,148,0.45)', surface: '#22272d' }
      : { tick: '#646c75', grid: 'rgba(100,108,117,0.15)', rule: 'rgba(100,108,117,0.45)', surface: '#ffffff' };
  }

  function seriesColour(slot) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(`--series-${slot + 1}`);
    return value.trim() || FALLBACK_COLOUR;
  }

  function signedPercent(value) {
    const sign = value > 0 ? '+' : '';
    return `${sign}${Number(value).toFixed(1)}%`;
  }

  const tickNumber = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });

  function tick(kind, value) {
    return kind === 'multiple' ? `${tickNumber.format(value)}×` : `${tickNumber.format(value)}%`;
  }

  function stepName(unit, step) {
    return Number(step) === 0 ? 'Start' : `${unit} ${step}`;
  }

  /* A hairline down the hovered step, so the reader aims at a year rather than
     at a 2px line - the tooltip then lists both companies there. */
  const crosshair = {
    id: 'fundamentalsCrosshair',
    afterDatasetsDraw(chart) {
      const active = chart.tooltip ? chart.tooltip.getActiveElements() : [];
      if (!active.length) return;
      const { ctx, chartArea } = chart;
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(active[0].element.x, chartArea.top);
      ctx.lineTo(active[0].element.x, chartArea.bottom);
      ctx.lineWidth = 1;
      ctx.strokeStyle = chrome().rule;
      ctx.stroke();
      ctx.restore();
    },
  };

  function draw(canvas) {
    let data;
    try {
      data = JSON.parse(canvas.getAttribute('data-fundamentals') || '');
    } catch (error) {
      return;
    }
    if (!data.labels || !data.series || !data.series.length) return;

    const existing = Chart.getChart(canvas);
    if (existing) existing.destroy();

    const ink = chrome();
    const marked = data.labels.length <= MARKED_STEPS;
    const growth = data.kind === 'growth';

    new Chart(canvas, {
      type: 'line',
      data: {
        labels: data.labels,
        datasets: data.series.map((series) => {
          const colour = seriesColour(series.slot);
          return {
            label: series.label,
            data: series.points.map((point) => (point ? point.y : null)),
            points: series.points,
            currency: series.currency,
            borderColor: colour,
            backgroundColor: colour,
            borderWidth: 2,
            borderCapStyle: 'round',
            borderJoinStyle: 'round',
            pointRadius: marked ? 4 : 0,
            pointBorderColor: ink.surface,
            pointBorderWidth: 2,
            pointHoverRadius: 5,
            pointHitRadius: 12,
            tension: 0,
            spanGaps: true,
          };
        }),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          // The card prints the legend, with where each line ends.
          legend: { display: false },
          tooltip: {
            usePointStyle: true,
            filter: (item) => item.parsed.y !== null && item.parsed.y !== undefined,
            itemSort: (a, b) => a.datasetIndex - b.datasetIndex,
            callbacks: {
              title: (items) => (items.length ? stepName(data.unit, items[0].label) : ''),
              // The growth leads, with the figure it is measured on and its date
              // after; a ratio is its own figure, so only the date follows it.
              label: (context) => {
                const point = context.dataset.points[context.dataIndex];
                const lead = growth || !point ? signedPercent(context.parsed.y) : point.value;
                return `${lead}  ${context.dataset.label}`;
              },
              afterLabel: (context) => {
                const point = context.dataset.points[context.dataIndex];
                if (!point) return '';
                if (!growth) return point.date;
                const currency = context.dataset.currency ? ` ${context.dataset.currency}` : '';
                return `${point.value}${currency} · ${point.date}`;
              },
              labelPointStyle: () => ({ pointStyle: 'line', rotation: 0 }),
            },
          },
        },
        scales: {
          x: {
            title: { display: true, text: `${data.unit}s from the start of each window`, color: ink.tick, font: { size: 10 } },
            grid: { color: ink.grid },
            ticks: { color: ink.tick, font: { size: 10 }, maxRotation: 0, autoSkip: true, maxTicksLimit: 12 },
          },
          y: {
            // Zero's gridline is a step darker. For growth it is where every line
            // started - above it growth since the start, below it a fall; for a
            // ratio it is where a margin or a return turns into a loss.
            grid: { color: (context) => (context.tick && context.tick.value === 0 ? ink.rule : ink.grid) },
            ticks: {
              color: ink.tick,
              font: { size: 10 },
              callback: (value) => tick(data.kind, value),
            },
          },
        },
      },
      plugins: [crosshair],
    });
  }

  function drawAll() {
    if (typeof Chart === 'undefined') return;
    document.querySelectorAll('canvas[data-fundamentals]').forEach(draw);
  }

  document.addEventListener('DOMContentLoaded', drawAll);
  /* afterSettle and not afterSwap: the canvas has to be laid out before Chart.js
     measures it, or a responsive chart comes out zero pixels tall. */
  document.body.addEventListener('htmx:afterSettle', drawAll);

  /* The theme toggle flips a class on <html>; the canvases have to be drawn again. */
  let dark = isDark();
  new MutationObserver(() => {
    if (isDark() === dark) return;
    dark = isDark();
    drawAll();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
})();
