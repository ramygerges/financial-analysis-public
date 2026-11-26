/*
 * Compare Stocks: the ticker picker, and the chart it drives.
 *
 * THE PICKER IS CLIENT STATE. The tickers, the window and the custom dates live
 * in one Alpine component on the form, and every change resubmits it; htmx
 * swaps the result in underneath. Suggestions come from `tickerSearch`, here
 * pointed at the companies already stored and the portfolio's holdings
 * (compare_stocks.suggestions) - but they suggest without restricting, because
 * anything Yahoo prices can be compared: an ETF, an index, a company never
 * ingested. Whether Yahoo knows a symbol is for Yahoo to say, so an unknown one
 * is named in the result rather than refused here.
 *
 * COLOUR FOLLOWS THE TICKER. Slot N is the Nth ticker in the list - on the
 * chips, the lines and the list beside the chart alike - never its rank, which
 * changes with the window. The hues are CSS variables (static/css/input.css):
 * the chips and swatches switch theme on their own, and the canvas reads them
 * each time it draws.
 */
function stockComparison(searchEndpoint, options) {
  const symbol = new RegExp(`^(?:${options.pattern})$`);

  return {
    ...tickerSearch(searchEndpoint),

    tickers: options.tickers,
    period: options.period,
    start: options.start,
    end: options.end,
    problem: '',
    // Tickers the last result could not draw, from its compare-drawn event.
    absent: [],

    full() {
      return this.tickers.length >= options.limit;
    },

    /* The hint names stored companies, so what it suggests typing turns up. */
    placeholder() {
      return this.full() ? 'Remove one to add another' : options.hint;
    },

    /* Enter takes the highlighted suggestion, or else what was typed: most
       tickers are typed in full, and suggestions only exist for companies
       already stored. */
    enter() {
      const suggestion = this.highlighted >= 0 ? this.results[this.highlighted] : null;
      this.add(suggestion ? suggestion.ticker : this.$refs.input.value);
    },

    pick(result) {
      this.add(result.ticker);
      this.$refs.input.focus();
    },

    add(raw) {
      const ticker = (raw || '').trim().toUpperCase();
      if (!ticker) return;
      if (!symbol.test(ticker)) {
        this.problem = `"${ticker}" is not a ticker symbol.`;
        return;
      }
      if (!this.tickers.includes(ticker)) {
        if (this.full()) {
          this.problem = `Up to ${options.limit} tickers can be compared - remove one to add another.`;
          return;
        }
        this.tickers.push(ticker);
        this.recompute();
      }
      this.problem = '';
      this.$refs.input.value = '';
      this.results = [];
      this.close();
    },

    remove(ticker) {
      const box = this.$refs.input;
      this.tickers = this.tickers.filter((each) => each !== ticker);
      this.problem = '';
      this.recompute();
      // On the next tick because the box was disabled while the list was full.
      this.$nextTick(() => box.focus());
    },

    /* Backspace in an empty box takes the last ticker off, as tag inputs do. */
    backspace(event) {
      if (event.target.value === '' && this.tickers.length) {
        this.remove(this.tickers[this.tickers.length - 1]);
      }
    },

    choosePeriod(period) {
      // Custom opens on the window already on screen rather than on blank dates.
      if (period === 'custom' && this.period !== 'custom') {
        this.start = options.presets[this.period] || this.start;
        this.end = options.today;
      }
      this.period = period;
      this.recompute();
    },

    /* On the next tick, so htmx serialises the hidden inputs after Alpine has
       written the new state into them. requestSubmit rather than triggering
       htmx directly because it runs the browser's own validation: a custom date
       in the future gets a message, where htmx would drop the request silently.

       The form is found NOW, not in the callback. Alpine resolves $root and
       $refs from the element that fired the event, and when that is a chip's
       remove button, by the next tick the button has gone with its chip and
       has no root to find. */
    recompute() {
      const form = this.$root;
      this.$nextTick(() => form.requestSubmit());
    },
  };
}

/*
 * The chart. The series arrives as JSON on the canvas's data-comparison
 * attribute rather than in an inline script, and the previous chart is
 * destroyed before the next is drawn - the fragment is swapped on every
 * change, and Chart.js keeps a registry keyed by canvas (see
 * benchmark-chart.js, which does the same for the same reason).
 *
 * EVERY LINE STARTS AT ZERO: the values are cumulative percentages from the
 * start of the window, not prices, so tickers trading at $5 and $500 share one
 * axis and the gap between two lines is read straight off it.
 */
(() => {
  const FALLBACK_COLOUR = '#646c75';

  function isDark() {
    return document.documentElement.classList.contains('dark');
  }

  function chrome() {
    return isDark()
      ? { tick: '#838b94', grid: 'rgba(131,139,148,0.15)', rule: 'rgba(131,139,148,0.45)' }
      : { tick: '#646c75', grid: 'rgba(100,108,117,0.15)', rule: 'rgba(100,108,117,0.45)' };
  }

  function seriesColour(slot) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(`--series-${slot + 1}`);
    return value.trim() || FALLBACK_COLOUR;
  }

  function signedPercent(value) {
    const sign = value > 0 ? '+' : '';
    return `${sign}${Number(value).toFixed(2)}%`;
  }

  const tickPercent = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 });

  function parseDay(label) {
    const parsed = new Date(`${label}T00:00:00`);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  /* Month and year across a long window. Across a few weeks every tick would
     read the same month, so a short one is labelled by day instead. */
  function tickFormatter(labels) {
    const first = parseDay(labels[0]);
    const last = parseDay(labels[labels.length - 1]);
    const short = first && last && last - first < 120 * 86400000;
    const format = short ? { day: 'numeric', month: 'short' } : { month: 'short', year: 'numeric' };
    return (label) => {
      const parsed = parseDay(label);
      return parsed ? parsed.toLocaleDateString(undefined, format) : label;
    };
  }

  /* A hairline down the hovered day, so the reader aims at a date rather than
     at a 2px line - the tooltip then lists every ticker on that day. */
  const crosshair = {
    id: 'compareCrosshair',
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
      data = JSON.parse(canvas.getAttribute('data-comparison') || '');
    } catch (error) {
      return;
    }
    if (!data.labels || !data.labels.length) return;

    const existing = Chart.getChart(canvas);
    if (existing) existing.destroy();

    const ink = chrome();
    const formatTick = tickFormatter(data.labels);

    new Chart(canvas, {
      type: 'line',
      data: {
        labels: data.labels,
        datasets: data.series.map((series) => {
          const colour = seriesColour(series.slot);
          return {
            label: series.symbol,
            data: series.values,
            borderColor: colour,
            backgroundColor: colour,
            borderWidth: 2,
            borderCapStyle: 'round',
            borderJoinStyle: 'round',
            pointRadius: 0,
            pointHoverRadius: 4,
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
          legend: {
            align: 'start',
            labels: { color: ink.tick, usePointStyle: true, pointStyle: 'line', font: { size: 11 } },
          },
          tooltip: {
            usePointStyle: true,
            // Best first on the hovered day, and a ticker not yet listed then is
            // left out rather than shown as nothing.
            filter: (item) => item.parsed.y !== null && item.parsed.y !== undefined,
            itemSort: (a, b) => b.parsed.y - a.parsed.y,
            callbacks: {
              title: (items) => {
                const parsed = items.length ? parseDay(items[0].label) : null;
                return parsed
                  ? parsed.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
                  : '';
              },
              label: (context) => `${signedPercent(context.parsed.y)}  ${context.dataset.label}`,
              labelPointStyle: () => ({ pointStyle: 'line', rotation: 0 }),
            },
          },
        },
        scales: {
          x: {
            grid: { color: ink.grid },
            ticks: {
              color: ink.tick,
              font: { size: 10 },
              maxRotation: 0,
              autoSkip: true,
              maxTicksLimit: 8,
              callback(index) {
                return formatTick(this.getLabelForValue(index));
              },
            },
          },
          y: {
            // Zero is where every line started, so its gridline is the one
            // drawn a step darker: above it is up over the window, below is down.
            grid: { color: (context) => (context.tick && context.tick.value === 0 ? ink.rule : ink.grid) },
            ticks: {
              color: ink.tick,
              font: { size: 10 },
              callback: (value) => `${tickPercent.format(value)}%`,
            },
          },
        },
      },
      plugins: [crosshair],
    });
  }

  function drawAll() {
    if (typeof Chart === 'undefined') return;
    document.querySelectorAll('canvas[data-comparison]').forEach(draw);
  }

  document.addEventListener('DOMContentLoaded', drawAll);
  /* afterSettle and not afterSwap: the canvas has to be laid out before Chart.js
     measures it, or a responsive chart comes out zero pixels tall. */
  document.body.addEventListener('htmx:afterSettle', drawAll);

  /* The theme toggle flips a class on <html>. The chips and the list follow on
     their own through the CSS variables; the canvas has to be drawn again. */
  let dark = isDark();
  new MutationObserver(() => {
    if (isDark() === dark) return;
    dark = isDark();
    drawAll();
  }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
})();
